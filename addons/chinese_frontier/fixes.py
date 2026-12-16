# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html

"""Fixes of the learner's own cards (FIX_USER_CARDS.md): what a card
tests, the pending-fix records, and the adopted note that takes over the
card's schedule."""

from __future__ import annotations

import html
import json
import re
import time
from dataclasses import dataclass
from typing import Any, Callable

from anki.cards import CardId
from anki.collection import Collection, OpChanges
from anki.decks import DeckId
from anki.notes import NoteId

from . import categories, split
from .core import (
    EXCLUDE_TAG,
    GENERATED_TAG,
    MODEL_NAME,
    Source,
    cloze_field,
    cloze_words,
    fingerprint,
    plain_text,
)
from .feedback import (
    _drop_hold,
    _other_words,
)
from .lexicon import Lexicon, is_word
from .notes import (
    FEEDBACK_TAG,
    HOLD_TAG,
    KEY_PREFIX,
    REPAIR_TAG,
    SETTINGS_KEY,
    _basic_words,
    _descendants,
    _json_field,
    _learner_feedback,
    _reported_confusions,
    _unfold,
    _whole_words,
    is_generated,
)
from .parts import FIXES_KEY, RESTORED_TAG, STORE

KEY_TAKEN = "another Chinese Frontier note tests this word with this meaning"
PENDING_TAG = "chinese-frontier::fix-pending"
ADOPTED_TAG = "chinese-frontier::adopted"
SCHEDULING = (
    "type",
    "ivl",
    "factor",
    "reps",
    "lapses",
    "left",
    "flags",
    "memory_state",
    "desired_retention",
    # FSRS measures elapsed time from the last review, not from the revlog.
    "last_review_time",
    "decay",
)
SEGMENT_BREAK = re.compile(r"<(?:br|/?div|/?p)\b[^>]*>", re.IGNORECASE)


@dataclass(frozen=True)
class FixTarget:
    # The default first; the learner may type another.
    words: tuple[str, ...]
    meaning: str
    sentence: str
    cloze: bool


def fix_target(
    fields: dict[str, str],
    model: dict[str, Any],
    ordinal: int,
    deck_name: str,
    config: dict[str, Any],
    lexicon: Lexicon | None = None,
) -> FixTarget | None:
    """What a learner's own card tests, or None when no Chinese word can be read."""
    if model["type"] == 0:
        words, _level = _basic_words(
            fields, model, ordinal, deck_name, str(config.get("front_field", "Front"))
        )
        meaning = plain_text(fields.get(str(config.get("back_field", "Back")), ""))
        return FixTarget(words, meaning, "", False) if words else None
    qfmt = model["tmpls"][0]["qfmt"]
    clozed = [value for name, value in fields.items() if cloze_field(qfmt, name)]
    hidden = [word for value in clozed for word in cloze_words(value, ordinal)]
    if not hidden:
        return None
    whole = (
        [word for value in clozed for word in _whole_words(value, ordinal, lexicon)]
        if lexicon
        else []
    )
    segments = [
        plain_text(_unfold(part))
        for value in clozed
        for part in SEGMENT_BREAK.split(value)
    ]
    chinese = [part for part in segments if any(is_word(char) for char in part)]
    other = [part for part in segments if part and part not in chinese]
    extras = [
        plain_text(_unfold(value))
        for name, value in fields.items()
        if not cloze_field(qfmt, name) and "extra" in name.casefold()
    ]
    meaning = " · ".join(dict.fromkeys(part for part in other + extras if part))
    return FixTarget(
        tuple(dict.fromkeys(whole + hidden)), meaning[:500], " ".join(chinese), True
    )


def adopted_original(note: Any) -> dict[str, Any] | None:
    """The learner card an adopted note replaced, unless it was restored."""
    if not is_generated(note) or RESTORED_TAG in note.tags:
        return None
    return _adopted(_json_field(note["Source"]))


def _adopted(data: dict[str, Any]) -> dict[str, Any] | None:
    adopted = data.get("adopted")
    return adopted if isinstance(adopted, dict) else None


def _primary_scope(col: Collection) -> set[int]:
    deck_id = int(col.get_config(SETTINGS_KEY, {}).get("deck_id", 0))
    decks = {int(deck["id"]): deck for deck in col.decks.all()}
    return _descendants(decks, deck_id) if deck_id in decks else set()


