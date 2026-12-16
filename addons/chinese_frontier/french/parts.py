# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html
"""The parts of split French cards; the French counterpart of `..parts`."""

from __future__ import annotations

import html
import json
import time
from functools import partial
from typing import Any

from anki.collection import Collection, OpChanges
from anki.notes import NoteId

from .. import split
from ..core import CLOZE, ValidationError, plain_text
from ..notes import _json_field, _learner_feedback
from ..parts import Store, add_parts, waiting_parts
from ..split import DECLINED, DONE, Part, Plan, Request, SplitResult
from .core import KEY_TAG, MODEL, Target
from .lexicon import Form, Lexicon, normalize, tokens

FIXES = "frenchFrontierFixes"
REPAIR_TAG = "french-frontier::repair"
RESTORED_TAG = "french-frontier::restored"
EXCLUDE_TAG = "french-frontier::exclude"
STORE = Store("french-frontier::split-waiting", FIXES)
# The sense of a split part is the meaning its plan gave, not a dictionary's.
SPLIT_SENSE = "split: "


def _entry(lexicon: Lexicon, lemma: str, pos: str) -> tuple[int, float]:
    for entry in lexicon.entries:
        if (entry.lemma, entry.pos) == (lemma, pos):
            return entry.level, entry.frequency
    return 0, max((f.frequency for f in lexicon.lemmas[(lemma, pos)]), default=0)


def is_split_target(target: Target) -> bool:
    return target.sense.startswith(SPLIT_SENSE)


def part_targets(col: Collection) -> dict[str, Target]:
    """Waiting parts of split cards, by key."""
    found = {}
    for key, record in waiting_parts(col, STORE).items():
        try:
            complaints, avoid, rejected = _learner_feedback(record)
            found[key] = Target(
                **record["target"],
                learner_feedback=complaints,
                avoid_words=avoid,
                rejected_sentences=rejected,
            )
        except (AttributeError, KeyError, TypeError):
            continue
    return found


def _text(request: Request) -> str:
    """Where a part's word may come from: the card's French, or the feedback."""
    return " ".join(
        [str(request.card.get(name, "")) for name in ("lemma", "tests", "sentence")]
        + [
            str(e.get(name, ""))
            for e in request.feedback
            for name in ("note", "answered")
        ]
    )


def _forms(lexicon: Lexicon, text: str) -> list[Form]:
    return [f for word in dict.fromkeys(tokens(text)) for f in lexicon.analyses(word)]


def _read(lexicon: Lexicon, item: dict[str, Any], request: Request) -> Part:
    lemma = normalize(str(item.get("lemma", "")))
    pos = str(item.get("pos", "")).strip()
    definition = " ".join(str(item.get("definition", "")).split())[:200]
    form = str(item.get("form", "")).strip()
    if (lemma, pos) not in lexicon.lemmas:
        raise ValidationError(f"{lemma} ({pos}) is not in the dictionary")
    text = _text(request)
    if lemma not in tokens(text) and (lemma, pos) not in {
        (f.lemma, f.pos) for f in _forms(lexicon, text)
    }:
        raise ValidationError(f"{lemma} is neither on the card nor in the feedback")
    if form and (
        pos != "VER" or form not in {f.key for f in lexicon.lemmas[(lemma, pos)]}
    ):
        raise ValidationError(f"{form} is not a verb form of {lemma} in the dictionary")
    if not form and not definition:
        raise ValidationError(f"{lemma} needs the meaning its card tests")
    level, frequency = _entry(lexicon, lemma, pos)
    target = (
        Target(
            lemma,
            pos,
            "established",
            "conjugation",
            "Use the already established verb sense.",
            1,
            frequency,
            form,
        )
        if form
        else Target(
            lemma,
            pos,
            SPLIT_SENSE + definition.casefold(),
            "vocabulary",
            definition,
            level,
            frequency,
        )
    )
    label = (
        f"{form.split('|')[0]} (form of {lemma})" if form else f"{lemma} ({definition})"
    )
    return Part(target.key, lemma, definition, label, target.stored())


