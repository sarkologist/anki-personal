# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html

from __future__ import annotations

import html
import json
import time
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Callable

from anki.collection import Collection, OpChanges
from anki.decks import DeckId
from anki.notes import NoteId

from . import categories, split
from .charts import level_rows
from .attention import EDIT, REJECTED, REJECTIONS, STALLED, STUCK, Attention
from .core import (
    CLOZE,
    EXCLUDE_TAG,
    GENERATED_TAG,
    MANUAL_TAG,
    MODEL_NAME,
    DeckBudget,
    Source,
    Validated,
    ValidationError,
    admission_slots,
    cloze_field,
    cloze_words,
    effective_limit,
    fingerprint,
    lookahead_days,
    plain_text,
    presentation_fingerprint,
    regular_limit,
    successful_days,
    validate_candidate,
)
from .feedback import (  # noqa: F401
    FeedbackResult,
    _drop_hold,
    _other_words,
    _record_confusion,
    _release,
    _save_feedback,
    dismiss_handover,
    hands_over,
    record_feedback,
    release_hold,
    repair_count,
    report_confusion,
    request_repair,
)
from .fixes import (  # noqa: F401
    ADOPTED_TAG,
    FIXES_KEY,
    KEY_TAKEN,
    PENDING_TAG,
    RESTORED_TAG,
    SCHEDULING,
    SEGMENT_BREAK,
    FixResult,
    FixTarget,
    PendingFix,
    _adopted,
    _adoption_metadata,
    _adoption_tags,
    _copy_scheduling,
    _fix_problem,
    _fix_source,
    _fix_sources,
    _primary_scope,
    _scheduling,
    _take_over,
    _unique_fixes,
    _untag_pending,
    adopted_original,
    cancel_fix,
    fix_target,
    fix_target_for_card,
    pending_fixes,
    request_fix,
    restore_original,
    splitting_fixes,
)
from .generation import Draft, validate_audit
from .illustrations import answer_image
from .lexicon import Lexicon, is_word
from .parts import (
    STORE,
    note_metadata,
    part_source,
    rejected_parts,
    remove_part,
    waiting_parts,
)

# The runtime, the French collection and the tests import from here, so
# what moved out to notes, feedback and fixes is still importable here.
from .notes import (  # noqa: F401
    CURRENT_FRONT,
    DEFAULT_BACK,
    FEEDBACK_TAG,
    FIELDS,
    HOLD_TAG,
    KEY_PREFIX,
    KIND_LABEL,
    LEGACY_FRONT,
    MAX_REPAIRS,
    METADATA_FIELDS,
    REPAIR_TAG,
    SETTINGS_KEY,
    TRANSLATED_FRONT,
    _ancestors,
    HSK_MARKER,
    _basic_words,
    _cloze_card_words,
    _descendants,
    _hide_metadata,
    _ids,
    _is_character_cue,
    _json_field,
    _learner_feedback,
    _reported_confusions,
    _revert_unreported_contrast,
    _template_tests_field,
    _unfold,
    _whole_words,
    ensure_model,
    existing_candidate,
    is_generated,
    learner_feedback,
    needs_audit,
    reported_confusions,
    upgrade_presentation,
)

STALE_SOURCE = "Source changed, was unsuspended, or is already represented"


@dataclass
class Snapshot:
    day: int
    known: dict[str, str]
    evidence: dict[str, list[int]]
    sources: list[Source]
    budgets: dict[int, list[DeckBudget]]
    ignore_review_limit: bool
    existing_keys: set[str]
    covered_words: set[str]
    skipped: dict[str, int] = field(default_factory=dict)
    repairs: dict[str, int] = field(default_factory=dict)
    contexts: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    lookahead_days: int = 0
    # Keys of fixes the learner requested on their own cards.
    fixes: set[str] = field(default_factory=set)
    # When the scan began; holds placed later are not yet known to it.
    taken_at: float = 0.0
    # Words with a reviewed card, established or not: the learner could answer them.
    familiar: set[str] = field(default_factory=set)
    # HSK level of each labelled word in scope, whatever its card state.
    hsk_levels: dict[str, int] = field(default_factory=dict)
    # Keys of waiting parts of split cards.
    splits: set[str] = field(default_factory=set)
    # Keys whose feedback may still split them: nothing is written for these.
    splitting: set[str] = field(default_factory=set)

    def slots(self, deck_id: int) -> int:
        return self.budget_slots(self.budgets.get(deck_id, []))

    def budget_slots(self, budgets: list[DeckBudget]) -> int:
        return admission_slots(
            budgets,
            ignore_review_limit=self.ignore_review_limit,
            lookahead_days=self.lookahead_days,
        )


