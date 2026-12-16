# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html
"""Feedback that splits one Frontier card into several."""

# Fixtures shared with the languages' own tests are imported, then requested by name.
# ruff: noqa: F401, F811

from __future__ import annotations

import html
import json
from dataclasses import replace
from threading import Event

import pytest

from anki.consts import QUEUE_TYPE_NEW, QUEUE_TYPE_SUSPENDED

from . import test_chinese_frontier as zh
from . import test_english_frontier as en
from . import test_french_frontier as fr
from .test_chinese_frontier import (
    collection,
    lexicon,
    menu_controller,
    panel_controller,
)
from .test_english_frontier import book, controller

HIT = {"word": "百", "definition": "hundred"}
MANY = {"word": "百", "definition": "numerous, all kinds of"}


def source_of(note) -> dict:
    return json.loads(html.unescape(note["Source"]))


class Replies:
    """A model client answering from a list."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.prompts: list[str] = []

    def check_login(self):
        pass

    def request(self, prompt, _schema, _checker=None):
        self.prompts.append(prompt)
        return self.replies.pop(0)


def reply(*parts, reason="two senses"):
    return {"reason": reason, "parts": list(parts)}


def language():
    from chinese_frontier.parts import CHINESE

    return CHINESE


def split_note(col, lexicon, *parts, **feedback):
    """A generated note whose feedback has just been split into `parts`."""
    from chinese_frontier.collection import record_feedback
    from chinese_frontier.split import plan

    settings, _note, _card, initial = zh.setup_sentence(col)
    note_id = zh.admit(col, settings, {}, [initial], lexicon).admitted[0]
    record_feedback(col, note_id, **(feedback or {"reasons": ("split",)}))
    (request,) = language().requests(col)
    planned = plan(Replies(reply(*parts)), {}, request, language())
    return settings, note_id, language().apply(col, request, planned)


def zh_snapshot(col, settings):
    return zh.snapshot(col, settings, {})


def zh_waiting(col):
    from chinese_frontier.parts import STORE, waiting_parts

    return waiting_parts(col, STORE)


def fr_waiting(col):
    from chinese_frontier.french.parts import STORE
    from chinese_frontier.parts import waiting_parts

    return waiting_parts(col, STORE)


def apply_split(col, lang, *parts):
    from chinese_frontier.split import plan

    (request,) = lang.requests(col)
    return lang.apply(col, request, plan(Replies(reply(*parts)), {}, request, lang))


# Deciding


def test_only_feedback_that_could_ask_for_a_split_is_planned(
    collection,
    lexicon,
):
    from chinese_frontier.collection import record_feedback

    settings, _note, _card, initial = zh.setup_sentence(collection)
    note_id = zh.admit(collection, settings, {}, [initial], lexicon).admitted[0]
    record_feedback(collection, note_id, reasons=("unnatural",))
    assert language().requests(collection) == []
    record_feedback(collection, note_id, note="make one card per meaning")
    (request,) = language().requests(collection)
    assert not request.ticked
    # Nothing is written for the old target while the split is undecided.
    current = zh_snapshot(collection, settings)
    assert current.splitting == {current.sources[0].key}


def test_the_planner_sees_the_card_and_the_comment(collection, lexicon):
    from chinese_frontier.collection import record_feedback
    from chinese_frontier.split import plan

    settings, _note, _card, initial = zh.setup_sentence(collection)
    note_id = zh.admit(collection, settings, {}, [initial], lexicon).admitted[0]
    record_feedback(collection, note_id, reasons=("split",), note="two meanings")
    (request,) = language().requests(collection)
    client = Replies(reply(HIT, MANY))
    parts = plan(client, {}, request, language()).parts
    assert [p.definition for p in parts] == ["hundred", "numerous, all kinds of"]
    assert (
        "这本书有一百页。" in client.prompts[0] and "two meanings" in client.prompts[0]
    )


@pytest.mark.parametrize(
    "parts, problem",
    [
        ((HIT,), "at least 2"),
        ((HIT, HIT), "at least 2"),
        ((HIT, {"word": "学生", "definition": "student"}), "学生"),
        ((HIT, {"word": "百", "definition": " "}), "meaning"),
        (tuple({"word": "百", "definition": str(i)} for i in range(5)), "at most 4"),
    ],
)
def test_an_invalid_plan_gets_one_correction_then_is_declined(
    collection,
    lexicon,
    parts,
    problem,
):
    from chinese_frontier.collection import record_feedback
    from chinese_frontier.split import plan

    settings, _note, _card, initial = zh.setup_sentence(collection)
    note_id = zh.admit(collection, settings, {}, [initial], lexicon).admitted[0]
    record_feedback(collection, note_id, reasons=("split",))
    (request,) = language().requests(collection)
    client = Replies(reply(*parts), reply(*parts))
    planned = plan(client, {}, request, language())
    assert planned.parts == [] and problem in planned.reason
    assert problem in client.prompts[1]
    assert plan(Replies(reply(*parts), reply(HIT, MANY)), {}, request, language()).parts


def test_a_declined_split_leaves_an_ordinary_repair(collection, lexicon):
    settings, note_id, result = split_note(collection, lexicon, note="sounds stiff")
    assert result.parts == []
    assert language().requests(collection) == []
    current = zh_snapshot(collection, settings)
    assert not current.splitting and not current.splits
    (target,) = current.sources
    assert target.force_repair and "sounds stiff" in target.learner_feedback[0]


# Chinese


def test_a_split_keeps_the_note_for_one_part_and_queues_the_rest(
    collection,
    lexicon,
):
    settings, note_id, result = split_note(collection, lexicon, MANY, HIT)
    # The first part keeps the note, its card and its history.
    assert [p.definition for p in result.parts] == [
        "numerous, all kinds of",
        "hundred",
    ]
    current = zh_snapshot(collection, settings)
    by_definition = {s.definition: s for s in current.sources}
    assert set(by_definition) == {"numerous, all kinds of", "hundred"}
    kept, new = by_definition["numerous, all kinds of"], by_definition["hundred"]
    assert current.repairs[kept.key] == note_id and kept.force_repair
    assert set(current.splits) == {new.key}
    assert new.existing_cards == 0 and not new.force_repair
    assert any("Split" in line for line in kept.learner_feedback)
    assert any("Split" in line for line in new.learner_feedback)
    # The new part is not bound by the sentence the learner rejected.
    assert kept.rejected_sentences == ("这本书有一百页。",)
    assert new.rejected_sentences == ()


def test_split_parts_are_admitted_as_separate_notes(collection, lexicon):

    settings, note_id, _result = split_note(collection, lexicon, HIT, MANY)
    (card,) = collection.get_note(note_id).cards()
    assert card.queue == QUEUE_TYPE_SUSPENDED
    current = zh_snapshot(collection, settings)
    drafts = [
        zh.audited_draft(
            s,
            zh.candidate("这本书有百页。" if s.existing_cards else "这本书有一百页。"),
        )
        for s in current.sources
    ]
    result = zh.admit(collection, settings, {}, drafts, lexicon)
    assert result.updated == [note_id] and len(result.admitted) == 1
    assert result.rejected == {} and result.added_cards == 1
    assert [c.id for c in collection.get_note(note_id).cards()] == [card.id]
    new = collection.get_note(result.admitted[0])
    assert new["Meaning"] == "numerous, all kinds of"
    assert new.cards()[0].queue == QUEUE_TYPE_NEW
    assert zh_waiting(collection) == {}
    # Both are represented now, and the original Basic card is not used again.
    after = zh_snapshot(collection, settings)
    assert not after.sources and not after.splits


def test_a_new_part_waits_for_a_new_card_slot(collection, lexicon):
    settings, note_id, _result = split_note(collection, lexicon, HIT, MANY)
    zh.zero_new_cards(collection)
    current = zh_snapshot(collection, settings)
    drafts = [
        zh.audited_draft(
            s,
            zh.candidate("这本书有百页。" if s.existing_cards else "这本书有一百页。"),
        )
        for s in current.sources
    ]
    result = zh.admit(collection, settings, {}, drafts, lexicon)
    assert result.updated == [note_id] and result.admitted == []
    assert [d.source.definition for d in result.remaining] == ["numerous, all kinds of"]


def test_an_admitted_part_can_be_repaired_later(collection, lexicon):
    from chinese_frontier.collection import needs_attention, record_feedback

    settings, _note_id, _result = split_note(collection, lexicon, HIT, MANY)
    current = zh_snapshot(collection, settings)
    part = next(s for s in current.sources if s.key in current.splits)
    (new_id,) = zh.admit(
        collection, settings, {}, [zh.audited_draft(part, zh.candidate())], lexicon
    ).admitted
    record_feedback(collection, new_id, reasons=("unnatural",))
    later = zh_snapshot(collection, settings)
    assert later.repairs[part.key] == new_id
    target = next(s for s in later.sources if s.key == part.key)
    assert target.definition == "numerous, all kinds of"
    assert needs_attention(collection, later, {}, False) == []


def test_a_split_undoes_in_one_step(collection, lexicon):

    settings, note_id, _result = split_note(collection, lexicon, HIT, MANY)
    collection.undo()
    assert zh_waiting(collection) == {}
    assert source_of(collection.get_note(note_id))["definition"] == "definition of 百"


def test_a_split_made_before_newer_feedback_is_dropped(
    collection,
    lexicon,
):
    from chinese_frontier.collection import record_feedback
    from chinese_frontier.split import plan

    settings, _note, _card, initial = zh.setup_sentence(collection)
    note_id = zh.admit(collection, settings, {}, [initial], lexicon).admitted[0]
    record_feedback(collection, note_id, reasons=("split",))
    (request,) = language().requests(collection)
    planned = plan(Replies(reply(HIT, MANY)), {}, request, language())
    record_feedback(collection, note_id, note="no, keep it as one")
    assert language().apply(collection, request, planned).parts == []
    assert zh_waiting(collection) == {}
    assert len(language().requests(collection)) == 1


def test_another_word_on_the_note_drops_its_old_history_as_evidence(
    collection,
    lexicon,
):
    page = {"word": "页", "definition": "page"}
    hundred = {"word": "一", "definition": "one"}
    settings, note_id, _result = split_note(collection, lexicon, page, hundred)
    data = source_of(collection.get_note(note_id))
    assert data["word"] == "页" and data["folded_at"] > 0


def test_a_split_resets_the_repair_count(collection, lexicon):
    from chinese_frontier.collection import record_feedback, repair_count

    settings, _note, _card, initial = zh.setup_sentence(collection)
    note_id = zh.admit(collection, settings, {}, [initial], lexicon).admitted[0]
    for _ in range(3):
        record_feedback(collection, note_id)
    # A fourth plain request hands the note over; a split is a way out instead.
    assert not record_feedback(collection, note_id, reasons=("split",)).handed_over
    (request,) = language().requests(collection)
    from chinese_frontier.split import plan

    planned = plan(Replies(reply(HIT, MANY)), {}, request, language())
    language().apply(collection, request, planned)
    assert repair_count(collection.get_note(note_id)) == 0


def test_a_split_contrast_pair_is_not_rebuilt(collection, lexicon):
    thousand = {"word": "千", "definition": "thousand"}
    settings, _note_id, _result = split_note(
        collection, lexicon, HIT, thousand, reasons=("split",), answered="千"
    )
    current = zh_snapshot(collection, settings)
    assert all(s.reported_confusions == () for s in current.sources)


def test_a_repeatedly_rejected_part_can_be_dropped(collection, lexicon):
    from chinese_frontier.attention import SPLIT
    from chinese_frontier.collection import needs_attention
    from chinese_frontier.runtime import resolve_attention

    settings, note_id, _result = split_note(collection, lexicon, HIT, MANY)
    current = zh_snapshot(collection, settings)
    (key,) = current.splits
    assert needs_attention(collection, current, {}, False) == []
    (item,) = needs_attention(collection, current, {key: (3, "odd")}, False)
    assert item.kind == SPLIT and item.note_id == note_id and "odd" in item.reason
    resolve_attention(collection, item)
    assert not zh_snapshot(collection, settings).splits


def test_a_split_of_the_learners_own_card_keeps_its_schedule(
    collection,
    lexicon,
):
    from chinese_frontier.split import plan

    settings, note, card, _sibling = zh.setup_fix(collection)
    before, fields = zh.scheduling(card), dict(note.items())
    zh.fix(collection, card.id, reasons=("split",))
    (request,) = language().requests(collection)
    planned = plan(Replies(reply(HIT, MANY)), {}, request, language())
    language().apply(collection, request, planned)
    current = zh_snapshot(collection, settings)
    assert len(current.fixes) == 1 and len(current.splits) == 1
    _target, result = zh.admit_fix(collection, settings, lexicon)
    adopted = collection.get_note(result.admitted[0])
    assert zh.scheduling(adopted.cards()[0]) == before
    assert source_of(adopted)["definition"] == "hundred"
    assert dict(collection.get_note(note.id).items()) == fields
    assert len(zh_snapshot(collection, settings).splits) == 1


def test_cancelling_a_split_fix_drops_its_other_parts(collection):
    from chinese_frontier.collection import cancel_fix
    from chinese_frontier.split import plan

    settings, _note, card, _sibling = zh.setup_fix(collection)
    zh.fix(collection, card.id, reasons=("split",))
    (request,) = language().requests(collection)
    planned = plan(Replies(reply(HIT, MANY)), {}, request, language())
    language().apply(collection, request, planned)
    cancel_fix(collection, card.id)
    assert zh_waiting(collection) == {}


def test_the_chinese_panel_offers_a_split(
    collection,
    lexicon,
    panel_controller,
):
    p = panel_controller
    settings, _note, _card, initial = zh.setup_sentence(collection)
    note_id = zh.admit(collection, settings, {}, [initial], lexicon).admitted[0]
    p.controller.feedback_dialog(collection.get_note(note_id).cards()[0].id)
    page = p.host.page()
    assert page["reason.split"]["label"] == "Split into several cards"
    page.act("ok", **{"reason.split": True})
    (request,) = language().requests(collection)
    assert request.ticked


# The background run


@pytest.fixture
def background(monkeypatch, collection):
    """Plans at once, with the replies put in the returned client."""
    from concurrent.futures import Future
    from types import SimpleNamespace

    from chinese_frontier import providers, split

    import aqt
    import aqt.operations
    import aqt.utils

    def run(work, done, uses_collection=True):
        future = Future()
        try:
            future.set_result(work())
        except BaseException as exc:
            future.set_exception(exc)
        done(future)

    client = Replies()
    told: list[str] = []
    mw = SimpleNamespace(
        col=collection,
        taskman=SimpleNamespace(
            run_in_background=run, run_on_main=lambda update: update()
        ),
    )
    monkeypatch.setattr(aqt, "mw", mw)
    monkeypatch.setattr(aqt.operations, "CollectionOp", zh.immediate(collection))
    monkeypatch.setattr(aqt.utils, "tooltip", lambda text, **_k: told.append(text))
    monkeypatch.setattr(providers, "CliGenerator", lambda _config, _stop: client)
    split.retry_at.clear()
    split.failures.clear()
    return SimpleNamespace(client=client, told=told, split=split)


def ticked_note(col, lexicon):
    from chinese_frontier.collection import record_feedback

    settings, _note, _card, initial = zh.setup_sentence(col)
    note_id = zh.admit(col, settings, {}, [initial], lexicon).admitted[0]
    record_feedback(col, note_id, reasons=("split",))
    return settings, note_id


def test_a_background_split_lands_and_tells_the_learner(
    collection,
    lexicon,
    background,
):
    settings, _note_id = ticked_note(collection, lexicon)
    background.client.replies = [reply(HIT, MANY)]
    done = []
    assert background.split.plan_in_background(
        language(), {}, Event(), lambda _e: None, lambda: done.append(1), calls=5
    )
    assert done == [1]
    assert len(zh_snapshot(collection, settings).splits) == 1
    (text,) = background.told
    assert "hundred" in text and "numerous" in text
    assert not background.split.plan_in_background(
        language(), {}, Event(), lambda _e: None, lambda: None, calls=5
    )


def test_a_refused_split_says_why(collection, lexicon, background):
    ticked_note(collection, lexicon)
    background.client.replies = [reply(reason="It tests one thing.")]
    background.split.plan_in_background(
        language(), {}, Event(), lambda _e: None, lambda: None, calls=5
    )
    assert background.told == ["Not split: It tests one thing."]


def test_a_failed_planning_call_waits_and_keeps_the_request(
    collection,
    lexicon,
    background,
):
    ticked_note(collection, lexicon)
    events, done = [], []

    def run():
        return background.split.plan_in_background(
            language(), {}, Event(), events.append, lambda: done.append(1), calls=5
        )

    assert run() and done == [1]  # no reply left: the call raises
    assert any(e.get("outcome") == "error" for e in events)
    assert not run()
    assert len(language().requests(collection)) == 1


def test_no_split_is_planned_without_calls_left(
    collection,
    lexicon,
    background,
):
    ticked_note(collection, lexicon)
    assert not background.split.plan_in_background(
        language(), {}, Event(), lambda _e: None, lambda: None, calls=0
    )


# After an independent review


def test_waiting_parts_live_on_the_note_not_in_the_config(collection, lexicon):
    """Sync replaces the whole config by the newer side's; notes merge singly."""
    _settings, note_id, _result = split_note(collection, lexicon, HIT, MANY)
    (key,) = zh_waiting(collection)
    assert key in source_of(collection.get_note(note_id))["waiting"]
    assert not any("plit" in name for name in collection.all_config())