def _requests(lexicon: Lexicon, col: Collection) -> list[Request]:
    found = []

    def add(
        place: str, data: dict[str, Any], sentence: str, card: dict[str, Any]
    ) -> None:
        target = data.get("target")
        target = target if isinstance(target, dict) else {}
        request = Request(
            place,
            str(data.get("key", "")),
            str(target.get("lemma", "")),
            data["feedback"],
            {
                "lemma": target.get("lemma", ""),
                "pos": target.get("pos", ""),
                "definition": target.get("definition", ""),
                "form": target.get("form_key", ""),
                "sentence": sentence,
                **card,
            },
        )
        readings: dict[str, list[str]] = {}
        for f in _forms(lexicon, _text(request)):
            readings.setdefault(f"{f.lemma}|{f.pos}", []).append(f.key)
        request.card["dictionary"] = readings
        found.append(request)

    if col.models.by_name(MODEL):
        for nid in col.find_notes(
            f'"note:{MODEL}" tag:{REPAIR_TAG} '
            f"-tag:leech -tag:{EXCLUDE_TAG} -tag:{RESTORED_TAG}"
        ):
            note = col.get_note(nid)
            data = _json_field(note["Source"])
            if split.undecided(data, f"note:{nid}"):
                text = CLOZE.sub(lambda m: m[2].split("::", 1)[0], note["Text"])
                add(
                    f"note:{nid}",
                    data,
                    plain_text(text.replace("<br>", " ")),
                    {
                        "tests": str(data.get("answer", "")),
                        "translation": plain_text(note["Translation"]),
                        "meaning": plain_text(note["Meaning"]),
                    },
                )
    for card_id, record in col.get_config(FIXES, {}).items():
        if isinstance(record, dict) and split.undecided(record, f"fix:{card_id}"):
            add(f"fix:{card_id}", record, str(record.get("sentence", "")), {})
    return found


def _taken(col: Collection, own: str) -> set[str]:
    """Keys other notes, fixes and waiting parts already hold."""
    keys = {
        tag[len(KEY_TAG) :]
        for tags in col.db.list(
            "select tags from notes where tags like ?", "%" + KEY_TAG + "%"
        )
        if RESTORED_TAG not in tags.split()
        for tag in tags.split()
        if tag.startswith(KEY_TAG)
    }
    keys.update(
        str(r.get("key", ""))
        for r in col.get_config(FIXES, {}).values()
        if isinstance(r, dict)
    )
    return (keys | set(waiting_parts(col, STORE))) - {own}


def _covered_answers(
    lexicon: Lexicon, parts: list[Part], request: Request
) -> list[str]:
    """Feedback now taught by a part. A conjugation covers only its own form."""
    vocabulary = {
        (part.word, part.target["pos"])
        for part in parts
        if part.target["kind"] == "vocabulary"
    }
    lemmas = {lemma for lemma, _pos in vocabulary}
    form_keys = {
        part.target["form_key"]
        for part in parts
        if part.target["kind"] == "conjugation"
    }
    return [
        word
        for word in dict.fromkeys(
            e["answered"] for e in request.feedback if e.get("answered")
        )
        if word in lemmas
        or any(
            (form.lemma, form.pos) in vocabulary or form.key in form_keys
            for form in lexicon.analyses(word)
        )
    ]


def _apply(
    lexicon: Lexicon, col: Collection, request: Request, plan: Plan
) -> SplitResult:
    fixes = dict(col.get_config(FIXES, {}))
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
    undo = split.begin(col, "Split French card", parts)
    split.settle(data, DONE if parts else DECLINED)
    old_key = str(data.get("key", ""))
    if parts:
        kept, old = parts[0], data.get("target") or {}
        if any(
            kept.target.get(name) != old.get(name, "")
            for name in ("lemma", "kind", "form_key")
        ):
            # The card's reviews so far answered something else.
            data["folded_at"] = int(time.time() * 1000)
        replaced = (data.get("split") or {}).get("replaced", [])
        data.update(
            target=kept.target,
            key=kept.key,
            split={
                **split.record(parts, request),
                "covered_answers": _covered_answers(lexicon, parts, request),
                "replaced": [*replaced, [old.get("lemma", ""), old.get("pos", "")]],
            },
        )
        add_parts(data, parts, request)
    if note:
        note["Source"] = html.escape(json.dumps(data, ensure_ascii=False))
        if parts:
            kinds = {"french-frontier::vocabulary", "french-frontier::conjugation"}
            note.tags = [
                KEY_TAG + parts[0].key if t == KEY_TAG + old_key else t
                for t in note.tags
                if t not in kinds and t != STORE.tag
            ] + ["french-frontier::" + parts[0].target["kind"], STORE.tag]
        col.update_note(note)
    else:
        fixes[str(request.id)] = data
        col.set_config(FIXES, fixes, undoable=True)
    return split.finish(col, request, undo, parts, reason)


def replaced_words(data: dict[str, Any]) -> set[tuple[str, str]]:
    """Words the learner split away from the card; not to be introduced again."""
    part = data.get("split")
    words = part.get("replaced", []) if isinstance(part, dict) else []
    return {(str(lemma), str(pos)) for lemma, pos in words}


RULES = """lemma and pos are one reading from the card's dictionary, written there as "lemma|pos".
form is empty for a card about what the word means. For a card about producing one verb
form, form is that form's exact string from the dictionary ("surface|lemma|VER|features").
definition is a short English meaning that tells this part apart from the others."""


def language(lexicon: Lexicon) -> split.Language:
    return split.Language(
        "French",
        RULES,
        ("lemma", "pos", "definition", "form"),
        partial(_requests, lexicon),
        partial(_read, lexicon),
        partial(_apply, lexicon),
    )
