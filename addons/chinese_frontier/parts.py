# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html
"""The parts of split Chinese cards (see `split.py`).

The kept part stays on its note, or in its pending fix, with a new target.
Every other part waits there too, under `waiting` in the note's Source or the
fix record, until its own note is admitted within the same daily limits as any
new card. Sync merges notes one by one, where it replaces the whole config."""

from __future__ import annotations

import html
import json
import time
from dataclasses import dataclass
from typing import Any

from anki.collection import Collection, OpChanges
from anki.notes import NoteId

from . import split
from .attention import SPLIT, Attention
from .core import CLOZE, EXCLUDE_TAG, MODEL_NAME, Source, ValidationError, plain_text
from .lexicon import is_word
from .notes import (
    KEY_PREFIX,
    REPAIR_TAG,
    _json_field,
    _learner_feedback,
    _reported_confusions,
)
from .split import DECLINED, DONE, Part, Plan, Request, SplitResult

FIXES_KEY = "chineseFrontierFixes"
RESTORED_TAG = "chinese-frontier::restored"


@dataclass(frozen=True)
class Store:
    """Where a language's waiting parts are: notes with `tag`, and its fixes."""

    tag: str
    fixes_key: str


STORE = Store("chinese-frontier::split-waiting", FIXES_KEY)


def _waiting(data: Any) -> dict[str, dict[str, Any]]:
    parts = data.get("waiting") if isinstance(data, dict) else None
    parts = parts if isinstance(parts, dict) else {}
    return {key: part for key, part in parts.items() if isinstance(part, dict)}


def _origins(col: Collection, store: Store) -> list[tuple[str, dict[str, Any]]]:
    """Each place with waiting parts, and its metadata. A restored note's parts
    are dropped: the learner has the whole card back."""
    notes = [
        (f"note:{nid}", _json_field(col.get_note(nid)["Source"]))
        for nid in col.find_notes(f"tag:{store.tag} -tag:*::restored")
    ]
    fixes = col.get_config(store.fixes_key, {}) or {}
    return notes + [(f"fix:{card_id}", record) for card_id, record in fixes.items()]


def waiting_parts(col: Collection, store: Store) -> dict[str, dict[str, Any]]:
    """Waiting parts by key, each with its `origin`."""
    return {
        key: {**part, "origin": place}
        for place, data in reversed(_origins(col, store))
        for key, part in _waiting(data).items()
    }


def remove_part(col: Collection, store: Store, key: str) -> None:
    """The part has its own note now, or the learner dropped it."""
    for place, data in _origins(col, store):
        if key not in _waiting(data):
            continue
        waiting = {k: part for k, part in data["waiting"].items() if k != key}
        kind, _, raw_id = place.partition(":")
        if kind == "fix":
            fixes = col.get_config(store.fixes_key, {})
            fixes[raw_id] = {**data, "waiting": waiting}
            col.set_config(store.fixes_key, fixes, undoable=True)
            continue
        note = col.get_note(NoteId(int(raw_id)))
        data["waiting"] = waiting
        note["Source"] = html.escape(json.dumps(data, ensure_ascii=False))
        if not waiting:
            note.tags = [t for t in note.tags if t != store.tag]
        col.update_note(note)


def add_parts(data: dict[str, Any], parts: list[Part], asked: Request) -> None:
    """Let every part but the kept first one wait with the card."""
    data["waiting"] = {
        **_waiting(data),
        **{
            part.key: {
                "word": part.word,
                "definition": part.definition,
                "label": part.label,
                "target": part.target,
                "split": split.record(parts, asked),
            }
            for part in parts[1:]
        },
    }


def part_source(key: str, record: dict[str, Any], deck_id: int) -> Source:
    """A waiting part as a target. No card backs it, so its id comes from its
    key; 40 bits stay below every real card id, which is a time in ms."""
    complaints, avoid, rejected = _learner_feedback(record)
    return Source(
        int(key[:10], 16),
        0,
        deck_id,
        str(record.get("word", "")),
        str(record.get("definition", "")),
        "split",
        learner_feedback=complaints,
        avoid_words=avoid,
        rejected_sentences=rejected,
    )


def note_metadata(record: dict[str, Any]) -> str:
    """The Source a part's new note starts from."""
    return html.escape(json.dumps({"split": record["split"]}, ensure_ascii=False))


def _read(item: dict[str, Any], request: Request) -> Part:
    word = str(item.get("word", "")).strip()
    definition = " ".join(str(item.get("definition", "")).split())[:200]
    if not is_word(word):
        raise ValidationError(f"{word or 'A part'} is not a whole Chinese word")
    if not definition:
        raise ValidationError(f"{word} needs the meaning its card tests")
    seen = json.dumps(request.card, ensure_ascii=False) + " ".join(
        str(e.get(name, "")) for e in request.feedback for name in ("note", "answered")
    )
    if word not in seen:
        raise ValidationError(f"{word} is neither on the card nor in the feedback")
    key = Source(0, 0, 0, word, definition, "").key
    return Part(key, word, definition, f"{word} ({definition})")