def test_a_part_may_keep_the_cards_old_meaning(collection, lexicon):
    same = {"word": "百", "definition": "definition of 百"}
    settings, _note_id, _result = split_note(collection, lexicon, HIT, same)
    assert len(zh_snapshot(collection, settings).splits) == 1


def test_a_restored_original_can_be_fixed_again(collection, lexicon):
    from chinese_frontier.collection import restore_original

    settings, _note, card, _sibling = zh.setup_fix(collection)
    zh.fix(collection, card.id, reasons=("split",))
    apply_split(collection, language(), HIT, MANY)
    _target, result = zh.admit_fix(collection, settings, lexicon)
    assert len(zh_waiting(collection)) == 1
    restore_original(collection, result.admitted[0])
    # The whole card is back, so its parts are not added beside it.
    assert zh_waiting(collection) == {}
    zh.fix(collection, card.id, reasons=("unnatural",))
    assert zh_snapshot(collection, settings).fixes


def test_splitting_a_handed_over_card_takes_it_back(collection, lexicon):
    from chinese_frontier.collection import MANUAL_TAG, record_feedback

    settings, _note, _card, initial = zh.setup_sentence(collection)
    note_id = zh.admit(collection, settings, {}, [initial], lexicon).admitted[0]
    for _ in range(4):
        result = record_feedback(collection, note_id)
    assert result.handed_over
    record_feedback(collection, note_id, reasons=("split",))
    note = collection.get_note(note_id)
    assert MANUAL_TAG not in note.tags and "handed_over" not in source_of(note)


