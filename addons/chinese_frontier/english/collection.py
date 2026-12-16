# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html
"""English Frontier notes in the collection: attaching a book adopts the
notes made from it, and learner feedback holds a note until its repair lands.

The note is the record: its fields parse back into a candidate. The synced
config holds only books and the notes with feedback, since Anki sends the
whole config on every sync."""

from __future__ import annotations

import copy
import re
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from anki.cards import CardId
from anki.collection import Collection, OpChanges
from anki.consts import QUEUE_TYPE_SUSPENDED
from anki.decks import DeckId
from anki.notes import Note, NoteId

from ..illustrations import answer_image
from .book import Book
from .cards import Candidate, parse, render

CONFIG = "englishFrontier"
TAG = "english-frontier"
# The learner rejected the card, so it stays suspended until a repair lands.
HOLD_TAG = "english-frontier::held"
# Repairs gave up; the learner is asked to edit or delete the note.
MANUAL_TAG = "english-frontier::manual"
# Feedback entries before a note is handed over instead of repaired again.
MAX_REPAIRS = 3
# Failed repair attempts on one piece of feedback before handing over.
MAX_ATTEMPTS = 3


def settings(col: Collection) -> dict[str, Any]:
    value = copy.deepcopy(col.get_config(CONFIG, {}) or {})
    value.setdefault("books", {})
    value.setdefault("notes", {})
    return value


def _has_tag(note: Note, tag: str) -> bool:
    tag = tag.casefold()
    return any(
        t.casefold() == tag or t.casefold().startswith(tag + "::") for t in note.tags
    )


def is_frontier(note: Note) -> bool:
    return TAG in note.tags


def book_of(col: Collection, note: Note) -> str | None:
    for slug, book in settings(col)["books"].items():
        if _has_tag(note, book["tag"]):
            return slug
    return None


@dataclass
class Adoption:
    changes: OpChanges
    adopted: list[int] = field(default_factory=list)
    # Note id and why it was not adopted.
    skipped: list[tuple[int, str]] = field(default_factory=list)


def attach_book(col: Collection, book: Book, tag: str) -> Adoption:
    """Adopt the notes tagged with `tag` whose fields parse and whose passage
    is in the book. Running it again adopts notes added since."""
    tag = tag.strip()
    if not tag or re.search(r'[\s"*]', tag):
        raise ValueError("Enter the one tag the book's notes share")
    undo = col.add_custom_undo_entry("Attach book")
    adopted, skipped, labels, notes = [], [], Counter(), []
    for nid in col.find_notes(f'"tag:{tag}"'):
        note = col.get_note(nid)
        parsed = parse(dict(note.items()))
        if parsed is None:
            skipped.append((int(nid), "its fields aren't in the book-card format"))
            continue
        if book.locate(parsed.candidate.passage) is None:
            skipped.append((int(nid), "its passage isn't in the book"))
            continue
        labels[parsed.label] += 1
        adopted.append(int(nid))
        if TAG not in note.tags:
            note.tags.append(TAG)
            notes.append(note)
    if not adopted:
        raise ValueError(f"No notes tagged {tag} come from {book.title}")
    data = settings(col)
    data["books"][book.slug] = {
        "title": book.title,
        "author": book.author,
        "tag": tag,
        "label": labels.most_common(1)[0][0],
    }
    col.update_notes(notes)
    col.set_config(CONFIG, data, undoable=True)
    return Adoption(col.merge_undo_entries(undo), adopted, skipped)


@dataclass
class FeedbackResult:
    changes: OpChanges
    handed_over: bool


def _made(record: dict[str, Any]) -> int:
    """Feedback since the card was last split: the split began a new one."""
    entries = record.get("feedback", [])
    done = [i for i, e in enumerate(entries) if e.get("repaired", {}).get("added")]
    return len(entries) - (done[-1] + 1 if done else 0)


def repairs_made(col: Collection, note_id: int) -> int:
    return _made(settings(col)["notes"].get(str(note_id), {}))