def fix_target_for_card(
    col: Collection,
    card_id: int,
    config: dict[str, Any],
    lexicon: Lexicon | None = None,
) -> FixTarget | None:
    """Fixable learner cards live in the chosen deck tree, outside automation."""
    card = col.get_card(CardId(card_id))
    note = card.note()
    home = card.odid or card.did
    if (
        home not in _primary_scope(col)
        or is_generated(note)
        or any(tag.casefold() in ("leech", EXCLUDE_TAG) for tag in note.tags)
    ):
        return None
    return fix_target(
        dict(note.items()),
        note.note_type(),
        card.ord,
        col.decks.name(DeckId(home)),
        config,
        lexicon,
    )


def _fix_problem(
    col: Collection, card_id: int, record: dict[str, Any], primary_scope: set[int]
) -> tuple[int, str]:
    """The original's home deck, and why its pending fix cannot proceed."""
    row = col.db.first(
        "select c.did,c.odid,c.queue,n.mid,n.flds from cards c join notes n on n.id=c.nid "
        "where c.id=?",
        card_id,
    )
    if not row:
        return 0, "original card was deleted"
    did, odid, queue, mid, joined = row
    home = odid or did
    if home not in primary_scope:
        return home, "original card left the chosen deck"
    if queue != -1:
        # Swapping now would leave both cards in review.
        return home, "original card was unsuspended"
    model = col.models.get(mid)
    fields = {
        item["name"]: value
        for item, value in zip(model["flds"], joined.split("\x1f"), strict=True)
    }
    if fingerprint(fields, []) != record.get("fingerprint"):
        return home, "original note was edited"
    return home, ""


def _fix_source(card_id: int, home: int, record: dict[str, Any]) -> Source:
    complaints, avoid, rejected = _learner_feedback(record)
    word = str(record.get("word", ""))
    return Source(
        card_id,
        int(record.get("note_id", 0)),
        home,
        word,
        str(record.get("definition", "")),
        str(record.get("fingerprint", "")),
        avoid_sentence=str(record.get("sentence", "")),
        existing_cards=1,
        reported_confusions=tuple(w for w in _reported_confusions(record) if w != word),
        force_repair=True,
        learner_feedback=complaints,
        avoid_words=avoid,
        rejected_sentences=rejected,
    )


def splitting_fixes(col: Collection) -> set[str]:
    """Keys of pending fixes whose feedback may still split them."""
    return {
        str(record.get("key", ""))
        for card_id, record in col.get_config(FIXES_KEY, {}).items()
        if isinstance(record, dict) and split.undecided(record, f"fix:{card_id}")
    }


def _fix_sources(
    col: Collection, primary_scope: set[int], skip: Callable[[str], None]
) -> tuple[list[Source], set[int]]:
    """Sources for pending fixes, and every card with a pending record."""
    sources = []
    records = col.get_config(FIXES_KEY, {})
    for raw_id, record in records.items():
        if not isinstance(record, dict):
            continue
        home, problem = _fix_problem(col, int(raw_id), record, primary_scope)
        if problem:
            # The card stays suspended until the learner cancels; never guess.
            skip("fix stalled: " + problem)
        else:
            sources.append(_fix_source(int(raw_id), home, record))
    return sources, {int(card_id) for card_id in records}


def _unique_fixes(
    fix_sources: list[Source], existing_keys: set[str], skip: Callable[[str], None]
) -> list[Source]:
    """One note per key: repairs find their note by key alone."""
    unique: dict[str, Source] = {}
    for source in fix_sources:
        if source.key in existing_keys or source.key in unique:
            skip("fix stalled: " + KEY_TAKEN)
        else:
            unique[source.key] = source
    return list(unique.values())


def _scheduling(card: Any) -> tuple:
    due = card.odue if card.odid else card.due
    return (card.queue, due, *(getattr(card, name) for name in SCHEDULING))


def _copy_scheduling(source: Any, target: Any) -> None:
    """Carry progress over verbatim; a suspended card's queue follows its type."""
    for name in SCHEDULING:
        setattr(target, name, getattr(source, name))
    due = source.odue if source.odid else source.due
    if target.odid:
        target.odue = due
    else:
        target.due = due
    if target.type in (1, 3):
        # Intraday learning is due at a timestamp, interday learning on a day.
        target.queue = 1 if due > 1_000_000_000 else 3
    else:
        target.queue = target.type