def test_an_undone_split_is_not_planned_again(collection, lexicon):
    settings, note_id, _result = split_note(collection, lexicon, HIT, MANY)
    collection.undo()
    assert language().requests(collection) == []
    # It is repaired whole instead of waiting for a plan.
    current = zh_snapshot(collection, settings)
    assert current.repairs and not current.splitting


def test_asking_again_after_undoing_the_feedback_is_planned(collection, lexicon):
    from chinese_frontier.collection import record_feedback

    _settings, note_id, _result = split_note(collection, lexicon, HIT, MANY)
    collection.undo()
    collection.undo()
    assert "feedback" not in source_of(collection.get_note(note_id))
    record_feedback(collection, note_id, reasons=("split",))
    assert len(language().requests(collection)) == 1


def test_new_feedback_is_planned_without_waiting_for_the_backoff(
    background, collection, lexicon
):
    from chinese_frontier.collection import record_feedback

    _settings, note_id = ticked_note(collection, lexicon)
    plan = background.split.plan_in_background
    steps = language(), {}, Event(), lambda _e: None, lambda: None
    assert plan(*steps, calls=5) and not plan(*steps, calls=5)
    record_feedback(collection, note_id, reasons=("split",))
    assert plan(*steps, calls=5)


def test_an_undone_tick_does_not_split_a_later_card(collection, lexicon):
    from chinese_frontier.collection import record_feedback

    settings, note_id, _result = split_note(collection, lexicon, HIT, MANY)
    collection.undo()
    (source,) = zh_snapshot(collection, settings).sources
    draft = zh.audited_draft(source, zh.candidate("这本书有百页。"))
    zh.admit(collection, settings, {}, [draft], lexicon)
    record_feedback(collection, note_id, note="sounds stiff")
    (request,) = language().requests(collection)
    assert not request.ticked


