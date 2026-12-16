# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html

"""Learner feedback on generated notes: repair requests, reported
confusions, and the hold that keeps a rejected sentence out of reviews
until its repair lands. The French collection shares these helpers."""

from __future__ import annotations

import html
import json
import time
from dataclasses import dataclass
from typing import Any, Callable

from anki.cards import CardId
from anki.collection import Collection, OpChanges
from anki.consts import QUEUE_TYPE_MANUALLY_BURIED, QUEUE_TYPE_SUSPENDED
from anki.notes import NoteId

from . import categories, split
from .core import (
    CLOZE,
    GENERATED_TAG,
    MANUAL_TAG,
    MODEL_NAME,
    ValidationError,
    plain_text,
    presentation_fingerprint,
)
from .lexicon import is_word
from .notes import (
    FEEDBACK_TAG,
    HOLD_TAG,
    MAX_REPAIRS,
    REPAIR_TAG,
    _json_field,
    existing_candidate,
    reported_confusions,
)


def request_repair(col: Collection, note_id: int) -> OpChanges:
    note = col.get_note(NoteId(note_id))
    if GENERATED_TAG not in note.tags or note.note_type()["name"] != MODEL_NAME:
        raise ValueError(
            "Only generated Chinese Frontier notes can be replaced automatically"
        )
    if REPAIR_TAG not in note.tags:
        note.tags.append(REPAIR_TAG)
    return col.update_note(note)


@dataclass
class FeedbackResult:
    changes: OpChanges
    # Too many repairs: the note now waits for the learner to edit it.
    handed_over: bool


def repair_count(note: Any) -> int:
    return split.repairs_since_split(_json_field(note["Source"]))


def hands_over(note: Any, reasons: tuple[str, ...]) -> bool:
    """Whether this feedback is one repair too many; a split starts anew instead."""
    return repair_count(note) >= MAX_REPAIRS and split.REASON not in reasons


def _other_words(words: Any, word: str) -> list[str]:
    """The words that are not Chinese words other than the answer."""
    return [w for w in words if not is_word(w) or w in word or word in w]


def record_feedback(
    col: Collection,
    note_id: int,
    *,
    reasons: tuple[str, ...] = (),
    note: str = "",
    avoid_words: tuple[str, ...] = (),
    answered: str = "",
    values: dict[str, str] | None = None,
) -> FeedbackResult:
    """Keep the learner's complaint on the note and queue a repair that must fix it.

    With no reasons, note or words, this is a plain reroll that still avoids the
    current sentence. The complaints stay for later audits."""
    target = col.get_note(NoteId(note_id))
    if GENERATED_TAG not in target.tags or target.note_type()["name"] != MODEL_NAME:
        raise ValueError(
            "Only generated Chinese Frontier notes can be replaced automatically"
        )
    data = _json_field(target["Source"])
    word = str(data.get("word", ""))
    learnt = categories.structured(
        col, reasons, values or {}, lambda ws: _other_words(ws, word)
    )
    avoid_words = tuple(dict.fromkeys(w.strip() for w in avoid_words if w.strip()))
    if bad := _other_words(avoid_words, word):
        raise ValueError(
            "Words to avoid must be Chinese words other than the answer: "
            + ", ".join(bad)
        )
    handed_over = hands_over(target, reasons)
    if answered.strip():
        _record_confusion(target, answered.strip())
        data = _json_field(target["Source"])
    entries = data.get("feedback")
    entries = entries if isinstance(entries, list) else []
    try:
        sentence = existing_candidate(dict(target.items()), word).sentence
    except ValidationError:
        sentence = plain_text(
            CLOZE.sub(lambda m: m[2].split("::", 1)[0], target["Text"])
        )
    answered = answered.strip()
    data.pop("handed_over", None)
    split.asked(f"note:{note_id}")
    if REPAIR_TAG not in target.tags:
        # Feedback an earlier repair answered no longer asks for a split.
        split.settle(data, split.DECLINED)
    entries.append(
        {
            "reasons": list(reasons),
            "note": note.strip()[:500],
            "avoid_words": list(avoid_words),
            "answered": answered,
            "sentence": sentence,
            "rejected": True,
            **learnt,
            **({} if handed_over else split.entry_state(reasons, note)),
        }
    )
    data["feedback"] = entries
    target["Source"] = html.escape(json.dumps(data, ensure_ascii=False))
    tags = [t for t in target.tags if t not in (REPAIR_TAG, MANUAL_TAG)]
    tags.append(MANUAL_TAG if handed_over else REPAIR_TAG)
    tags.extend(
        categories.feedback_tags(FEEDBACK_TAG, entries[-1], categories.known_keys(col))
    )
    target.tags = list(dict.fromkeys(tags))
    return FeedbackResult(_save_feedback(col, target, handed_over), handed_over)