def _adoption_metadata(col: Collection, source: Source, fixes: dict[str, Any]) -> str:
    """The learner's card and feedback move into the new note's Source."""
    record = fixes[str(source.card_id)]
    original = col.get_card(CardId(source.card_id))
    data: dict[str, Any] = {
        "adopted": {
            "card_id": source.card_id,
            "note_id": source.note_id,
            "ordinal": int(original.ord),
            "notetype": original.note().note_type()["name"],
            "sentence": str(record.get("sentence", "")),
        },
        "feedback": record.get("feedback", []),
    }
    for name in ("disambiguation", "split", "folded_at", "waiting"):
        if name in record:
            data[name] = record[name]
    return html.escape(json.dumps(data, ensure_ascii=False))


def _adoption_tags(source: Source, fixes: dict[str, Any], known: set[str]) -> list[str]:
    record = fixes[str(source.card_id)]
    return [ADOPTED_TAG, *([STORE.tag] if record.get("waiting") else [])] + [
        tag
        for entry in record.get("feedback", [])
        if isinstance(entry, dict)
        for tag in categories.feedback_tags(FEEDBACK_TAG, entry, known)
    ]


def _take_over(
    col: Collection, source: Source, cards: list[Any], fixes: dict[str, Any]
) -> None:
    """The new note's first card continues the learner's card; the fix is done."""
    first = min(cards, key=lambda card: card.ord)
    _copy_scheduling(col.get_card(CardId(source.card_id)), first)
    col.update_card(first)
    if _scheduling(col.get_card(first.id)) != _scheduling(first):
        raise ValueError("Copying the original card's schedule failed")
    del fixes[str(source.card_id)]
    _untag_pending(col, source.note_id, fixes)
    col.set_config(FIXES_KEY, fixes, undoable=True)


def _untag_pending(col: Collection, note_id: int, fixes: dict[str, Any]) -> None:
    if any(
        isinstance(r, dict) and int(r.get("note_id", 0)) == note_id
        for r in fixes.values()
    ) or not col.db.scalar("select count() from notes where id=?", note_id):
        return
    note = col.get_note(NoteId(note_id))
    if PENDING_TAG in note.tags:
        note.tags = [tag for tag in note.tags if tag != PENDING_TAG]
        col.update_note(note)


@dataclass
class FixResult:
    changes: OpChanges
    key: str


def request_fix(
    col: Collection,
    card_id: int,
    *,
    word: str,
    definition: str,
    config: dict[str, Any],
    reasons: tuple[str, ...] = (),
    note: str = "",
    avoid_words: tuple[str, ...] = (),
    answered: str = "",
    values: dict[str, str] | None = None,
) -> FixResult:
    """Suspend a learner card that tests the wrong thing and queue its replacement.

    Only the card's queue and one tag on its note change; the fields never do.
    The feedback waits in the collection config until a sentence passes."""
    target = fix_target_for_card(col, card_id, config)
    if target is None:
        raise ValueError(
            "Only your own Chinese cards in the chosen deck can be fixed here"
        )
    word = word.strip()
    definition = " ".join(definition.split())
    if not is_word(word) or (
        target.cloze and word not in "".join(target.sentence.split())
    ):
        raise ValueError("Enter a Chinese word from the sentence as the target")
    if not definition:
        raise ValueError("Enter the meaning this card tests")
    learnt = categories.structured(
        col, reasons, values or {}, lambda ws: _other_words(ws, word)
    )
    avoid_words = tuple(dict.fromkeys(w.strip() for w in avoid_words if w.strip()))
    if bad := _other_words(avoid_words, word):
        raise ValueError(
            "Words to avoid must be Chinese words other than the answer: "
            + ", ".join(bad)
        )
    answered = answered.strip()
    if answered and (not is_word(answered) or answered == word):
        raise ValueError("Enter the other Chinese word you answered")
    card = col.get_card(CardId(card_id))
    original = card.note()
    fixes = dict(col.get_config(FIXES_KEY, {}))
    record = dict(fixes.get(str(card_id), {}))
    entries = record.get("feedback")
    entries = list(entries) if isinstance(entries, list) else []
    split.asked(f"fix:{card_id}")
    entries.append(
        {
            "reasons": list(reasons),
            "note": note.strip()[:500],
            "avoid_words": list(avoid_words),
            "answered": answered,
            "sentence": target.sentence,
            "rejected": True,
            **learnt,
            **split.entry_state(reasons, note),
        }
    )
    home = card.odid or card.did
    source = Source(card_id, original.id, home, word, definition, "")
    if any(
        isinstance(other, dict) and other.get("key") == source.key
        for other_id, other in fixes.items()
        if other_id != str(card_id)
    ) or col.find_notes(f"tag:{KEY_PREFIX}{source.key} -tag:{RESTORED_TAG}"):
        raise ValueError(f"Change the Meaning: {KEY_TAKEN[0].upper() + KEY_TAKEN[1:]}")
    record.update(
        note_id=int(original.id),
        ordinal=int(card.ord),
        deck_id=int(home),
        word=word,
        definition=definition,
        key=source.key,
        sentence=target.sentence,
        # Fields only: the pending tag must not make the request stale.
        fingerprint=fingerprint(dict(original.items()), []),
        requested_at=int(record.get("requested_at", time.time())),
        feedback=entries,
    )
    if answered:
        prior = _reported_confusions(record)
        words = (*(other for other in prior if other != answered), answered)
        record["disambiguation"] = {
            "with": words[0] if len(words) == 1 else list(words),
            "latest": answered,
            "feedback": "Learner answered " + ", ".join(words) + ".",
        }
    fixes[str(card_id)] = record
    undo = col.add_custom_undo_entry("Fix Chinese sentence")
    col.sched.suspend_cards([CardId(card_id)])
    if PENDING_TAG not in original.tags:
        original.tags.append(PENDING_TAG)
        col.update_note(original)
    col.set_config(FIXES_KEY, fixes, undoable=True)
    return FixResult(col.merge_undo_entries(undo), source.key)