def test_a_declined_comment_adds_no_undo_step(collection, lexicon):
    _settings, note_id, _result = split_note(collection, lexicon, note="stiff")
    assert collection.undo_status().undo == "Fix this sentence"
    collection.undo()
    assert "feedback" not in source_of(collection.get_note(note_id))


def test_classifying_a_comment_meanwhile_keeps_the_plan(collection, lexicon):
    from chinese_frontier.split import plan

    settings, note_id = ticked_note(collection, lexicon)
    (request,) = language().requests(collection)
    planned = plan(Replies(reply(HIT, MANY)), {}, request, language())
    note = collection.get_note(note_id)
    data = source_of(note)
    data["feedback"][-1].update(categories=["tone"], classified=True)
    note["Source"] = html.escape(json.dumps(data, ensure_ascii=False))
    collection.update_note(note)
    assert len(language().apply(collection, request, planned).parts) == 2
    entry = source_of(collection.get_note(note_id))["feedback"][-1]
    assert entry["categories"] == ["tone"] and entry["split"] == "done"


def test_a_plan_that_keeps_failing_backs_off_and_is_reported(
    background, collection, lexicon
):
    from chinese_frontier.collection import needs_attention

    settings, note_id = ticked_note(collection, lexicon)
    waits = []
    for _ in range(3):
        background.split.retry_at.clear()
        assert background.split.plan_in_background(
            language(), {}, Event(), lambda _e: None, lambda: None, calls=5
        )
        (until,) = background.split.retry_at.values()
        waits.append(until)
    assert waits[2] - waits[0] > 3600
    (item,) = needs_attention(collection, zh_snapshot(collection, settings), {}, False)
    assert item.note_id == note_id and "split" in item.reason