def initial_scope_settings(
    col: Collection, config: dict[str, Any]
) -> dict[str, Any] | None:
    """Apply installer scope once, to its exact profile, preserving saved choices."""
    if config.get("initial_collection_path") != col.path:
        return None
    current = col.get_config(SETTINGS_KEY, {})
    updated = dict(current)
    if not updated:
        deck = col.decks.by_name(str(config.get("initial_deck_name", "")))
        if not deck or deck.get("dyn"):
            raise ValueError("Configured Chinese source deck no longer exists")
        updated = {"deck_id": int(deck["id"]), "enabled": True}
    for field, option in (
        ("source_deck_ids", "initial_source_deck_names"),
        ("vocabulary_deck_ids", "initial_vocabulary_deck_names"),
    ):
        names = config.get(option, [])
        if field not in updated and names:
            ids = []
            for name in names:
                deck = col.decks.by_name(str(name))
                if not deck or deck.get("dyn"):
                    raise ValueError(f"Configured extra deck no longer exists: {name}")
                ids.append(int(deck["id"]))
            updated[field] = ids
    return updated if updated != current else None


def _repair_source(col: Collection, source: Source, note_id: int) -> Source:
    old_note = col.get_note(NoteId(note_id))
    previous = CLOZE.sub(lambda match: match[2].split("::", 1)[0], old_note["Text"])
    fields = dict(old_note.items())
    complaints, avoid, rejected = learner_feedback(fields)
    try:
        previous_candidate = asdict(existing_candidate(fields, source.word))
    except ValidationError:
        previous_candidate = None
    return replace(
        source,
        avoid_sentence=plain_text(previous),
        existing_candidate=previous_candidate,
        existing_fingerprint=presentation_fingerprint(fields),
        existing_cards=len(old_note.cards()),
        reported_confusions=tuple(
            w for w in reported_confusions(fields) if w != source.word
        ),
        force_repair=REPAIR_TAG in old_note.tags,
        learner_feedback=complaints,
        avoid_words=avoid,
        rejected_sentences=rejected,
    )


def _establish_character_words(
    known: dict[str, str],
    evidence: dict[str, list[int]],
    character_words: dict[int, tuple[str, str]],
    character_evidence: dict[int, list[tuple[int, bool]]],
) -> None:
    for nid, items in character_evidence.items():
        word, definition = character_words[nid]
        if len(items) == len(set(word)) and all(learned for _cid, learned in items):
            known[word] = definition
            evidence.setdefault(word, []).extend(cid for cid, _learned in items)


def snapshot(
    col: Collection, settings: dict[str, Any], config: dict[str, Any]
) -> Snapshot:
    """Read only, on Anki's serialized collection executor."""
    started = time.time()
    return replace(_scan(col, settings, config), taken_at=started)


