# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html

"""The Chinese Frontier note type, and reading what notes and learner
cards hold: fields, Source metadata, tested words and deck trees."""

from __future__ import annotations

import html
import json
import re
from typing import Any

from anki.collection import Collection, OpChanges

from .core import (
    CLOZE,
    FEEDBACK_REASONS,
    GENERATED_TAG,
    MODEL_NAME,
    Candidate,
    Contrast,
    ValidationError,
    cloze_field,
    cloze_words,
    plain_text,
    presentation_fingerprint,
)
from .generation import GENERATION_POLICY
from .lexicon import Lexicon, is_word

SETTINGS_KEY = "chineseFrontier"
LEGACY_FRONT = '<div class="sentence">{{cloze:Text}}</div>'
TRANSLATED_FRONT = LEGACY_FRONT + '<div class="translation">{{Translation}}</div>'
KIND_LABEL = '{{#CardKind}}<div class="card-kind">{{CardKind}}</div>{{/CardKind}}'
CURRENT_FRONT = KIND_LABEL + TRANSLATED_FRONT
DEFAULT_BACK = (
    '<div class="sentence">{{cloze:Text}}</div><hr id="answer">'
    "<div>{{Target}} · {{Pinyin}}</div><div>{{Meaning}}</div>"
    '<div class="translation">{{Translation}}</div>'
)

FIELDS = (
    "Text",
    "Target",
    "Pinyin",
    "Meaning",
    "Translation",
    "Dependencies",
    "Source",
    "Disambiguation",
    "CardKind",
)
METADATA_FIELDS = ("Source", "Dependencies", "Disambiguation")
KEY_PREFIX = "chinese-frontier::key::"
REPAIR_TAG = "chinese-frontier::repair"
# The learner rejected the sentence, so its cards stay suspended until the repair lands.
HOLD_TAG = "chinese-frontier::held"
FEEDBACK_TAG = "chinese-frontier::feedback::"
MAX_REPAIRS = 3


def _ids(ids: set[int]) -> str:
    # Only internal numeric Anki IDs are interpolated into SQL.
    return (
        "(" + ",".join(str(int(value)) for value in sorted(ids)) + ")" if ids else "(0)"
    )


def _descendants(decks: dict[int, dict[str, Any]], deck_id: int) -> set[int]:
    name = decks[deck_id]["name"]
    return {
        did
        for did, deck in decks.items()
        if deck["name"] == name or deck["name"].startswith(name + "::")
    }


def _ancestors(decks: dict[int, dict[str, Any]], deck_id: int) -> list[int]:
    name = decks[deck_id]["name"]
    return [
        did
        for did, deck in decks.items()
        if not deck.get("dyn")
        and (name == deck["name"] or name.startswith(deck["name"] + "::"))
    ]


def _template_tests_field(template: dict[str, Any], field_name: str) -> bool:
    return bool(
        re.search(
            r"\{\{(?:[^{}:]+:)*" + re.escape(field_name) + r"\}\}",
            template.get("qfmt", ""),
        )
    )


def _json_field(value: str) -> dict[str, Any]:
    try:
        result = json.loads(html.unescape(value))
        return result if isinstance(result, dict) else {}
    except (ValueError, TypeError):
        return {}