# French

BORROW = {"lemma": "emprunter", "pos": "VER", "definition": "to borrow", "form": ""}
TAKE = {"lemma": "emprunter", "pos": "VER", "definition": "to take a route", "form": ""}


def french():
    from chinese_frontier.french.parts import language

    return language(fr.dictionary())


def split_french(col, *parts, **feedback):
    from chinese_frontier.french.collection import record_feedback
    from chinese_frontier.split import plan

    settings, note = fr.admitted_french_note(col, fr.candidate())
    record_feedback(col, note.id, **(feedback or {"reasons": ("split",)}))
    (request,) = french().requests(col)
    planned = plan(Replies(reply(*parts)), {}, request, french())
    return settings, note, french().apply(col, request, planned)


def fr_snapshot(col, settings):
    from chinese_frontier.french.collection import snapshot

    return snapshot(col, settings, {}, fr.dictionary())


def test_a_french_split_keeps_the_note_and_adds_a_new_one(collection):
    from chinese_frontier.french.collection import admit
    from chinese_frontier.french.generation import candidate_hash

    settings, note, result = split_french(collection, BORROW, TAKE)
    assert [p.definition for p in result.parts] == ["to borrow", "to take a route"]
    current = fr_snapshot(collection, settings)
    ((nid, _fp, kept),) = current.repairs.values()
    (part,) = current.splits.values()
    assert nid == note.id and kept.definition == "to borrow"
    assert part.definition == "to take a route" and part.key != kept.key
    assert any("Split" in line for line in part.learner_feedback)
    # The lemma is already covered by a card, which must not block its other sense.
    fresh = replace(fr.candidate(), sentence="Le train, je emprunte.")
    repair = fr.repair_draft(collection, settings, fresh)
    new = replace(
        repair,
        target=part,
        repair_note=0,
        old_fingerprint="",
        candidate=fr.candidate(),
        audit={
            **repair.audit,
            "target_key": part.key,
            "fingerprint": candidate_hash(fr.candidate()),
        },
    )
    admission = admit(collection, settings, {}, [repair, new], fr.dictionary())
    assert admission.rejected == {} and admission.added_cards == 1
    assert len(admission.admitted) == 2 and admission.admitted[0] == note.id
    added = collection.get_note(admission.admitted[1])
    assert source_of(added)["target"]["definition"] == "to take a route"
    assert fr_waiting(collection) == {}
    after = fr_snapshot(collection, settings)
    assert after.repairs == {} and after.splits == {}