def _scan(
    col: Collection, settings: dict[str, Any], config: dict[str, Any]
) -> Snapshot:
    deck_id = int(settings.get("deck_id", 0))
    decks = {int(deck["id"]): deck for deck in col.decks.all()}
    if deck_id not in decks or decks[deck_id].get("dyn"):
        raise ValueError(
            "Select an existing normal Chinese deck in Chinese Frontier settings"
        )
    scope = _descendants(decks, deck_id)
    primary_scope = set(scope)
    for source_deck in settings.get("source_deck_ids", []):
        extra_id = int(source_deck)
        if extra_id not in decks or decks[extra_id].get("dyn"):
            raise ValueError(
                "An additional source deck no longer exists or is filtered"
            )
        scope.update(_descendants(decks, extra_id))
    vocabulary_scope = set(primary_scope)
    for vocabulary_deck in settings.get("vocabulary_deck_ids", []):
        if int(vocabulary_deck) in decks:
            vocabulary_scope.update(_descendants(decks, int(vocabulary_deck)))
    timing = col.sched._timing_today()
    day = timing.days_elapsed
    known: dict[str, str] = {}
    contexts: dict[str, list[dict[str, Any]]] = {}
    evidence: dict[str, list[int]] = {}
    for word in config.get("known_words", []):
        if not isinstance(word, str) or not is_word(word):
            raise ValueError("known_words must contain whole Chinese words")
        known[word] = "Explicitly marked familiar by the user"
        evidence[word] = []
    skipped: dict[str, int] = {}

    def skip(reason: str) -> None:
        skipped[reason] = skipped.get(reason, 0) + 1

    # A card waiting for its fix, even a stalled one, still demonstrates what
    # the learner knows, and is never converted as an ordinary target.
    fix_sources, fix_cards = _fix_sources(col, primary_scope, skip)
    replaced = set(fix_cards)
    own_sources: list[Source] = []
    splitting = splitting_fixes(col)
    # Keys split cards held before; their original cards are not used again.
    retired_keys: set[str] = set()

    scope_sql = _ids(scope | vocabulary_scope)
    vocabulary_sql = _ids(vocabulary_scope)
    rows = col.db.all(
        f"select c.id,c.nid,c.did,c.odid,c.ord,c.queue,c.type,c.reps,n.mid,n.flds,n.tags "
        f"from cards c join notes n on n.id=c.nid where c.did in {scope_sql} or c.odid in {scope_sql} "
        "order by c.due,c.id"
    )
    review_logs: dict[int, list[tuple[int, int]]] = {}
    # Imported/rescheduled/manual log entries do not demonstrate recall.
    for cid, timestamp, ease in col.db.all(
        "select r.cid,r.id,r.ease from revlog r join cards c on c.id=r.cid "
        f"where (c.did in {vocabulary_sql} or c.odid in {vocabulary_sql}) and r.type in (0,1,2,3) and r.ease between 1 and 4 order by r.id"
    ):
        review_logs.setdefault(cid, []).append((timestamp, ease))
    models = {}
    active_notes = set(
        col.db.list(
            "select distinct nid from cards where queue!=-1 "
            f"and nid in (select nid from cards where did in {scope_sql} or odid in {scope_sql})"
        )
    )
    covered_words: set[str] = set()
    familiar: set[str] = set()
    hsk_levels: dict[str, int] = {}
    audit_notes: dict[str, tuple[int, dict[str, str], list[str]]] = {}
    character_evidence: dict[int, list[tuple[int, bool]]] = {}
    character_words: dict[int, tuple[str, str]] = {}
    potential: list[Source] = []
    seen_notes: set[int] = set()
    front_field = str(config.get("front_field", "Front"))
    back_field = str(config.get("back_field", "Back"))
    minimum_success_days = max(1, int(config.get("minimum_success_days", 2)))
    for (
        cid,
        nid,
        did,
        odid,
        ordinal,
        queue,
        card_type,
        reps,
        mid,
        joined,
        tag_string,
    ) in rows:
        home = odid or did
        if mid not in models:
            models[mid] = col.models.get(mid)
        model = models[mid]
        if not model:
            continue
        fields = {
            item["name"]: value
            for item, value in zip(model["flds"], joined.split("\x1f"), strict=True)
        }
        tags = tag_string.split()
        generated = GENERATED_TAG in tags and model["name"] == MODEL_NAME
        source_data = _json_field(fields.get("Source", "")) if generated else {}
        key = source_data.get("key")
        adopted = _adopted(source_data)
        logs = _card_logs(review_logs, cid, adopted)
        if folded_at := source_data.get("folded_at"):
            logs = [log for log in logs if log[0] >= folded_at]
        contrast_at = source_data.get("contrast_at", 0)
        contrast_logs = (
            [log for log in logs if log[0] >= contrast_at] if contrast_at else logs
        )
        unreviewed_contrast = ""
        if contrast_at and not contrast_logs:
            unreviewed_contrast = next(
                (
                    word
                    for word in source_data.get("tested_words", ())
                    if word != source_data.get("word")
                ),
                "",
            )
        live = queue != -1 or cid in fix_cards
        if adopted:
            replaced.add(int(adopted.get("card_id", 0)))
        part = source_data.get("split")
        if isinstance(part, dict) and RESTORED_TAG not in tags:
            replaced.add(int(source_data.get("card_id", 0)))
            retired_keys.update(str(k) for k in part.get("replaced_keys", []))
        if REPAIR_TAG in tags and split.undecided(source_data, f"note:{nid}"):
            splitting.add(str(key))
        in_audit_scope = (
            generated
            and home in primary_scope
            and (nid in active_notes or HOLD_TAG in tags)
            and not odid
        )
        repairing = generated and (
            REPAIR_TAG in tags or (in_audit_scope and needs_audit(fields))
        )
        if (
            in_audit_scope
            and repairing
            and isinstance(key, str)
            and not any(
                tag.casefold() in ("leech", EXCLUDE_TAG, MANUAL_TAG, RESTORED_TAG)
                for tag in tags
            )
        ):
            audit_notes[key] = (nid, fields, tags)
        characters = generated and source_data.get("mode") == "characters"
        excluded = any(
            tag.casefold() in ("leech", EXCLUDE_TAG, RESTORED_TAG) for tag in tags
        )
        if excluded:
            # Leeches are the words the learner confuses most.
            if reps > 0:
                words = (
                    _cloze_card_words(fields, model, ordinal)
                    if model["type"] == 1
                    else _basic_words(
                        fields, model, ordinal, decks[home]["name"], front_field
                    )[0]
                )
                familiar.update(word for word in words if word != unreviewed_contrast)
            if queue == -1 and nid not in seen_notes and home in scope:
                skip("excluded or leech")
                seen_notes.add(nid)
            continue
        if (
            (adopted or isinstance(part, dict))
            and home in scope
            and nid not in seen_notes
        ):
            # No suspended Basic note backs an adopted or split one; its
            # metadata does.
            seen_notes.add(nid)
            original = adopted or source_data
            own_sources.append(
                Source(
                    int(original.get("card_id", 0)),
                    int(original.get("note_id", 0)),
                    home if home in primary_scope else deck_id,
                    str(source_data.get("word", "")),
                    str(source_data.get("definition", "")),
                    str(source_data.get("fingerprint", "")),
                )
            )
        if model["type"] == 1:
            template = model["tmpls"][0]
            words = _cloze_card_words(fields, model, ordinal)
            if characters:
                words = ()
                word = str(source_data.get("word", ""))
                if is_word(word) and reps > 0:
                    familiar.add(word)
                if is_word(word) and home in vocabulary_scope:
                    character_words[nid] = (
                        word,
                        str(source_data.get("definition", "")),
                    )
                    character_evidence.setdefault(nid, []).append(
                        (
                            cid,
                            queue != -1
                            and not repairing
                            and reps > 0
                            and successful_days(logs, timing.next_day_at)
                            >= minimum_success_days,
                        )
                    )
                    if queue != -1 and not repairing:
                        covered_words.add(word)
            if (
                home in vocabulary_scope
                and queue != -1
                and not repairing
                and not characters
            ):
                # A clozed dictionary entry is not already a sentence card.
                for name, value in fields.items():
                    if not cloze_field(template["qfmt"], name):
                        continue
                    context = CLOZE.sub("", plain_text(value))
                    if sum(is_word(char) for char in context) >= 3:
                        covered_words.update(cloze_words(value, ordinal))
        else:
            words, hsk_level = _basic_words(
                fields, model, ordinal, decks[home]["name"], front_field
            )
            # Only explicit labels: a level from the note type's name also
            # covers the lower-level words such imports include.
            if hsk_level and HSK_MARKER.fullmatch(
                plain_text(fields.get(front_field, ""))
            ):
                for word in words:
                    hsk_levels[word] = min(hsk_levels.get(word, hsk_level), hsk_level)
        if reps > 0:
            familiar.update(word for word in words if word != unreviewed_contrast)
        meaning = plain_text(fields.get("Meaning", fields.get(back_field, "")))
        if not meaning and model["type"] == 1:
            meaning = plain_text(
                " ".join(
                    CLOZE.sub(lambda match: match[2].split("::", 1)[0], value)
                    for name, value in fields.items()
                    if name in ("Text", "Text2", "Text3", "Text4", "Extra")
                )
            )
        if (
            home in vocabulary_scope
            and live
            and not repairing
            and reps > 0
            and successful_days(logs, timing.next_day_at) >= minimum_success_days
        ):
            contrast_established = (
                not contrast_at
                or successful_days(contrast_logs, timing.next_day_at)
                >= minimum_success_days
            )
            for word in words:
                if not contrast_established and word != source_data.get("word"):
                    continue
                if word not in known:
                    known[word] = (
                        source_data.get("tested_words", {}).get(word, meaning)
                        if generated
                        else meaning
                    )
                elif meaning and meaning not in known[word]:
                    known[word] += "; " + meaning
                evidence.setdefault(word, []).append(cid)
                text = plain_text(
                    " ".join(
                        fields.get(name, "")
                        for name in ("Text", "Front", "Translation", "Extra")
                    )
                )
                text = CLOZE.sub(lambda m: m[2].split("::", 1)[0], text)
                record = {"card": cid, "context": text[:800]}
                if text and record not in contexts.setdefault(word, []):
                    contexts[word].append(record)
        if home not in scope or queue != -1 or nid in seen_notes or HOLD_TAG in tags:
            continue
        if model["type"] != 0 or not words or not meaning:
            skip("not a supported single-word note")
            seen_notes.add(nid)
            continue
        if nid in active_notes or odid:
            skip("active sibling or filtered deck")
            seen_notes.add(nid)
            continue
        seen_notes.add(nid)
        potential.append(
            Source(
                cid,
                nid,
                home if home in primary_scope else deck_id,
                words[0],
                meaning,
                fingerprint(fields, tags),
                hsk_level=hsk_level,
            )
        )
    _establish_character_words(known, evidence, character_words, character_evidence)
    repairs, existing_keys = _linked_keys(col, audit_notes)
    potential = [source for source in potential if source.key not in retired_keys]
    split_sources = [
        part_source(key, record, deck_id)
        for key, record in waiting_parts(col, STORE).items()
        if key not in existing_keys
    ]
    sources = _select_sources(
        col,
        potential,
        fix_sources,
        split_sources,
        own_sources,
        replaced,
        repairs,
        existing_keys,
        covered_words | set(known),
        skip,
    )
    fixes = {source.key for source in sources if source.card_id in fix_cards}
    # Reserve capacity through *all* normal ancestors. This intentionally stays
    # within the Chinese parent's budget even when studying a child directly.
    budgets = _read_budgets(col, decks, deck_id, sources, day)
    return Snapshot(
        day,
        known,
        evidence,
        sources,
        budgets,
        bool(col.get_config("newCardsIgnoreReviewLimit", False)),
        existing_keys,
        covered_words,
        skipped,
        repairs,
        contexts,
        lookahead_days(config),
        fixes,
        familiar=familiar,
        hsk_levels=hsk_levels,
        splits={source.key for source in split_sources},
        splitting=splitting,
    )


