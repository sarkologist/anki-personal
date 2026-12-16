# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html
"""English Frontier in Anki: attach a book, take feedback from the
reviewer, and repair held notes one at a time in the background."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from threading import Event
from typing import Any, Callable

from anki.collection import OpChanges
from anki.notes import NoteId
from aqt import gui_hooks, mw
from aqt.operations import CollectionOp, QueryOp
from aqt.qt import QAction, QFileDialog, QInputDialog, QTimer, qconnect
from aqt.utils import showInfo, showWarning, tooltip

from .. import fix_key, panels
from ..core import FEEDBACK_REASONS
from ..panels import field
from ..providers import (
    CALL_BUDGET,
    CallBudget,
    CallBudgetExhausted,
    CliGenerator,
    GenerationStopped,
)
from ..split import REASON
from .book import Book, read_epub
from .cards import parse
from .collection import (
    MANUAL_TAG,
    MAX_REPAIRS,
    TAG,
    Adoption,
    Job,
    apply_repair,
    attach_book,
    book_of,
    hand_over,
    held_notes,
    record_failure,
    record_feedback,
    repair_job,
    repairs_made,
)
from .generation import Failed, Repaired, repair

MODULE = __name__.split(".")[0]
FOLDER = Path(__file__).resolve().parents[1] / "user_files"
DEFAULT_CALLS_PER_DAY = 20
# A repair is up to three calls: writer, one writer retry, reviewer. A split
# adds one review for each further card; the day's budget still caps it.
CALLS_PER_REPAIR = 3
RETRY_SECONDS = 30 * 60


class Controller:
    def __init__(self) -> None:
        self.stop = Event()
        self.busy = False
        self.books: dict[str, Book] = {}
        # Note id → when its last failed attempt may be retried.
        self.retry_after: dict[int, float] = {}
        self.status = ""
        self.timer: Any = None
        self.day = 0

    # Settings and state

    def config(self) -> dict[str, Any]:
        base = mw.addonManager.getConfig(MODULE) or {}
        return {**base, "images": "off", **base.get("english", {})}

    def cap(self) -> int:
        """English's own cap: the top-level one is Chinese's."""
        english = (mw.addonManager.getConfig(MODULE) or {}).get("english", {})
        return int(english.get("max_calls_per_day", DEFAULT_CALLS_PER_DAY))

    def state_path(self) -> Path:
        return FOLDER / "english_state.json"

    def calls_left(self) -> int:
        day = mw.col.sched.today
        try:
            state = json.loads(self.state_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}
        used = state.get("calls", 0) if state.get("day") == day else 0
        cap = self.cap()
        return max(0, cap - used)

    def spend(self, calls: int, day: int) -> None:
        """Count calls against `day`, the Anki day the repair started on."""
        if not calls:
            return
        try:
            state = json.loads(self.state_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}
        used = state.get("calls", 0) if state.get("day") == day else 0
        FOLDER.mkdir(parents=True, exist_ok=True)
        self.state_path().write_text(
            json.dumps({"day": day, "calls": used + calls}), encoding="utf-8"
        )

    def book(self, slug: str) -> Book | None:
        if slug not in self.books:
            try:
                self.books[slug] = Book.load(FOLDER / "books", slug)
            except (OSError, ValueError, KeyError):
                return None
        return self.books[slug]

    # Lifecycle

    def opened(self) -> None:
        self.stop = Event()
        self.busy = False
        self.retry_after.clear()
        self.kick()

    def closed(self) -> None:
        self.stop.set()
        if self.timer:
            self.timer.stop()

    def later(self, seconds: float) -> None:
        if self.timer is None:
            self.timer = QTimer(mw)
            self.timer.setSingleShot(True)
            qconnect(self.timer.timeout, self.kick)
        self.timer.start(int(max(5, seconds) * 1000))

    # Reviewer

    def fix_action(self, card: Any) -> tuple[str, Callable[[], None]] | None:
        """The fix the reviewer menu and the fix key (`fix_key`) offer."""
        if not mw or not mw.col:
            return None
        note = card.note()
        if TAG not in note.tags or MANUAL_TAG in note.tags:
            return None
        note_id = int(note.id)
        return "Fix this sentence...", lambda: self.feedback_dialog(note_id)

    def reviewer_menu(self, reviewer: Any, menu: Any) -> None:
        if not mw or not mw.col or not reviewer.card:
            return
        if found := self.fix_action(reviewer.card):
            label, open_dialog = found
            action = menu.addAction(label)
            qconnect(action.triggered, open_dialog)

    def feedback_dialog(self, note_id: int) -> None:
        note = mw.col.get_note(NoteId(note_id))
        parsed = parse(dict(note.items()))
        term = parsed.candidate.headword if parsed else "it"
        repairs = repairs_made(mw.col, note_id)
        body = [
            field(
                "text",
                text="What's wrong with it? The card is suspended until a repaired "
                "card fixes it. Leave everything blank for a different passage.",
            )
        ]
        if repairs >= MAX_REPAIRS:
            body.append(
                field(
                    "text",
                    text=f"This card has been repaired {repairs} times. It will now "
                    f"be tagged {MANUAL_TAG} for you to edit instead, unless you "
                    "split it.",
                )
            )
        body += [
            field("checkbox", "split", label=FEEDBACK_REASONS[REASON]),
            field(
                "input",
                "answered",
                label=f"I'm confusing {term} with",
                placeholder="The repaired card will rule it out",
            ),
            field("textarea", "note", placeholder="Anything else", rows=3),
            field(
                "row",
                align="end",
                body=[
                    field("button", "cancel", label="Cancel"),
                    field("button", "ok", label="OK"),
                ],
            ),
        ]

        def message(message: dict[str, Any]) -> None:
            if message.get("name") not in ("ok", "cancel"):
                return
            panel.close()
            if message["name"] == "ok" and mw and mw.col:
                values = message.get("values", {})
                self.submit_feedback(
                    note_id,
                    answered=str(values.get("answered") or ""),
                    note=str(values.get("note") or ""),
                    split=values.get("split") is True,
                )

        panel = panels.open_panel("Fix this sentence", message, width=520, height=420)
        panel.render(*body, submit="ok")

    def submit_feedback(
        self, note_id: int, *, answered: str, note: str, split: bool = False
    ) -> None:
        def done(result: Any) -> None:
            if result.handed_over:
                tooltip(f"Tagged {MANUAL_TAG} for you to edit.")
            else:
                tooltip("Held until a repaired card is ready.")
                self.retry_after.pop(note_id, None)
                self.kick()

        CollectionOp(
            parent=mw,
            op=lambda col: record_feedback(
                col, note_id, answered=answered, note=note, split=split
            ),
        ).success(done).failure(lambda exc: showWarning(str(exc))).run_in_background(
            initiator=self
        )

    # Attaching a book

    def attach_dialog(self) -> None:
        """QInputDialog, not aqt.utils.getText: Anki Shell's plugin host has
        only the former, and its QFileDialog can't pick files."""
        if not mw or not mw.col:
            return
        title = "Attach a book to English Frontier"
        pick = getattr(QFileDialog, "getOpenFileName", None)
        if callable(pick):
            path, _ = pick(mw, title, "", "EPUB books (*.epub)")
        else:
            path, ok = QInputDialog.getText(mw, title, "Path to the book's .epub file:")
            path = os.path.expanduser(path.strip()) if ok else ""
        if not path:
            return
        tag, ok = QInputDialog.getText(
            mw, title, "The tag every note from this book has (e.g. kasch):"
        )
        if not ok or not tag.strip():
            return
        self.attach(Path(path), tag.strip())

    def attach(self, path: Path, tag: str, slug: str = "") -> None:
        """The stored book is replaced only once its notes are adopted, so a
        failed attach of another edition can't strand the held notes."""

        def extracted(book: Book) -> None:
            CollectionOp(parent=mw, op=lambda col: attach_book(col, book, tag)).success(
                lambda result: self.attached(book, result)
            ).failure(lambda exc: showWarning(str(exc))).run_in_background(
                initiator=self
            )

        QueryOp(
            parent=mw, op=lambda _col: read_epub(path, slug), success=extracted
        ).failure(
            lambda exc: showWarning(f"Could not read the book: {exc}")
        ).without_collection().run_in_background()

    def attached(self, book: Book, result: Adoption) -> None:
        book.save(FOLDER / "books")
        self.books[book.slug] = book
        # Notes waiting for this book can be repaired now.
        self.retry_after = {
            n: t for n, t in self.retry_after.items() if t != float("inf")
        }
        lines = [
            f"{book.title}: {len(result.adopted)} notes are English Frontier notes."
        ]
        if result.skipped:
            lines.append(f"{len(result.skipped)} notes with the tag were left alone:")
            lines += [f"• note {nid}: {why}" for nid, why in result.skipped[:15]]
        showInfo("\n".join(lines), parent=mw, title="English Frontier")
        self.kick()

    # Repairs

    def kick(self) -> None:
        """Start the next repair, if a note is held and nothing is running."""
        if self.busy or not mw or not mw.col or self.stop.is_set():
            return
        now = time.time()
        waiting = [n for n in held_notes(mw.col) if self.retry_after.get(n, 0) <= now]
        if not waiting:
            if pending := [
                t for t in self.retry_after.values() if now < t < float("inf")
            ]:
                self.later(min(pending) - now)
            return
        if self.calls_left() < CALLS_PER_REPAIR:
            self.status = "Today's English Frontier calls are spent."
            self.later(3600)
            return
        note_id = waiting[0]
        slug = book_of(mw.col, mw.col.get_note(NoteId(note_id)))
        book = self.book(slug) if slug else None
        if book is None:
            # Attach the book again on this machine to repair its notes.
            self.retry_after[note_id] = float("inf")
            self.status = "A held note's book is not attached on this computer."
            return self.kick()
        job = repair_job(mw.col, note_id, book)
        if job is None:
            self.busy = True
            CollectionOp(
                parent=mw,
                op=lambda col: hand_over(
                    col, note_id, "its fields, passage or feedback changed"
                ),
            ).success(lambda _changes: self.settled()).failure(
                lambda exc: self.settled(note_id, exc)
            ).run_in_background(initiator=self)
            return
        self.run(job, book)

    def settled(self, note_id: int | None = None, exc: Exception | None = None) -> None:
        """An outcome landed (or failed to); the next held note may start."""
        self.busy = False
        if exc is not None and note_id is not None:
            self.status = f"English Frontier could not save a repair: {exc}"
            self.retry_after[note_id] = time.time() + RETRY_SECONDS
        self.kick()

    def run(self, job: Job, book: Book) -> None:
        self.busy = True
        self.day = mw.col.sched.today
        left = self.calls_left()
        config = {**self.config(), CALL_BUDGET: CallBudget(left)}
        stop = self.stop
        self.status = f"Repairing the card for {job.candidate.headword}…"

        def work() -> tuple[Any, int]:
            generator = CliGenerator(config, stop)
            try:
                return repair(
                    generator, job, book, config=config, stop=stop
                ), left - config[CALL_BUDGET].remaining
            except BaseException as exc:
                exc.calls = left - config[CALL_BUDGET].remaining  # type: ignore[attr-defined]
                raise

        day = self.day
        mw.taskman.run_in_background(
            work,
            lambda future: self.finished(job, stop, day, future),
            uses_collection=False,
        )

    def finished(self, job: Job, stop: Event, day: int, future: Any) -> None:
        try:
            result, calls = future.result()
        except BaseException as exc:
            result, calls = exc, getattr(exc, "calls", 0)
        # Calls made before a stop still count.
        self.spend(calls, day)
        if stop.is_set() or not mw.col:
            # A later profile's controller state is not this job's to touch.
            return
        self.status = ""
        if isinstance(result, CallBudgetExhausted):
            self.busy = False
            self.later(3600)
            return
        if isinstance(result, GenerationStopped):
            self.busy = False
            return
        if isinstance(result, BaseException):
            self.busy = False
            self.status = f"English Frontier repair failed: {result}"
            self.retry_after[job.note_id] = time.time() + RETRY_SECONDS
            self.later(RETRY_SECONDS)
            return
        # busy stays set until the outcome is saved, so no second repair of
        # this note starts in between.
        if isinstance(result, Repaired):
            CollectionOp(
                parent=mw,
                op=lambda col: Saved(
                    apply_repair(
                        col,
                        job,
                        result.candidate,
                        result.title,
                        result.more,
                        result.images,
                    ),
                    len(result.more),
                ),
            ).success(lambda saved: self.repaired(job, saved)).failure(
                lambda exc: self.settled(job.note_id, exc)
            ).run_in_background(initiator=self)
            return
        assert isinstance(result, Failed)
        self.retry_after[job.note_id] = time.time() + RETRY_SECONDS
        CollectionOp(
            parent=mw,
            op=lambda col: record_failure(
                col, job, result.reason, give_up=result.give_up
            ),
        ).success(lambda outcome: self.failed(job, outcome)).failure(
            lambda exc: self.settled(job.note_id, exc)
        ).run_in_background(initiator=self)

    def repaired(self, job: Job, saved: Saved) -> None:
        # A stale repair (the note or its feedback changed) wrote nothing.
        if saved.applied:
            others = f" and split off {saved.added} more" if saved.added else ""
            tooltip(f"Repaired the card for {job.candidate.headword}{others}.")
        self.settled()

    def failed(self, job: Job, outcome: Any) -> None:
        if outcome.handed_over:
            tooltip(f"Couldn't repair {job.candidate.headword}; tagged {MANUAL_TAG}.")
        self.settled()


class Saved:
    """apply_repair's result as a CollectionOp result: it needs `changes`."""

    def __init__(self, changes: OpChanges | None, added: int = 0) -> None:
        self.added = added
        self.applied = changes is not None
        self.changes = changes or OpChanges()


_controller: Controller | None = None


def install() -> None:
    global _controller
    if _controller is not None or not mw:
        return
    controller = _controller = Controller()
    action = QAction("Attach a book to English Frontier…", mw)
    qconnect(action.triggered, controller.attach_dialog)
    mw.form.menuTools.addAction(action)
    gui_hooks.profile_did_open.append(controller.opened)
    gui_hooks.profile_will_close.append(controller.closed)
    gui_hooks.sync_did_finish.append(controller.kick)
    gui_hooks.reviewer_will_show_context_menu.append(controller.reviewer_menu)
    fix_key.register(controller.fix_action)
    if mw.col:
        controller.opened()