def test_french_split_drops_an_inflected_confusion_that_gets_its_own_card(collection):
    take = {"lemma": "prendre", "pos": "VER", "definition": "to take", "form": ""}
    settings, _note, result = split_french(
        collection, BORROW, take, reasons=("split",), answered="prends"
    )
    assert [part.word for part in result.parts] == ["emprunter", "prendre"]
    ((_, _, kept),) = fr_snapshot(collection, settings).repairs.values()
    assert kept.reported_confusions == ()


def test_a_french_split_to_one_verb_form_keeps_confusion_with_a_different_form(
    collection,
):
    present = "prends|prendre|VER|ind:pre:1:s"
    take = {"lemma": "prendre", "pos": "VER", "definition": "to take", "form": present}
    settings, _note, result = split_french(
        collection, BORROW, take, reasons=("split",), answered="prenions"
    )
    assert [part.word for part in result.parts] == ["emprunter", "prendre"]
    ((_, _, kept),) = fr_snapshot(collection, settings).repairs.values()
    assert kept.reported_confusions == ("prenions",)


def test_a_french_part_must_come_from_the_card_and_the_dictionary(
    collection,
):
    from chinese_frontier.french.collection import record_feedback
    from chinese_frontier.split import plan

    _settings, note = fr.admitted_french_note(collection, fr.candidate())
    record_feedback(collection, note.id, reasons=("split",))
    (request,) = french().requests(collection)
    for bad, problem in (
        ({**TAKE, "lemma": "zzz"}, "zzz"),
        ({**TAKE, "lemma": "parler"}, "parler"),
        ({**TAKE, "form": "emprunte|emprunter|VER|bogus"}, "form"),
    ):
        answer = reply(BORROW, bad)
        result = plan(Replies(answer, answer), {}, request, french())
        assert result.parts == [] and problem in result.reason