def hsk_coverage(current: Snapshot) -> dict[str, Any]:
    """Established share of each HSK level, for the Charts tab."""
    return {
        "scale": "HSK level",
        "levels": level_rows(
            current.hsk_levels.items(), current.known, lambda n: f"HSK {n}"
        ),
    }


def _card_logs(
    review_logs: dict[int, list[tuple[int, int]]],
    card_id: int,
    adopted: dict[str, Any] | None,
) -> list[tuple[int, int]]:
    logs = review_logs.get(card_id, [])
    if adopted:
        # The replaced learner card's history is this card's history too.
        logs = sorted(logs + review_logs.get(int(adopted.get("card_id", 0)), []))
    return logs


def _linked_keys(
    col: Collection, audit_notes: dict[str, tuple[int, dict[str, str], list[str]]]
) -> tuple[dict[str, int], set[str]]:
    """Generated notes waiting for repair, and every key a generated note holds."""
    tagged_notes = [
        (nid, tag_string)
        for nid, tag_string in col.db.all(
            "select id,tags from notes where tags like ?", "%" + KEY_PREFIX + "%"
        )
        # A restored note neither represents its word nor waits for repair.
        if RESTORED_TAG not in tag_string.split()
    ]
    repairs = {
        tag[len(KEY_PREFIX) :]: nid
        for nid, tag_string in tagged_notes
        if REPAIR_TAG in tag_string.split()
        for tag in tag_string.split()
        if tag.startswith(KEY_PREFIX)
    }
    repairs.update({key: item[0] for key, item in audit_notes.items()})
    existing_keys = {
        tag[len(KEY_PREFIX) :]
        for _nid, tag_string in tagged_notes
        for tag in tag_string.split()
        if tag.startswith(KEY_PREFIX)
    }
    return repairs, existing_keys