def record_feedback(
    col: Collection,
    note_id: int,
    *,
    answered: str = "",
    note: str = "",
    split: bool = False,
) -> FeedbackResult:
    """Keep the learner's complaint and hold the note until a repair fixes it.

    A blank complaint still asks for a different card; `split` asks for
    several, also when plain repairs have run out."""
    target = col.get_note(NoteId(note_id))
    if not is_frontier(target):
        raise ValueError("Only English Frontier notes can be repaired")
    answered = answered.strip()
    parsed = parse(dict(target.items()))
    if parsed and answered.casefold() in (
        parsed.candidate.term.casefold(),
        parsed.candidate.headword.casefold(),
    ):
        raise ValueError("Enter the other answer you gave, not the card's own term")
    data = settings(col)
    record = data["notes"].setdefault(str(note_id), {})
    entries = record.setdefault("feedback", [])
    handed_over = (_made(record) >= MAX_REPAIRS and not split) or parsed is None
    entries.append(
        {
            "answered": answered[:200],
            "note": note.strip()[:500],
            "passage": parsed.candidate.passage if parsed else "",
            "at": int(time.time()),
            **({"split": True} if split else {}),
        }
    )
    record.pop("attempts", None)
    record.pop("lessons", None)
    undo = col.add_custom_undo_entry("Fix this sentence")
    if handed_over:
        _hand_over(col, target, record, "the note was edited" if parsed is None else "")
    else:
        cards = target.cards()
        held = list(
            dict.fromkeys(
                record.get("held", [])
                + [c.id for c in cards if c.queue != QUEUE_TYPE_SUSPENDED]
            )
        )
        record.update(held=held, held_at=time.time())
        if HOLD_TAG not in target.tags:
            target.tags.append(HOLD_TAG)
        col.update_note(target)
        if held:
            col.sched.suspend_cards([CardId(c) for c in held])
    col.set_config(CONFIG, data, undoable=True)
    return FeedbackResult(col.merge_undo_entries(undo), handed_over)


def _release(col: Collection, note: Note, record: dict[str, Any]) -> None:
    """Drop the hold and return the cards it suspended, not the learner's own."""
    held = set(record.pop("held", []))
    record.pop("held_at", None)
    note.tags = [t for t in note.tags if t != HOLD_TAG]
    if ids := [c.id for c in note.cards() if c.id in held]:
        col.sched.unsuspend_cards(ids)


def _hand_over(
    col: Collection, note: Note, record: dict[str, Any], reason: str
) -> None:
    _release(col, note, record)
    record.pop("attempts", None)
    record["handed_over"] = reason or "too many repairs"
    if MANUAL_TAG not in note.tags:
        note.tags.append(MANUAL_TAG)
    col.update_note(note)


def release_hold(col: Collection, note_id: int) -> OpChanges:
    """Return a held note to reviews unrepaired."""
    note = col.get_note(NoteId(note_id))
    data = settings(col)
    record = data["notes"].get(str(note_id))
    if HOLD_TAG not in note.tags or record is None:
        return OpChanges()
    undo = col.add_custom_undo_entry("Release held card")
    _release(col, note, record)
    col.update_note(note)
    col.set_config(CONFIG, data, undoable=True)
    return col.merge_undo_entries(undo)


def held_notes(col: Collection) -> list[int]:
    """Held notes, the longest-waiting first."""
    records = settings(col)["notes"]
    held = [
        (records.get(str(nid), {}).get("held_at", 0), int(nid))
        for nid in col.find_notes(f'"tag:{HOLD_TAG}"')
    ]
    return [nid for _at, nid in sorted(held)]


@dataclass(frozen=True)
class Job:
    """A repair to run without the collection: everything the model needs."""

    note_id: int
    book: str
    candidate: Candidate
    label: str
    title: str
    feedback: tuple[dict[str, Any], ...]
    lessons: tuple[str, ...]
    # The fields it was made from; a repair of anything else is stale.
    fields: tuple[str, str, str]


def repair_job(col: Collection, note_id: int, book: Book) -> Job | None:
    """None when the note's fields no longer parse or its passage left the book."""
    note = col.get_note(NoteId(note_id))
    parsed = parse(dict(note.items()))
    located = parsed and book.locate(parsed.candidate.passage)
    if not parsed or not located:
        return None
    record = settings(col)["notes"].get(str(note_id))
    if not record or not record.get("feedback"):
        # Held with no feedback: another device's config write won the sync.
        return None
    return Job(
        note_id,
        book.slug,
        replace(parsed.candidate, chapter=located[0]),
        parsed.label,
        parsed.title,
        tuple(record.get("feedback", [])),
        tuple(record.get("lessons", [])),
        (note["Text"], note["Extra"], note["source"]),
    )