def test_a_dropped_french_part_is_not_added_by_an_old_draft(collection):
    from chinese_frontier.french.collection import admit
    from chinese_frontier.french.generation import candidate_hash
    from chinese_frontier.french.parts import STORE
    from chinese_frontier.parts import drop_part

    settings, _note, _result = split_french(collection, BORROW, TAKE)
    repair = fr.repair_draft(collection, settings, fr.candidate())
    (part,) = fr_snapshot(collection, settings).splits.values()
    draft = replace(
        repair,
        target=part,
        repair_note=0,
        old_fingerprint="",
        audit={**repair.audit, "target_key": part.key},
    )
    assert draft.audit["fingerprint"] == candidate_hash(draft.candidate)
    drop_part(collection, STORE, part.key)
    assert admit(collection, settings, {}, [draft], fr.dictionary()).admitted == []


def test_a_rejected_verb_form_part_is_named_by_its_form(collection):
    from chinese_frontier.attention import SPLIT
    from chinese_frontier.french.collection import needs_attention

    form = "emprunte|emprunter|VER|ind:pre:1:s"
    settings, _note, _result = split_french(
        collection, BORROW, {**TAKE, "definition": "", "form": form}
    )
    current = fr_snapshot(collection, settings)
    (key,) = current.splits
    items = needs_attention(collection, current, {key: (3, "odd")}, False)
    (item,) = [i for i in items if i.kind == SPLIT]
    assert item.word == "emprunte (form of emprunter)"


def test_a_handed_over_french_card_can_be_split(collection):
    from chinese_frontier.french.collection import record_feedback

    settings, note = fr.admitted_french_note(collection, fr.candidate())
    for _ in range(4):
        result = record_feedback(collection, note.id, note="stiff")
    assert result.handed_over
    assert "split" not in source_of(collection.get_note(note.id))["feedback"][-1]
    record_feedback(collection, note.id, reasons=("split",))
    apply_split(collection, french(), BORROW, TAKE)
    assert fr_snapshot(collection, settings).repairs


def test_a_card_that_becomes_a_verb_form_starts_its_evidence_anew(collection):
    form = "emprunte|emprunter|VER|ind:pre:1:s"
    _settings, note, _result = split_french(
        collection, {**TAKE, "definition": "", "form": form}, BORROW
    )
    assert source_of(collection.get_note(note.id))["folded_at"]


def test_a_french_word_split_away_is_not_introduced_again(collection):
    from chinese_frontier.french.collection import record_feedback

    settings, note = fr.admitted_french_note(collection, fr.candidate())
    record_feedback(collection, note.id, reasons=("split",))
    train = {"lemma": "train", "pos": "NOM", "definition": "train", "form": ""}
    article = {"lemma": "le", "pos": "ART", "definition": "the", "form": ""}
    apply_split(collection, french(), train, article)
    assert ("emprunter", "VER") in fr_snapshot(collection, settings).represented