def _requests(col: Collection) -> list[Request]:
    found = []
    if col.models.by_name(MODEL_NAME):
        for nid in col.find_notes(
            f'"note:{MODEL_NAME}" tag:{REPAIR_TAG} '
            f"-tag:leech -tag:{EXCLUDE_TAG} -tag:{RESTORED_TAG}"
        ):
            note = col.get_note(nid)
            data = _json_field(note["Source"])
            if not split.undecided(data, f"note:{nid}"):
                continue
            text = CLOZE.sub(lambda m: m[2].split("::", 1)[0], note["Text"])
            found.append(
                Request(
                    f"note:{nid}",
                    str(data.get("key", "")),
                    str(data.get("word", "")),
                    data["feedback"],
                    {
                        "word": data.get("word", ""),
                        "definition": data.get("definition", ""),
                        "sentence": plain_text(text.replace("<br>", " ")),
                        "translation": plain_text(note["Translation"]),
                        "meaning": plain_text(note["Meaning"]),
                        "tests": plain_text(note["Target"]),
                    },
                )
            )
    for card_id, record in col.get_config(FIXES_KEY, {}).items():
        if isinstance(record, dict) and split.undecided(record, f"fix:{card_id}"):
            found.append(
                Request(
                    f"fix:{card_id}",
                    str(record.get("key", "")),
                    str(record.get("word", "")),
                    record["feedback"],
                    {
                        name: record.get(name, "")
                        for name in ("word", "definition", "sentence")
                    },
                )
            )
    return found


def _taken(col: Collection, own: str) -> set[str]:
    """Keys other notes, fixes and waiting parts already hold."""
    keys = {
        tag[len(KEY_PREFIX) :]
        for tags in col.db.list(
            "select tags from notes where tags like ?", "%" + KEY_PREFIX + "%"
        )
        if RESTORED_TAG not in tags.split()
        for tag in tags.split()
        if tag.startswith(KEY_PREFIX)
    }
    keys.update(
        str(r.get("key", ""))
        for r in col.get_config(FIXES_KEY, {}).values()
        if isinstance(r, dict)
    )
    return (keys | set(waiting_parts(col, STORE))) - {own}


def _retarget(
    data: dict[str, Any], part: Part, parts: list[Part], asked: Request
) -> None:
    """Give the note or fix `data` describes its part as its target."""
    changed = data.get("word") != part.word
    replaced = [*(data.get("split") or {}).get("replaced_keys", []), data.get("key")]
    data.update(
        word=part.word,
        definition=part.definition,
        key=part.key,
        split={**split.record(parts, asked), "replaced_keys": replaced},
    )
    if changed:
        # The card's reviews so far answered another word.
        data["folded_at"] = int(time.time() * 1000)
    # A sibling has its own card now; a contrast pair would join them again.
    siblings = {p.word for p in parts}
    confused = data.get("disambiguation")
    if isinstance(confused, dict):
        words = [w for w in _reported_confusions(data) if w not in siblings]
        data["disambiguation"] = {**confused, "with": words}


def _apply(col: Collection, request: Request, plan: Plan) -> SplitResult:
    fixes = dict(col.get_config(FIXES_KEY, {}))
    note = None
    if request.of_fix:
        data = dict(fixes.get(str(request.id)) or {})
    elif col.db.scalar("select 1 from notes where id=?", request.id):
        note = col.get_note(NoteId(request.id))
        data = _json_field(note["Source"])
    else:
        data = {}
    if not split.unchanged(data, request):
        # The learner said more, or dealt with the card, while it was planned.
        return SplitResult(OpChanges(), [])
    taken = _taken(col, request.key)
    parts = split.keep_first(plan.parts, request.word)
    reason = plan.reason
    if parts and any(p.key in taken for p in parts):
        parts = [p for p in parts if p.key not in taken]
        if len(parts) < split.MIN_PARTS:
            parts, reason = [], "other cards already test its parts"
    if parts and note and len(note.cards()) > len(set(parts[0].word)) > 0:
        if parts[0].word != request.word:
            parts, reason = [], "its character cards fit only its own word"
    undo = split.begin(col, "Split Chinese card", parts)
    split.settle(data, DONE if parts else DECLINED)
    old_key = str(data.get("key", ""))
    if parts:
        _retarget(data, parts[0], parts, request)
        add_parts(data, parts, request)
    if note:
        note["Source"] = html.escape(json.dumps(data, ensure_ascii=False))
        if parts:
            note.tags = [
                KEY_PREFIX + parts[0].key if t == KEY_PREFIX + old_key else t
                for t in note.tags
                if t != STORE.tag
            ] + [STORE.tag]
        col.update_note(note)
    else:
        fixes[str(request.id)] = data
        col.set_config(FIXES_KEY, fixes, undoable=True)
    return split.finish(col, request, undo, parts, reason)


def drop_part(col: Collection, store: Store, key: str) -> OpChanges:
    """Give up on a waiting part; the rest of its split stays."""
    undo = col.add_custom_undo_entry("Drop part of a split card")
    remove_part(col, store, key)
    return col.merge_undo_entries(undo)


def rejected_parts(
    col: Collection,
    store: Store,
    rejections: dict[str, tuple[int, str]],
    least: int,
) -> list[Attention]:
    """Waiting parts whose sentences keep failing review."""
    found = []
    for key, part in waiting_parts(col, store).items():
        attempts, last = rejections.get(key, (0, ""))
        if attempts < least:
            continue
        kind, _, raw_id = part["origin"].partition(":")
        column = "nid" if kind == "note" else "id"
        card_id, note_id = col.db.first(
            f"select min(id), nid from cards where {column}=?", int(raw_id)
        )
        reason = (
            f"This part of a split card was rejected {attempts} times in a row: {last}"
        )
        found.append(
            Attention(
                SPLIT, card_id or 0, note_id or 0, str(part.get("label")), reason, key
            )
        )
    return found


CHINESE = split.Language(
    "Chinese",
    "word is one whole Chinese word copied exactly from the card or the feedback, in the\n"
    "same script. definition is a short English meaning that tells this part apart from the\n"
    "others; add pinyin only where the parts' readings differ.",
    ("word", "definition"),
    _requests,
    _read,
    _apply,
)