def existing_candidate(fields: dict[str, str], word: str) -> Candidate:
    """Read the actual visible examples, not a stale saved generator proposal."""
    parts = re.split(r"<br\s*/?>", fields["Text"], flags=re.IGNORECASE)
    parts = [part for part in parts if plain_text(part)]
    translations = re.split(r"<br\s*/?>", fields["Translation"], flags=re.IGNORECASE)
    if len(translations) == 1:
        divs = re.findall(r"<div[^>]*>(.*?)</div>", fields["Translation"], re.DOTALL)
        if len(divs) > 1:
            translations = divs
    translations = [plain_text(part) for part in translations if plain_text(part)]
    pinyins = [plain_text(part) for part in fields["Pinyin"].split("/")]

    def unfold(text: str) -> str:
        return plain_text(CLOZE.sub(lambda m: m[2].split("::", 1)[0], text))

    if _json_field(fields.get("Source", "")).get("mode") == "initial":
        return Candidate(
            unfold(fields["Text"]),
            plain_text(fields["Translation"]),
            plain_text(fields["Pinyin"]),
            "",
            "initial",
        )
    ordinals = {int(m[1]) for m in CLOZE.finditer(fields["Text"])}
    if len(set(word)) >= 2 and (
        len(ordinals) > 1
        or _json_field(fields.get("Source", "")).get("mode") == "characters"
    ):
        return Candidate(
            unfold(fields["Text"]),
            plain_text(fields["Translation"]),
            plain_text(fields["Pinyin"]),
            "",
            "characters",
            explanation=plain_text(fields["Meaning"]),
        )
    if len(parts) == 2 and len(translations) == 2 and len(pinyins) == 2:
        answers = cloze_words(parts[1], 0)
        if len(answers) != 1:
            raise ValidationError("Could not read existing contrast answer")
        return Candidate(
            unfold(parts[0]),
            translations[0],
            pinyins[0],
            "",
            "contrast",
            Contrast(
                answers[0],
                unfold(parts[1]),
                translations[1],
                pinyins[1],
                plain_text(fields["Meaning"]),
            ),
            plain_text(fields["Meaning"]),
        )
    if len(parts) != 1 or ordinals != {1}:
        raise ValidationError("Existing generated card has an unsupported cloze layout")
    return Candidate(
        unfold(parts[0]),
        plain_text(fields["Translation"]),
        plain_text(fields["Pinyin"]),
        "",
    )


def reported_confusions(fields: dict[str, str]) -> tuple[str, ...]:
    """Words the learner answered instead, recorded in the Source metadata."""
    return _reported_confusions(_json_field(fields.get("Source", "")))


def _reported_confusions(data: dict[str, Any]) -> tuple[str, ...]:
    reported = data.get("disambiguation", {})
    if not isinstance(reported, dict):
        return ()
    words = reported.get("with", ())
    words = (words,) if isinstance(words, str) else words
    ordered = dict.fromkeys(w for w in words if isinstance(w, str) and is_word(w))
    # Old metadata kept the first occurrence of each word. Recover the most
    # recent reports from feedback without bringing back words removed by a split.
    entries = data.get("feedback")
    if "latest" not in reported and isinstance(entries, list):
        for entry in entries:
            word = entry.get("answered") if isinstance(entry, dict) else None
            if isinstance(word, str) and word in ordered:
                ordered[word] = ordered.pop(word)
    return tuple(ordered)