def _select_sources(
    col: Collection,
    potential: list[Source],
    fix_sources: list[Source],
    split_sources: list[Source],
    own_sources: list[Source],
    replaced: set[int],
    repairs: dict[str, int],
    existing_keys: set[str],
    represented_words: set[str],
    skip: Callable[[str], None],
) -> list[Source]:
    # Requested fixes come first and are never deduplicated against coverage.
    fix_sources = _unique_fixes(fix_sources, existing_keys, skip)
    # A split part tests a word its sibling covers, so coverage cannot skip it.
    sources = fix_sources + split_sources
    fixes = {source.key for source in sources}
    keys = existing_keys | fixes
    potential = [
        source for source in potential if source.card_id not in replaced
    ] + own_sources
    # Stable ties retain the old due/card ordering. Explicit HSK metadata is a
    # coarse curriculum proxy; it does not claim to measure individual difficulty.
    potential.sort(
        key=lambda source: (source.key not in repairs, source.hsk_level or 7)
    )
    for source in potential:
        if source.key in fixes or (
            source.key not in repairs
            and (source.key in keys or source.word in represented_words)
        ):
            skip("already represented or duplicate")
            continue
        keys.add(source.key)
        if source.key in repairs:
            source = _repair_source(col, source, repairs[source.key])
        sources.append(source)
    return sources


def _read_budgets(
    col: Collection,
    decks: dict[int, dict[str, Any]],
    deck_id: int,
    sources: list[Source],
    day: int,
) -> dict[int, list[DeckBudget]]:
    budget_ids = {
        ancestor for source in sources for ancestor in _ancestors(decks, source.deck_id)
    }
    budget_ids.update(_ancestors(decks, deck_id))
    budgets_by_id: dict[int, DeckBudget] = {}
    for budget_id in budget_ids:
        deck = decks[budget_id]
        descendants = _ids(_descendants(decks, budget_id))
        pending = col.db.scalar(
            f"select count(*) from cards where (did in {descendants} or odid in {descendants}) "
            "and type=0 and (queue in (0,-2,-3) or (queue=-1 and nid in "
            # A held card comes back new when its repair lands.
            "(select id from notes where tags like '%-frontier::held %')))"
        )
        due_reviews = col.db.scalar(
            f"select count(*) from cards where (did in {descendants} or odid in {descendants}) "
            "and queue in (2,3) and due<=?",
            day,
        )
        conf = col.decks.config_dict_for_deck_id(DeckId(budget_id))
        new_today = deck.get("newToday", [day, 0])
        rev_today = deck.get("revToday", [day, 0])
        budgets_by_id[budget_id] = DeckBudget(
            budget_id,
            effective_limit(deck, conf, "new", day),
            int(new_today[1]) if new_today[0] == day else 0,
            int(pending),
            effective_limit(deck, conf, "review", day),
            int(rev_today[1]) if rev_today[0] == day else 0,
            int(due_reviews),
            regular_limit(deck, conf, "new"),
        )
    budgets = {
        did: [budgets_by_id[ancestor] for ancestor in _ancestors(decks, did)]
        for did in {source.deck_id for source in sources} | {deck_id}
    }
    return budgets


@dataclass
class AdmissionResult:
    changes: OpChanges
    admitted: list[int]
    remaining: list[Draft]
    rejected: dict[str, str]
    updated: list[int] = field(default_factory=list)
    added_cards: int = 0