def test_a_french_split_of_the_learners_own_card(collection):
    from chinese_frontier.french.collection import cancel_fix
    from chinese_frontier.split import plan

    settings, _note, card, _key = fr.user_fix(collection, reasons=("split",))
    assert fr_snapshot(collection, settings).splitting
    (request,) = french().requests(collection)
    planned = plan(Replies(reply(BORROW, TAKE)), {}, request, french())
    french().apply(collection, request, planned)
    current = fr_snapshot(collection, settings)
    ((card_id, _fp, target),) = current.fixes.values()
    assert card_id == card.id and target.definition == "to borrow"
    assert len(current.splits) == 1 and not current.splitting
    cancel_fix(collection, card.id)
    assert fr_waiting(collection) == {}


# English


def second(**changes):
    """Another card from the same book."""
    data = en.written(
        headword="tricoteuses",
        term="tricoteuses",
        lang="French",
        pos="noun",
        passage="The dancers were «[[tricoteuses]]» of a sort.",
        meaning="women who knitted at the guillotine",
        literal=None,
        note=None,
        cue=None,
    )["candidate"]
    return {**data, **changes}


def asked(**changes):
    return {"answered": "", "note": "", "split": True, **changes}


def several(*more):
    return {**en.written(), "more": list(more)}


def test_an_english_repair_returns_every_card_once_each_passes(book):
    from chinese_frontier.english.generation import Repaired, repair

    generator = en.FakeGenerator(several(second()), en.APPROVED, en.APPROVED)
    result = repair(generator, en.job(book, asked()), book)
    assert isinstance(result, Repaired)
    ((extra, title),) = result.more
    assert extra.headword == "tricoteuses" and extra.chapter == "chapter1"
    assert title == "The Grand Ball"
    assert "split" in generator.prompts[0][0]
    assert "«[...]» of a sort" in generator.prompts[2][0]


def test_one_bad_english_part_rejects_the_whole_split(book):
    from chinese_frontier.english.generation import Failed, repair

    review = {**en.APPROVED, "problems": ["wrong sense"], "approved": False}
    generator = en.FakeGenerator(several(second()), en.APPROVED, review)
    result = repair(generator, en.job(book, asked()), book)
    assert result == Failed("tricoteuses: wrong sense")


def test_an_unasked_english_split_is_ignored(book):
    from chinese_frontier.english.generation import Repaired, repair

    generator = en.FakeGenerator(several(second()), en.APPROVED)
    feedback = {"answered": "dharma", "note": ""}
    result = repair(generator, en.job(book, feedback), book)
    assert isinstance(result, Repaired) and result.more == ()


def test_a_ticked_english_split_needs_a_second_card(book):
    from chinese_frontier.english.generation import Failed, repair

    generator = en.FakeGenerator(several(), several())
    result = repair(generator, en.job(book, asked()), book)
    assert isinstance(result, Failed) and "several cards" in result.reason


def test_the_confused_word_may_become_its_own_english_card(book):
    from chinese_frontier.english.generation import Repaired, repair

    own = {**en.APPROVED, "alternatives": [{"answer": "x", "fits": False, "why": ""}]}
    first = {
        **en.APPROVED,
        "alternatives": [{"answer": "tricoteuses", "fits": False, "why": "people"}],
    }
    generator = en.FakeGenerator(several(second()), first, own)
    result = repair(generator, en.job(book, asked(answered="tricoteuses")), book)
    assert isinstance(result, Repaired)


def test_an_english_split_adds_notes_beside_the_original(
    controller,
    collection,
    book,
    monkeypatch,
):
    from chinese_frontier.english import runtime
    from chinese_frontier.english.collection import HOLD_TAG, TAG, repairs_made

    note = en.attached(collection, book)
    before = set(collection.find_notes(""))
    cards = sorted(c.id for c in note.cards())
    generator = en.FakeGenerator(several(second()), en.APPROVED, en.APPROVED)
    monkeypatch.setattr(runtime, "CliGenerator", generator)
    controller.submit_feedback(note.id, answered="", note="", split=True)
    after = collection.get_note(note.id)
    assert sorted(c.id for c in after.cards()) == cards and HOLD_TAG not in after.tags
    (new_id,) = set(collection.find_notes("")) - before
    new = collection.get_note(new_id)
    assert en.parse(dict(new.items())).candidate.headword == "tricoteuses"
    assert TAG in new.tags and HOLD_TAG not in new.tags
    assert {c.did for c in new.cards()} == {c.did for c in after.cards()}
    assert {c.queue for c in new.cards()} == {QUEUE_TYPE_NEW}
    assert repairs_made(collection, note.id) == 0