def _current(
    col: Collection, job: Job
) -> tuple[Note, dict[str, Any], dict[str, Any]] | None:
    note = col.get_note(NoteId(job.note_id))
    data = settings(col)
    record = data["notes"].get(str(job.note_id))
    if (
        HOLD_TAG not in note.tags
        or record is None
        or list(record.get("feedback", [])) != list(job.feedback)
        or (note["Text"], note["Extra"], note["source"]) != job.fields
    ):
        return None
    return note, data, record


def _chapter_tag(name: str) -> str | None:
    if name == "introduction":
        return "intro"
    if m := re.fullmatch(r"chapter(\d+)", name):
        return f"ch{int(m[1]):02d}"
    return None


def _move_chapter(tags: list[str], book_tag: str, old: str, new: str) -> list[str]:
    """The tags with the book's chapter tag changed, if the note has one."""
    before, after = _chapter_tag(old), _chapter_tag(new)
    if not (book_tag and before and after):
        return tags
    return [f"{book_tag}::{after}" if t == f"{book_tag}::{before}" else t for t in tags]


def apply_repair(
    col: Collection,
    job: Job,
    candidate: Candidate,
    title: str,
    more: Sequence[tuple[Candidate, str]] = (),
    images: Sequence[dict[str, Any] | None] = (),
) -> OpChanges | None:
    """Rewrite the note in place, keeping its ids and scheduling, and release it.

    The other cards of a split become new notes beside it. None when the note
    changed since the job was made."""
    current = _current(col, job)
    if current is None:
        return None
    note, data, record = current
    undo = col.add_custom_undo_entry("Repair English Frontier card")
    for name, value in render(candidate, label=job.label, title=title).items():
        note[name] = value
    if images:
        note["Extra"] += answer_image(col, images[0])
    book_tag = data["books"].get(job.book, {}).get("tag", "")
    chapter = job.candidate.chapter
    own = {t.casefold() for t in (HOLD_TAG, MANUAL_TAG, "leech")}
    shared = [t for t in note.tags if t.casefold() not in own]
    note.tags = _move_chapter(note.tags, book_tag, chapter, candidate.chapter)
    first = min(note.cards(), key=lambda card: card.ord)
    added = []
    for other, other_title in more:
        extra = col.new_note(note.note_type())
        for name, value in render(other, label=job.label, title=other_title).items():
            extra[name] = value
        if images:
            extra["Extra"] += answer_image(col, images[len(added) + 1])
        extra.tags = _move_chapter(shared, book_tag, chapter, other.chapter)
        col.add_note(extra, DeckId(first.odid or first.did))
        added.append(int(extra.id))
    record["feedback"][-1]["repaired"] = {
        "passage": candidate.passage,
        "at": int(time.time()),
        **({"added": added} if added else {}),
    }
    record.pop("attempts", None)
    record.pop("lessons", None)
    _release(col, note, record)
    col.update_note(note)
    col.set_config(CONFIG, data, undoable=True)
    return col.merge_undo_entries(undo)


@dataclass
class FailureResult:
    changes: OpChanges
    handed_over: bool


def record_failure(
    col: Collection, job: Job, reason: str, *, give_up: bool = False
) -> FailureResult:
    """Keep why a repair failed for the next attempt; hand over after the last."""
    current = _current(col, job)
    if current is None:
        return FailureResult(OpChanges(), False)
    note, data, record = current
    undo = col.add_custom_undo_entry("English Frontier repair failed")
    record["attempts"] = record.get("attempts", 0) + 1
    record["lessons"] = (record.get("lessons", []) + [reason[:400]])[-MAX_ATTEMPTS:]
    handed_over = give_up or record["attempts"] >= MAX_ATTEMPTS
    if handed_over:
        _hand_over(col, note, record, reason[:400])
    col.set_config(CONFIG, data, undoable=True)
    return FailureResult(col.merge_undo_entries(undo), handed_over)


def hand_over(col: Collection, note_id: int, reason: str) -> OpChanges:
    """Give a held note back to the learner, e.g. when it can't be parsed."""
    note = col.get_note(NoteId(note_id))
    data = settings(col)
    record = data["notes"].setdefault(str(note_id), {})
    undo = col.add_custom_undo_entry("English Frontier hand-over")
    _hand_over(col, note, record, reason)
    col.set_config(CONFIG, data, undoable=True)
    return col.merge_undo_entries(undo)