def needs_attention(
    col: Collection,
    current: Snapshot | None,
    rejections: dict[str, tuple[int, str]],
    paused: bool,
) -> list[Attention]:
    """Notes and cards automation cannot finish; `rejections` maps a key to its
    consecutive rejections and the last reason. Without a snapshot, stuck holds
    are unknown and not reported."""
    repairable = None if current is None else {s.key for s in current.sources}
    items = []
    for nid in col.find_notes(f"tag:{HOLD_TAG} OR tag:{MANUAL_TAG}"):
        note = col.get_note(nid)
        data = _json_field(note["Source"])
        key, word = str(data.get("key", "")), str(data.get("word", ""))
        card_id = min(note.card_ids())
        if MANUAL_TAG in note.tags:
            if data.get("handed_over") == presentation_fingerprint(dict(note.items())):
                reason = f"Replaced {MAX_REPAIRS} times; edit the sentence yourself"
                items.append(Attention(EDIT, card_id, nid, word, reason))
            continue
        attempts, last = rejections.get(key, (0, ""))
        known = current is not None and data.get("held_at", 0) < current.taken_at
        if paused:
            reason = "Chinese Frontier is paused, so no repair runs"
        elif known and repairable is not None and key not in repairable:
            reason = _stuck_reason(col, note, data)
        elif unplanned := split.problem("Chinese", f"note:{nid}"):
            reason = unplanned
        elif attempts >= REJECTIONS:
            reason = f"Rejected {attempts} times in a row: {last}"
            items.append(Attention(REJECTED, card_id, nid, word, reason))
            continue
        else:
            continue
        items.append(Attention(STUCK, card_id, nid, word, reason))
    for fix in pending_fixes(col):
        if problem := fix.problem or split.problem("Chinese", f"fix:{fix.card_id}"):
            note_id = col.db.scalar("select nid from cards where id=?", fix.card_id)
            reason = "The fix of your card is stalled: " + problem
            items.append(
                Attention(STALLED, fix.card_id, note_id or 0, fix.word, reason)
            )
    return items + rejected_parts(col, STORE, rejections, REJECTIONS)


def _stuck_reason(col: Collection, note: Any, data: dict[str, Any]) -> str:
    if any(t.casefold() in ("leech", EXCLUDE_TAG) for t in note.tags):
        return "Tagged leech or excluded, so no repair runs"
    if not isinstance(data.get("split"), dict) and not col.db.scalar(
        "select 1 from cards where id=?", data.get("card_id", 0)
    ):
        return "Its source card was deleted, so no repair can run"
    return "No repair can run: its source card was unsuspended, moved or changed"


def admit(
    col: Collection,
    settings: dict[str, Any],
    config: dict[str, Any],
    drafts: list[Draft],
    lexicon: Lexicon,
) -> AdmissionResult:
    """Re-read everything after generation, then write through native undoable APIs."""
    result: AdmissionResult | None = None

    def transaction() -> None:
        nonlocal result
        result = _admit(col, settings, config, drafts, lexicon)

    try:
        col.db.transact(transaction)
    except Exception:
        col.models._clear_cache()
        raise
    assert result is not None
    return result


def _write_candidate_fields(
    note: Any,
    source: Source,
    valid: Validated,
    text: str,
    evidence: dict[str, list[int]],
    preserve_source: bool,
) -> None:
    note["Text"] = text
    note["Target"] = source.word
    note["Pinyin"] = html.escape(valid.candidate.pinyin)
    note["Meaning"] = html.escape(valid.candidate.explanation or source.definition)
    note["Translation"] = valid.translation
    tested_words = {source.word: source.definition}
    if other := valid.candidate.contrast:
        note["Target"] += " / " + other.word
        note["Pinyin"] += " / " + html.escape(other.pinyin)
        tested_words[other.word] = other.definition
    note["Dependencies"] = html.escape(
        json.dumps(
            {word: evidence.get(word, []) for word in valid.dependencies},
            ensure_ascii=False,
        )
    )
    metadata = _json_field(note["Source"]) if preserve_source else {}
    if other:
        if other.word not in metadata.get("tested_words", {}):
            metadata["contrast_at"] = int(time.time() * 1000)
    else:
        metadata.pop("contrast_at", None)
    metadata.update(
        card_id=source.card_id,
        note_id=source.note_id,
        key=source.key,
        word=source.word,
        definition=source.definition,
        fingerprint=source.fingerprint,
        mode=valid.candidate.mode,
        tested_words=tested_words,
    )
    note["Source"] = html.escape(json.dumps(metadata, ensure_ascii=False))