def learner_feedback(
    fields: dict[str, str],
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """Complaints, words to avoid and rejected sentences from the Source metadata."""
    return _learner_feedback(_json_field(fields.get("Source", "")))


def _learner_feedback(
    data: dict[str, Any],
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    entries = data.get("feedback", [])
    complaints, avoid, rejected = [], [], []
    part = data.get("split")
    if isinstance(part, dict):
        text = "Split by the learner from one card into: " + "; ".join(
            str(label) for label in part.get("parts", [])
        )
        if sentence := str(part.get("sentence", "")):
            text += "\nIts sentence was: " + sentence
        if comment := str(part.get("comment", "")):
            text += "\nLearner note on the split: " + comment
        complaints.append(
            text + "\nThis card tests ONLY its own target and definition; the "
            "other parts have their own cards"
        )
        avoid.extend(w for w in part.get("avoid_words", []) if isinstance(w, str))
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        sentence = str(entry.get("sentence", ""))
        # Older feedback kept the sentence for a contrast pair.
        kept = entry.get("rejected") is False
        words = [w for w in entry.get("avoid_words", []) if isinstance(w, str)]
        # A learnt category carries its own text, so old entries stay readable.
        learnt = entry.get("reason_text")
        learnt = learnt if isinstance(learnt, dict) else {}
        problems = [
            FEEDBACK_REASONS[r] if r in FEEDBACK_REASONS else str(learnt[r])
            for r in dict.fromkeys([*entry.get("reasons", []), *learnt])
            # A split is decided before any sentence is written; see split.py.
            if (r in FEEDBACK_REASONS or r in learnt) and r != "split"
        ]
        parts = [f"{'Sentence' if kept else 'Rejected sentence'}: {sentence}"]
        if answered := str(entry.get("answered", "")):
            parts.append("Learner answered: " + answered)
        if problems:
            parts.append("Problems: " + "; ".join(problems))
        if note := str(entry.get("note", "")).strip():
            parts.append("Learner note: " + note)
        if words:
            parts.append("Avoid: " + ", ".join(words))
        complaints.append(". ".join(parts))
        avoid.extend(words)
        if sentence and not kept:
            rejected.append(sentence)
    return (
        tuple(complaints),
        tuple(dict.fromkeys(avoid)),
        tuple(dict.fromkeys(rejected)),
    )


def needs_audit(fields: dict[str, str]) -> bool:
    audit = _json_field(fields.get("Disambiguation", ""))
    return (
        audit.get("version") != GENERATION_POLICY
        or audit.get("status") != "applied"
        or audit.get("presentation_fingerprint") != presentation_fingerprint(fields)
    )


def _cloze_card_words(
    fields: dict[str, str], model: dict[str, Any], ordinal: int
) -> tuple[str, ...]:
    return tuple(
        word
        for name, value in fields.items()
        if cloze_field(model["tmpls"][0]["qfmt"], name)
        for word in cloze_words(value, ordinal)
    )


# "精心 6": a Quizlet-style front with its explicit HSK level.
HSK_MARKER = re.compile(r"([\u3400-\u9fff]+)\s+([1-6])")


def _basic_words(
    fields: dict[str, str],
    model: dict[str, Any],
    ordinal: int,
    deck_name: str,
    front_field: str,
) -> tuple[tuple[str, ...], int]:
    template = model["tmpls"][ordinal] if ordinal < len(model["tmpls"]) else {}
    word = plain_text(fields.get(front_field, ""))
    hsk_level = 0
    # Quizlet imports annotate Front with a space and the HSK level.
    # Restrict stripping to HSK-labelled decks/models, not arbitrary text.
    hsk_context = deck_name + " " + model["name"]
    if re.search(r"HSK\s*[1-6]", hsk_context, re.IGNORECASE):
        if marker := HSK_MARKER.fullmatch(word):
            word, hsk_level = marker[1], int(marker[2])
        elif level := re.search(r"HSK\s*([1-6])", model["name"], re.IGNORECASE):
            hsk_level = int(level[1])
    words = (
        (word,)
        if is_word(word) and _template_tests_field(template, front_field)
        else ()
    )
    return words, hsk_level


def _unfold(text: str) -> str:
    return CLOZE.sub(lambda match: match[2].split("::", 1)[0], text)


def _whole_words(value: str, ordinal: int, lexicon: Lexicon) -> list[str]:
    """Dictionary words around characters this ordinal hides on their own."""
    marked = CLOZE.sub(
        lambda m: (
            "\ue000" + m[2].split("::", 1)[0] + "\ue001"
            if int(m[1]) == ordinal + 1
            else m[2].split("::", 1)[0]
        ),
        value,
    )
    chars: list[str] = []
    spans = []
    start = 0
    # Learners space out words; Chinese segmentation ignores the spaces.
    for char in "".join(plain_text(marked).split()):
        if char == "\ue000":
            start = len(chars)
        elif char == "\ue001":
            spans.append((start, len(chars)))
        else:
            chars.append(char)
    text = "".join(chars)
    tokens = []
    position = 0
    for token in lexicon.segment(text):
        position = text.find(token, position)
        tokens.append((position, position + len(token), token))
        position += len(token)
    return [
        token
        for begin, end in spans
        if end - begin == 1
        for first, last, token in tokens
        if first <= begin and end <= last and len(token) > 1 and is_word(token)
    ]


def is_generated(note: Any) -> bool:
    return GENERATED_TAG in note.tags and note.note_type()["name"] == MODEL_NAME


def _hide_metadata(model: dict[str, Any]) -> bool:
    """Collapse the add-on's JSON fields and make them read-only in the editor."""
    changed = False
    for item in model["flds"]:
        if item["name"] in METADATA_FIELDS and not (
            item["excludeFromSearch"] and item["collapsed"] and item.get("readOnly")
        ):
            item["excludeFromSearch"] = item["collapsed"] = item["readOnly"] = True
            changed = True
    return changed


def ensure_model(col: Collection) -> dict[str, Any]:
    if model := col.models.by_name(MODEL_NAME):
        names = tuple(item["name"] for item in model["flds"])
        if (
            model["type"] != 1
            or names not in (FIELDS, FIELDS[:-2])
            or len(model["tmpls"]) != 1
        ):
            raise ValueError(
                "Chinese Frontier note type was modified; restore its required fields and cloze template"
            )
        changed = False
        if names == FIELDS[:-2]:
            for name in FIELDS[-2:]:
                col.models.add_field(model, col.models.new_field(name))
            changed = True
        template = model["tmpls"][0]
        if template["qfmt"] in (LEGACY_FRONT, TRANSLATED_FRONT):
            template["qfmt"] = CURRENT_FRONT
            changed = True
        if template["afmt"] == DEFAULT_BACK:
            template["afmt"] = KIND_LABEL + DEFAULT_BACK
            changed = True
        changed |= _hide_metadata(model)
        if changed:
            col.models.update_dict(model)
        return model
    model = col.models.new(MODEL_NAME)
    model["type"] = 1
    for name in FIELDS:
        col.models.add_field(model, col.models.new_field(name))
    _hide_metadata(model)
    template = col.models.new_template("Sentence")
    template["qfmt"] = CURRENT_FRONT
    template["afmt"] = KIND_LABEL + DEFAULT_BACK
    col.models.add_template(model, template)
    model["css"] = (
        ".card {font-family: sans-serif; font-size: 23px; text-align: center;} "
        ".sentence {font-size: 30px; line-height: 1.6;} .cloze {font-weight: bold; color: #2677bb;} "
        ".translation {margin-top: 1em; font-size: 19px;} .card-kind {font-size: 15px; color: #777; margin-bottom: 1em;} .nightMode .cloze {color: #74b8ef;}"
    )
    added = col.models.add_dict(model)
    stored = col.models.get(added.id)
    assert stored is not None
    return stored


def _revert_unreported_contrast(note: Any) -> bool:
    """Contrast pairs once papered over ambiguous examples. Without a reported
    confusion, keep only the first example; the changed card is then re-audited."""
    fields = dict(note.items())
    data = _json_field(note["Source"])
    word = data.get("word")
    if not isinstance(word, str) or reported_confusions(fields):
        return False
    try:
        candidate = existing_candidate(fields, word)
    except ValidationError:
        return False
    if candidate.mode != "contrast" or candidate.sentence.count(word) != 1:
        return False
    note["Text"] = html.escape(candidate.sentence).replace(
        word, "{{c1::" + word + "}}", 1
    )
    note["Translation"] = html.escape(candidate.translation)
    note["Pinyin"] = html.escape(candidate.pinyin)
    note["Target"] = word
    note["Meaning"] = html.escape(str(data.get("definition", "")))
    note["CardKind"] = ""
    data["mode"] = "word"
    tested = data.get("tested_words")
    if isinstance(tested, dict):
        data["tested_words"] = {k: v for k, v in tested.items() if k == word}
    note["Source"] = html.escape(json.dumps(data, ensure_ascii=False))
    note.tags = [tag for tag in note.tags if tag != "disambiguation"]
    return True


def _is_character_cue(note: Any) -> bool:
    if note["CardKind"] == "Disambiguation · character recall":
        return True
    data = _json_field(note["Source"])
    if data.get("mode") == "characters":
        return True
    word = data.get("word")
    try:
        return (
            isinstance(word, str)
            and existing_candidate(dict(note.items()), word).mode == "characters"
        )
    except ValidationError:
        return False


def upgrade_presentation(col: Collection) -> OpChanges:
    if col.models.by_name(MODEL_NAME) is None:
        return OpChanges()
    undo = col.add_custom_undo_entry("Upgrade Chinese disambiguation cards")
    ensure_model(col)
    notes = []
    for nid in col.find_notes(f'"note:{MODEL_NAME}" tag:{GENERATED_TAG}'):
        note = col.get_note(nid)
        reverted = _revert_unreported_contrast(note)
        text = note["Text"]
        if _json_field(note["Source"]).get("mode") != "initial":
            text = CLOZE.sub(
                lambda m: "{{c" + m[1] + "::" + m[2].split("::", 1)[0] + "}}", text
            )
        kind = note["CardKind"]
        tags = note.tags
        if _is_character_cue(note):
            # A visible character is a cue, not a confusion; it needs no label.
            kind = ""
            tags = [tag for tag in tags if tag != "disambiguation"]
        elif kind == "Disambiguation · contrast pair" or (
            not kind and "disambiguation" in tags
        ):
            kind = "Disambiguation"
        if (
            reverted
            or text != note["Text"]
            or kind != note["CardKind"]
            or tags != note.tags
        ):
            note["Text"] = text
            note["CardKind"] = kind
            note.tags = tags
            notes.append(note)
    if notes:
        col.update_notes(notes)
    return col.merge_undo_entries(undo)
