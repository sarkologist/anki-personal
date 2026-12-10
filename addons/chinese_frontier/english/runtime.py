# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html
"""English Frontier in Anki: attach a book, take feedback from the
reviewer, and repair held notes one at a time in the background."""

from __future__ import annotations

import json
import time
from pathlib import Path
from threading import Event
from typing import Any

from anki.collection import OpChanges
from anki.notes import NoteId
from aqt import gui_hooks, mw
from aqt.operations import CollectionOp, QueryOp
from aqt.qt import QAction, QFileDialog, QTimer, qconnect
from aqt.utils import getText, showInfo, showWarning, tooltip

from .. import panels
from ..panels import field
from ..providers import (
    CALL_BUDGET,
    CallBudget,
    CallBudgetExhausted,
    CliGenerator,
    GenerationStopped,
)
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
    settings,
)
from .generation import Failed, Repaired, repair

MODULE = __name__.split(".")[0]
FOLDER = Path(__file__).resolve().parents[1] / "user_files"
DEFAULT_CALLS_PER_DAY = 20
# A repair is up to three calls: writer, one writer retry, reviewer.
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

    # Settings and state

    def config(self) -> dict[str, Any]:
        base = mw.addonManager.getConfig(MODULE) or {}
        return {**base, **base.get("english", {})}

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

    def spend(self, calls: int) -> None:
        day = mw.col.sched.today
        left = self.calls_left()
        cap = self.cap()
        FOLDER.mkdir(parents=True, exist_ok=True)
        self.state_path().write_text(
            json.dumps({"day": day, "calls": cap - left + calls}), encoding="utf-8"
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

    def reviewer_menu(self, reviewer: Any, menu: Any) -> None:
        if not mw or not mw.col or not reviewer.card:
            return
        note = reviewer.card.note()
        if TAG not in note.tags or MANUAL_TAG in note.tags:
            return
        note_id = int(note.id)
        action = menu.addAction("Fix this sentence...")
        qconnect(action.triggered, lambda: self.feedback_dialog(note_id))

    def feedback_dialog(self, note_id: int) -> None:
        note = mw.col.get_note(NoteId(note_id))
        parsed = parse(dict(note.items()))
        term = parsed.candidate.headword if parsed else "it"
        repairs = len(
            settings(mw.col)["notes"].get(str(note_id), {}).get("feedback", [])
        )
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
                    f"be tagged {MANUAL_TAG} for you to edit instead.",
                )
            )
        body += [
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
                )

        panel = panels.open_panel("Fix this sentence", message, width=520, height=420)
        panel.render(*body, submit="ok")

    def submit_feedback(self, note_id: int, *, answered: str, note: str) -> None:
        def done(result: Any) -> None:
            if result.handed_over:
                tooltip(f"Tagged {MANUAL_TAG} for you to edit.")
            else:
                tooltip("Held until a repaired card is ready.")
                self.retry_after.pop(note_id, None)
                self.kick()

        CollectionOp(
            parent=mw,
            op=lambda col: record_feedback(col, note_id, answered=answered, note=note),
        ).success(done).failure(lambda exc: showWarning(str(exc))).run_in_background(
            initiator=self
        )

    # Attaching a book

    def attach_dialog(self) -> None:
        if not mw or not mw.col:
            return
        path, _ = QFileDialog.getOpenFileName(
            mw, "Attach a book to English Frontier", "", "EPUB books (*.epub)"
        )
        if not path:
            return
        tag, ok = getText(
            "The tag every note from this book has (e.g. kasch):",
            parent=mw,
            title="English Frontier",
        )
        if not ok or not tag.strip():
            return
        tag = tag.strip()

        def extracted(book: Book) -> None:
            self.books[book.slug] = book
            CollectionOp(parent=mw, op=lambda col: attach_book(col, book, tag)).success(
                lambda result: self.attached(book, result)
            ).failure(lambda exc: showWarning(str(exc))).run_in_background(
                initiator=self
            )

        def extract() -> Book:
            book = read_epub(Path(path))
            book.save(FOLDER / "books")
            return book

        QueryOp(parent=mw, op=lambda _col: extract(), success=extracted).failure(
            lambda exc: showWarning(f"Could not read the book: {exc}")
        ).without_collection().run_in_background()

    def attached(self, book: Book, result: Adoption) -> None:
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
            CollectionOp(
                parent=mw,
                op=lambda col: hand_over(col, note_id, "its fields or passage changed"),
            ).success(lambda _changes: self.kick()).run_in_background(initiator=self)
            return
        self.run(job, book)

    def run(self, job: Job, book: Book) -> None:
        self.busy = True
        left = self.calls_left()
        config = {**self.config(), CALL_BUDGET: CallBudget(left)}
        stop = self.stop
        self.status = f"Repairing the card for {job.candidate.headword}…"

        def work() -> tuple[Any, int]:
            generator = CliGenerator(config, stop)
            try:
                return repair(generator, job, book), left - config[
                    CALL_BUDGET
                ].remaining
            except BaseException as exc:
                exc.calls = left - config[CALL_BUDGET].remaining  # type: ignore[attr-defined]
                raise

        mw.taskman.run_in_background(
            work, lambda future: self.finished(job, stop, future), uses_collection=False
        )

    def finished(self, job: Job, stop: Event, future: Any) -> None:
        self.busy = False
        self.status = ""
        if stop.is_set() or not mw.col:
            return
        try:
            result, calls = future.result()
        except CallBudgetExhausted as exc:
            self.spend(getattr(exc, "calls", 0))
            self.later(3600)
            return
        except GenerationStopped:
            return
        except Exception as exc:
            self.spend(getattr(exc, "calls", 0))
            self.status = f"English Frontier repair failed: {exc}"
            self.retry_after[job.note_id] = time.time() + RETRY_SECONDS
            self.later(RETRY_SECONDS)
            return
        self.spend(calls)
        if isinstance(result, Repaired):
            CollectionOp(
                parent=mw,
                op=lambda col: (
                    apply_repair(col, job, result.candidate, result.title)
                    or OpChanges()
                ),
            ).success(lambda _c: self.repaired(job)).run_in_background(initiator=self)
            return
        assert isinstance(result, Failed)
        self.retry_after[job.note_id] = time.time() + RETRY_SECONDS
        CollectionOp(
            parent=mw,
            op=lambda col: record_failure(
                col, job, result.reason, give_up=result.give_up
            ),
        ).success(lambda outcome: self.failed(job, outcome)).run_in_background(
            initiator=self
        )

    def repaired(self, job: Job) -> None:
        tooltip(f"Repaired the card for {job.candidate.headword}.")
        self.kick()

    def failed(self, job: Job, outcome: Any) -> None:
        if outcome.handed_over:
            tooltip(f"Couldn't repair {job.candidate.headword}; tagged {MANUAL_TAG}.")
        self.kick()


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
    if mw.col:
        controller.opened()