def _save_feedback(
    col: Collection,
    note: Any,
    handed_over: bool,
    hold_tag: str = HOLD_TAG,
    presentation: Callable[[dict[str, str]], str] = presentation_fingerprint,
) -> OpChanges:
    """Save the note; a queued repair keeps its cards out of reviews until it lands.

    Burying lasted only until the next day, so a deferred repair brought the
    rejected sentence back. The hold tag keeps the suspended note eligible for
    the repair, which releases it. A note handed over to the learner is released."""
    undo = col.add_custom_undo_entry("Fix this sentence")
    cards = note.cards()
    held = _drop_hold(note, hold_tag)
    if not handed_over:
        # Only cards the hold suspends come back; the learner's own suspensions stay.
        held = list(
            dict.fromkeys(
                held + [c.id for c in cards if c.queue != QUEUE_TYPE_SUSPENDED]
            )
        )
        data = _json_field(note["Source"])
        data.update(held=held, held_at=time.time())
        note["Source"] = html.escape(json.dumps(data, ensure_ascii=False))
        note.tags.append(hold_tag)
    else:
        # The learner is asked to edit this note until its sentence changes.
        data = _json_field(note["Source"])
        data["handed_over"] = presentation(dict(note.items()))
        note["Source"] = html.escape(json.dumps(data, ensure_ascii=False))
    col.update_note(note)
    if handed_over:
        _release(col, cards, held)
    elif held:
        col.sched.suspend_cards([CardId(cid) for cid in held])
    return col.merge_undo_entries(undo)


def _drop_hold(note: Any, hold_tag: str) -> list[int]:
    """Remove a hold from the note, returning the cards it suspended."""
    if hold_tag not in note.tags:
        return []
    note.tags = [t for t in note.tags if t != hold_tag]
    data = _json_field(note["Source"])
    held = data.pop("held", [])
    data.pop("held_at", None)
    note["Source"] = html.escape(json.dumps(data, ensure_ascii=False))
    return [int(cid) for cid in held] if isinstance(held, list) else []


def _release(col: Collection, cards: list[Any], held: list[int]) -> None:
    """Return cards to reviews once their repair lands."""
    # Repairs requested before holds existed buried the cards instead.
    if ids := [c.id for c in cards if c.queue == QUEUE_TYPE_MANUALLY_BURIED]:
        col.sched.unbury_cards(ids)
    if ids := [c.id for c in cards if c.id in held]:
        col.sched.unsuspend_cards(ids)


def release_hold(col: Collection, note_id: int, hold_tag: str = HOLD_TAG) -> OpChanges:
    """Return a held note to reviews unrepaired; a later repair still replaces it."""
    note = col.get_note(NoteId(note_id))
    if hold_tag not in note.tags:
        return OpChanges()
    undo = col.add_custom_undo_entry("Release held card")
    held = _drop_hold(note, hold_tag)
    col.update_note(note)
    _release(col, note.cards(), held)
    return col.merge_undo_entries(undo)


def dismiss_handover(col: Collection, note_id: int) -> OpChanges:
    """Stop asking the learner to edit a handed-over note."""
    note = col.get_note(NoteId(note_id))
    data = _json_field(note["Source"])
    data.pop("handed_over", None)
    note["Source"] = html.escape(json.dumps(data, ensure_ascii=False))
    return col.update_note(note)


def report_confusion(col: Collection, note_id: int, word: str) -> OpChanges:
    """Record a word the learner mixes up with the target for a contrast pair."""
    note = col.get_note(NoteId(note_id))
    if GENERATED_TAG not in note.tags or note.note_type()["name"] != MODEL_NAME:
        raise ValueError("Only generated Chinese Frontier notes can record a confusion")
    _record_confusion(note, word)
    if REPAIR_TAG not in note.tags:
        note.tags.append(REPAIR_TAG)
    return col.update_note(note)


def _record_confusion(note: Any, word: str) -> None:
    word = word.strip()
    data = _json_field(note["Source"])
    if not is_word(word) or word == data.get("word"):
        raise ValueError("Enter the other Chinese word you answered")
    prior = reported_confusions(dict(note.items()))
    words = (*(other for other in prior if other != word), word)
    previous = data.get("disambiguation")
    previous = previous if isinstance(previous, dict) else {}
    data["disambiguation"] = {
        **previous,
        "with": words[0] if len(words) == 1 else list(words),
        "latest": word,
        "feedback": "Learner answered " + ", ".join(words) + ".",
        "previous_text": previous.get("previous_text", note["Text"]),
    }
    note["Source"] = html.escape(json.dumps(data, ensure_ascii=False))