def _verify_cards(
    cards: list[Any],
    old_cards: dict[int, tuple],
    source: Source,
    valid: Validated,
    kind: str,
) -> None:
    for card in cards:
        ordinal = int(card.ord)
        if ordinal in old_cards:
            state = (
                int(card.id),
                card.type,
                card.queue,
                card.reps,
                card.lapses,
                card.ivl,
                card.due,
                card.factor,
            )
            if state != old_cards[ordinal]:
                raise ValueError("Repair changed an existing card's scheduling")
        elif card.type != 0:
            raise ValueError("Additional sibling was not a new card")
        question, answer = card.question(), card.answer()
        if (
            'class="cloze"' not in question
            or source.word not in plain_text(answer)
            or valid.candidate.translation not in plain_text(question)
        ):
            raise ValueError("Replacement card rendering failed verification")
        if kind and (kind not in question or kind not in answer):
            raise ValueError("Disambiguation label missing from a card side")
        if _template_tests_field(
            {"qfmt": card.template()["qfmt"]}, "Disambiguation"
        ) or _template_tests_field({"qfmt": card.template()["afmt"]}, "Disambiguation"):
            raise ValueError("Disambiguation audit must remain hidden during reviews")


def _admit(
    col: Collection,
    settings: dict[str, Any],
    config: dict[str, Any],
    drafts: list[Draft],
    lexicon: Lexicon,
) -> AdmissionResult:
    fresh_settings = col.get_config(SETTINGS_KEY, {})
    if not fresh_settings.get("enabled") or fresh_settings.get(
        "deck_id"
    ) != settings.get("deck_id"):
        return AdmissionResult(OpChanges(), [], drafts, {})
    current = snapshot(col, fresh_settings, config)
    sources = {source.card_id: source for source in current.sources}
    fixes = dict(col.get_config(FIXES_KEY, {}))
    waiting = waiting_parts(col, STORE)
    remaining: list[Draft] = []
    rejected: dict[str, str] = {}
    admitted: list[int] = []
    updated: list[int] = []
    added_cards = 0
    changes = OpChanges()
    model = None
    undo = None
    reserved: dict[int, int] = {}
    for draft in drafts:
        source = sources.get(draft.source.card_id)
        if (
            source is None
            or source.fingerprint != draft.source.fingerprint
            or source.key != draft.source.key
            or source.existing_fingerprint != draft.source.existing_fingerprint
            or source.learner_feedback != draft.source.learner_feedback
            or source.reported_confusions != draft.source.reported_confusions
        ):
            rejected[draft.source.key] = STALE_SOURCE
            continue
        if draft.audit_only and draft.audit.get("status") == "deferred":
            try:
                validate_audit(draft)
            except ValidationError as exc:
                rejected[source.key] = str(exc)
                continue
            repair_id = current.repairs.get(source.key)
            if source.key in current.fixes:
                # The learner's card stays suspended; the fix waits for a retry.
                rejected[source.key] = str(
                    draft.audit.get("reason", "No unambiguous sentence passed review")
                )
                continue
            if not repair_id:
                rejected[source.key] = "Deferred audit has no existing note"
                continue
            if model is None:
                undo = col.add_custom_undo_entry("Audit Chinese sentence cards")
                model = ensure_model(col)
            note = col.get_note(NoteId(repair_id))
            audit = dict(draft.audit)
            audit["presentation_fingerprint"] = presentation_fingerprint(
                dict(note.items())
            )
            note["Disambiguation"] = html.escape(
                json.dumps(audit, ensure_ascii=False, indent=2)
            )
            col.update_note(note)
            if col.get_note(note.id)["Disambiguation"] != note["Disambiguation"]:
                raise ValueError("Deferred audit field failed verification")
            updated.append(int(note.id))
            rejected[source.key] = str(
                audit.get("reason", "No unambiguous fallback passed review")
            )
            continue
        try:
            validate_audit(draft)
            valid = validate_candidate(
                draft.candidate, source, set(current.known), lexicon
            )
            if not valid.keeps_cards(source.existing_cards):
                raise ValidationError("Repair would delete an existing sibling card")
        except ValueError as exc:
            rejected[source.key] = str(exc)
            continue
        budgets = current.budgets[source.deck_id]
        adjusted = [
            replace(budget, pending=budget.pending + reserved.get(budget.deck_id, 0))
            for budget in budgets
        ]
        # A fix adds a note whose first card takes over the learner's card.
        swap = source.key in current.fixes
        part = source.key in current.splits
        repair_id = None if swap else current.repairs.get(source.key)
        extra_cards = max(0, valid.card_count - source.existing_cards)
        capacity = current.budget_slots(adjusted)
        staged_character = (
            valid.candidate.mode == "characters"
            and extra_cards > capacity
            and source.existing_cards < valid.card_count
            and (bool(repair_id) or swap or capacity >= 1)
        )
        if extra_cards > capacity and not repair_id and not staged_character:
            remaining.append(draft)
            continue
        expected_count = (
            max(1, source.existing_cards + capacity)
            if staged_character
            else valid.card_count
        )
        rendered_text = valid.text
        if staged_character:
            rendered_text = CLOZE.sub(
                lambda m: m[0] if int(m[1]) <= expected_count else m[2], rendered_text
            )
            extra_cards = max(0, expected_count - source.existing_cards)
        if model is None:
            undo = col.add_custom_undo_entry("Update Chinese sentence cards")
            model = ensure_model(col)
        note = col.get_note(NoteId(repair_id)) if repair_id else col.new_note(model)
        old_cards = (
            {
                int(c.ord): (
                    int(c.id),
                    c.type,
                    c.queue,
                    c.reps,
                    c.lapses,
                    c.ivl,
                    c.due,
                    c.factor,
                )
                for c in note.cards()
            }
            if repair_id
            else {}
        )
        audit = dict(draft.audit)
        if extra_cards > capacity and not staged_character:
            # The audit is visible in the editor immediately; no unaffordable sibling
            # is activated or silently suspended to evade the new-card allowance.
            audit.update(
                status="pending",
                required_new_cards=extra_cards,
                presentation_fingerprint=source.existing_fingerprint,
            )
            note["Disambiguation"] = html.escape(
                json.dumps(audit, ensure_ascii=False, indent=2)
            )
            col.update_note(note)
            remaining.append(draft)
            updated.append(int(note.id))
            continue
        if swap:
            note["Source"] = _adoption_metadata(col, source, fixes)
        elif part:
            note["Source"] = note_metadata(waiting[source.key])
        if not draft.audit_only or valid.card_count != source.existing_cards:
            _write_candidate_fields(
                note,
                source,
                valid,
                rendered_text,
                current.evidence,
                bool(repair_id) or swap or part,
            )
            if draft.image:
                note["Meaning"] += answer_image(col, draft.image)
        # Only a pair answering a reported confusion is labelled; cues are not.
        kind = "Disambiguation" if valid.candidate.mode == "contrast" else ""
        note["CardKind"] = kind
        audit.update(
            status="pending" if staged_character else "applied",
            presentation_fingerprint=presentation_fingerprint(dict(note.items())),
        )
        if staged_character:
            audit["required_new_cards"] = valid.card_count - expected_count
        note["Disambiguation"] = html.escape(
            json.dumps(audit, ensure_ascii=False, indent=2)
        )
        held = _drop_hold(note, HOLD_TAG) if repair_id else []
        note.tags = (
            [tag for tag in note.tags if tag != REPAIR_TAG]
            if repair_id
            else [
                GENERATED_TAG,
                KEY_PREFIX + source.key,
                f"chinese-frontier::source::{source.card_id}",
            ]
        )
        if swap:
            note.tags = list(
                dict.fromkeys(
                    note.tags
                    + _adoption_tags(source, fixes, categories.known_keys(col))
                )
            )
        note.tags = [tag for tag in note.tags if tag != "disambiguation"]
        if kind:
            note.tags.append("disambiguation")
        # A contrast pair folds a character note into its first card. That card's
        # character answers never become evidence for the pair's whole words.
        folding = (
            bool(repair_id)
            and valid.candidate.mode == "contrast"
            and source.character_note
        )
        folded = [
            card_id
            for ordinal, (card_id, *_state) in old_cards.items()
            if folding and ordinal >= expected_count
        ]
        if folding:
            data = _json_field(note["Source"])
            data["folded_at"] = int(time.time() * 1000)
            note["Source"] = html.escape(json.dumps(data, ensure_ascii=False))
        if repair_id:
            col.update_note(note)
            if folded:
                col.remove_cards_and_orphaned_notes(folded)
        else:
            col.add_note(note, DeckId(source.deck_id))
        stored = col.get_note(NoteId(note.id))
        cards = stored.cards()
        if (
            (not draft.audit_only and stored["Text"] != rendered_text)
            or len(cards) != expected_count
            or stored["Disambiguation"] != note["Disambiguation"]
        ):
            raise ValueError("Replacement card count or fields failed verification")
        _verify_cards(cards, old_cards, source, valid, kind)
        if repair_id:
            _release(col, cards, held)
        if swap:
            _take_over(col, source, cards, fixes)
        elif part:
            remove_part(col, STORE, source.key)
            fixes = dict(col.get_config(FIXES_KEY, {}))
        added_cards += extra_cards
        (updated if repair_id else admitted).append(int(note.id))
        if staged_character:
            remaining.append(
                replace(
                    draft,
                    source=replace(
                        source,
                        existing_cards=expected_count,
                        existing_fingerprint=presentation_fingerprint(
                            dict(stored.items())
                        ),
                        existing_candidate=asdict(valid.candidate),
                        force_repair=False,
                    ),
                )
            )
        current.existing_keys.add(source.key)
        current.covered_words.add(source.word)
        # The same batch can contain duplicate source keys after crash recovery.
        sources = {
            cid: value
            for cid, value in sources.items()
            if value.key != source.key
            # The parts of a split card may share its word.
            and (
                value.word != source.word
                or value.key in current.splits
                or source.key in current.splits
            )
        }
        for budget in budgets:
            reserved[budget.deck_id] = reserved.get(budget.deck_id, 0) + extra_cards
    if undo is not None:
        changes = col.merge_undo_entries(undo)
    return AdmissionResult(changes, admitted, remaining, rejected, updated, added_cards)