def cancel_fix(col: Collection, card_id: int) -> OpChanges:
    """Put a learner card waiting for a fix back into review, unchanged."""
    fixes = dict(col.get_config(FIXES_KEY, {}))
    record = fixes.pop(str(card_id), None)
    if not isinstance(record, dict):
        raise ValueError("No fix is pending for this card")
    undo = col.add_custom_undo_entry("Cancel Chinese sentence fix")
    if col.db.scalar("select count() from cards where id=?", card_id):
        col.sched.unsuspend_cards([CardId(card_id)])
    _untag_pending(col, int(record.get("note_id", 0)), fixes)
    col.set_config(FIXES_KEY, fixes, undoable=True)
    return col.merge_undo_entries(undo)


def restore_original(col: Collection, note_id: int) -> OpChanges:
    """Return to the learner's card with the adopted card's progress; the
    adopted note stays, suspended and tagged, so its feedback remains readable."""
    note = col.get_note(NoteId(note_id))
    adopted = adopted_original(note)
    if adopted is None:
        raise ValueError("This note did not replace one of your cards, or was restored")
    card_id = int(adopted.get("card_id", 0))
    if not col.db.scalar("select count() from cards where id=?", card_id):
        raise ValueError("The original card no longer exists")
    original = col.get_card(CardId(card_id))
    cards = sorted(note.cards(), key=lambda card: card.ord)
    undo = col.add_custom_undo_entry("Restore original Chinese card")
    _copy_scheduling(cards[0], original)
    col.update_card(original)
    col.sched.suspend_cards([card.id for card in cards])
    note = col.get_note(note.id)
    _drop_hold(note, HOLD_TAG)
    data = _json_field(note["Source"])
    data["adopted"] = {**adopted, "restored_at": int(time.time())}
    note["Source"] = html.escape(json.dumps(data, ensure_ascii=False))
    note.tags = [tag for tag in note.tags if tag != REPAIR_TAG] + [RESTORED_TAG]
    col.update_note(note)
    return col.merge_undo_entries(undo)


@dataclass(frozen=True)
class PendingFix:
    card_id: int
    word: str
    key: str
    requested_at: int
    problem: str
    # Another generated note already tests this word.
    collision: bool


def pending_fixes(col: Collection) -> list[PendingFix]:
    scope = _primary_scope(col)
    result = []
    for raw_id, record in col.get_config(FIXES_KEY, {}).items():
        if not isinstance(record, dict):
            continue
        word, key = str(record.get("word", "")), str(record.get("key", ""))
        collision = bool(
            col.find_notes(f"tag:{KEY_PREFIX}{key}")
            or (
                is_word(word)
                and col.find_notes(
                    f'"note:{MODEL_NAME}" tag:{GENERATED_TAG} Target:*{word}*'
                )
            )
        )
        result.append(
            PendingFix(
                int(raw_id),
                word,
                key,
                int(record.get("requested_at", 0)),
                _fix_problem(col, int(raw_id), record, scope)[1],
                collision,
            )
        )
    return sorted(result, key=lambda item: item.requested_at)
