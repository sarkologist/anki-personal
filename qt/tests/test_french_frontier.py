# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html
from __future__ import annotations

import html
import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "addons"))
from chinese_frontier.core import ValidationError  # noqa: E402
from chinese_frontier.french.core import (  # noqa: E402
    POLICY,
    Candidate,
    Knowledge,
    Target,
    validate,
)
from chinese_frontier.french.lexicon import (  # noqa: E402
    Form,
    Lexicon,
    normalize,
    tokens,
)

from .test_frontier_panels import FakeHost  # noqa: E402


def dictionary():
    return Lexicon(
        [
            Form("je", "je", "PRO"),
            Form("tu", "tu", "PRO"),
            Form("le", "le", "ART"),
            Form("train", "train", "NOM"),
            Form("prends", "prendre", "VER", "ind:pre:1:s"),
            Form("prenions", "prendre", "VER", "ind:imp:1:p"),
            Form("regarde", "regarder", "VER", "ind:pre:1:s"),
            Form("parle", "parler", "VER", "ind:pre:1:s"),
            Form("emprunte", "emprunter", "VER", "ind:pre:1:s"),
            Form("emprunter", "emprunter", "VER", "inf"),
        ],
        [],
    )


def learned(*surfaces):
    lex = dictionary()
    k = Knowledge()
    for surface in surfaces:
        k.learn(surface, lex, 1, surface)
    return k


def candidate(answer="emprunte"):
    return Candidate(
        "Je emprunte le train.",
        answer,
        "I borrow the train.",
        "borrow",
        "word",
        "",
        (),
        ("ind:pre:1:s",),
        (),
    )


def target():
    return Target("emprunter", "VER", "borrow", "vocabulary", "dictionary", 1, 10)


def test_infinitive_does_not_establish_conjugated_forms():
    k = learned("emprunter")
    assert "emprunte" not in k.surfaces
    assert not k.licenses(dictionary().analyses("emprunte")[0], dictionary())


def test_one_regular_verb_does_not_license_an_entire_pattern():
    k = learned("regarde")
    assert not k.licenses(dictionary().analyses("emprunte")[0], dictionary())


def test_two_regular_verbs_license_only_the_demonstrated_form():
    k = learned("regarde", "parle")
    assert k.licenses(dictionary().analyses("emprunte")[0], dictionary())
    assert not k.licenses(dictionary().analyses("prenions")[0], dictionary())


def test_vocabulary_target_rejects_unknown_conjugation():
    with pytest.raises(ValidationError, match="grammar"):
        validate(candidate(), target(), learned("je", "le", "train"), dictionary())


def test_unknown_context_is_rejected():
    with pytest.raises(ValidationError, match="train"):
        validate(
            candidate(), target(), learned("je", "le", "regarde", "parle"), dictionary()
        )


def annotated(sentence, surface, *known, lemma="avoir", features="ind:pre:3:s"):
    """A valid card whose context carries one annotation, with `a` in the lexicon."""
    forms = [f for group in dictionary().forms.values() for f in group]
    lex = Lexicon([*forms, Form("a", "avoir", "VER", "ind:pre:3:s")], [])
    k = Knowledge()
    for word in ("je", "le", "train", "regarde", "parle", *known):
        k.learn(word, lex, 1, word)
    use = {"surface": surface, "lemma": lemma, "pos": "VER", "features": features}
    c = replace(candidate(), sentence=sentence, uses=(use,))
    return lambda: validate(c, target(), k, lex)


def test_verb_inside_a_known_phrase_may_be_annotated():
    annotated("Il y a le train, je emprunte.", "a", "il y a")()


def test_verb_after_an_elided_clitic_is_read_without_the_clitic():
    annotated("Le train n'a je emprunte.", "n'a", "ne", "a")()


def test_verb_inside_a_known_elided_phrase_may_be_annotated():
    annotated("Le train n'a je emprunte.", "n'a", "n'a")()


def test_wrong_analysis_inside_a_known_phrase_is_still_rejected():
    with pytest.raises(ValidationError, match="annotation: a"):
        annotated("Il y a le train, je emprunte.", "a", "il y a", features="inf")()


def test_annotating_a_word_absent_from_the_sentence_names_it():
    with pytest.raises(ValidationError, match="annotation: regarde"):
        annotated(
            "Il y a le train, je emprunte.",
            "regarde",
            "il y a",
            lemma="regarder",
            features="ind:pre:1:s",
        )()


def test_whole_word_has_visible_translation_and_no_definition_hint():
    valid = validate(
        candidate(),
        target(),
        learned("je", "le", "train", "regarde", "parle"),
        dictionary(),
    )
    assert valid.text == "Je {{c1::emprunte}} le train."
    assert valid.translation == "I borrow the train."
    assert "borrow" not in valid.text


def test_apostrophes_and_accents_are_preserved():
    assert normalize("L’autre") == "l'autre"
    assert tokens("J’ai déjà payé.") == ["j'", "ai", "déjà", "payé"]
    assert normalize("été") != normalize("ete")


def test_partial_word_cloze_never_establishes_a_whole_word():
    lex = dictionary()
    k = Knowledge()
    k.learn("prend", lex, 1, "stem", partial=True)
    assert not k.surfaces and not k.forms


def test_fitting_alternative_overrides_model_approval():
    from chinese_frontier.french.generation import validate_review

    c = candidate()
    review = {
        "approved": True,
        "context_checks": context_checks(),
        "reason": "fine",
        "search_summary": "checked verbs",
        "alternatives": [
            {
                "example": 0,
                "answer": "loue",
                "fits_context": True,
                "fits_cloze": True,
                "reason": "also works",
            }
        ],
    }
    assert not validate_review(review, c, target())


def uncued_competitor_review():
    return {
        "approved": True,
        "context_checks": context_checks(),
        "reason": "fine",
        "search_summary": "checked",
        "explains_distinction": True,
        "alternatives": [
            {
                "example": 0,
                "answer": "loue",
                "fits_context": True,
                "fits_cloze": False,
                "reason": "fits but not the blank",
            }
        ],
    }


def test_vocabulary_whole_word_blank_has_no_cue_to_exclude_a_fitting_competitor():
    from chinese_frontier.french.generation import validate_review

    assert not validate_review(uncued_competitor_review(), candidate(), target())


def test_conjugation_blank_keeps_the_reviewers_cue_judgment():
    # The infinitive cue is visible, so a context fit can still miss the blank.
    from dataclasses import replace

    from chinese_frontier.french.generation import validate_review

    conjugation = replace(target(), kind="conjugation")
    assert validate_review(uncued_competitor_review(), candidate(), conjugation)


def test_a_conjugation_cue_does_not_exclude_an_answer_to_the_other_example():
    from dataclasses import asdict

    from chinese_frontier.french.generation import validate_review

    t = replace(target(), kind="conjugation", reported_confusions=("prends",))
    other = replace(candidate("prends"), sentence="Je prends le train.")
    c = replace(candidate(), mode="contrast", cue="emprunter", contrast=asdict(other))
    review = uncued_competitor_review()
    review["context_checks"] = context_checks("le train", "le train")
    review["alternatives"][0].update(answer="prends", fits_context=False)
    review["alternatives"].append(
        {
            **review["alternatives"][0],
            "example": 1,
            "answer": c.answer,
            "fits_context": True,
        }
    )
    review["explains_distinction"] = True

    assert not validate_review(review, c, t)


def test_audit_requires_alternative_checks_for_every_example():
    from chinese_frontier.french.generation import validate_review

    with pytest.raises(ValidationError, match="alternatives"):
        validate_review(
            {
                "approved": True,
                "context_checks": context_checks(),
                "reason": "fine",
                "search_summary": "checked",
                "alternatives": [],
            },
            candidate(),
            target(),
        )


@pytest.fixture
def collection(tmp_path):
    from anki.collection import Collection

    col = Collection(str(tmp_path / "test.anki2"))
    yield col
    col.close()


def log_review(col, card_id: int, *, days: int, ease: int = 3, at: int = 3600) -> None:
    """A review `days` before today, `at` seconds into that day. Revlog ids
    are milliseconds, so it takes the next one free from then."""
    start = (col.sched.day_cutoff - days * 86400 + at) * 1000
    stamp = col.db.scalar(
        "select coalesce(max(id) + 1, ?) from revlog where id between ? and ?",
        start,
        start,
        start + 3_599_999,
    )
    col.db.execute(
        "insert into revlog values (?,?,?,?,?,?,?,?,?)",
        stamp,
        card_id,
        0,
        ease,
        1,
        1,
        2500,
        1000,
        1,
    )


def add_cloze(col, text, *, learned=False, suspended=False):
    model = col.models.by_name("Cloze")
    note = col.new_note(model)
    note["Text"] = text
    col.add_note(note, 1)
    for card in note.cards():
        if learned:
            card.queue = card.type = 2
            card.reps = 2
            card.due = col.sched.today + 100
            col.update_card(card)
            for days in (2, 3):
                log_review(col, card.id, days=days)
        if suspended:
            col.sched.suspend_cards([card.id])
    return note


def test_snapshot_only_establishes_live_tested_ordinals(collection):
    from chinese_frontier.french.collection import snapshot

    note = add_cloze(collection, "{{c1::je}} {{c2::tu}} le train.", learned=True)
    collection.sched.suspend_cards([note.cards()[1].id])
    current = snapshot(collection, {"deck_id": 1}, {}, dictionary())
    assert set(current.known.surfaces) == {"je"}
    assert "le" not in current.known.surfaces


def test_partial_cloze_is_not_learning_evidence(collection):
    from chinese_frontier.french.collection import snapshot

    add_cloze(collection, "Je {{c1::prend}}s le train.", learned=True)
    assert not snapshot(collection, {"deck_id": 1}, {}, dictionary()).known.surfaces


def test_native_admission_leaves_all_existing_rows_and_history_intact(collection):
    from chinese_frontier.french.collection import SETTINGS, admit
    from chinese_frontier.french.generation import Draft, candidate_hash

    settings = {"enabled": True, "deck_id": 1}
    collection.set_config(SETTINGS, settings)
    for word in ("je", "le", "train", "regarde", "parle"):
        add_cloze(collection, "{{c1::" + word + "}}", learned=True)
    add_cloze(collection, "Je {{c1::prends}} le train.", suspended=True)
    before = {
        table: collection.db.all("select * from " + table)
        for table in ("notes", "cards", "revlog", "notetypes")
    }
    c = candidate()
    t = target()
    review = {
        "approved": True,
        "context_checks": context_checks(),
        "reason": "Clear translation",
        "search_summary": "Checked alternatives",
        "alternatives": [
            {
                "example": 0,
                "answer": "loue",
                "fits_context": False,
                "fits_cloze": True,
                "reason": "rent is different from borrow",
            }
        ],
    }
    draft = Draft(
        t,
        c,
        {
            "policy": POLICY,
            "target_key": t.key,
            "fingerprint": candidate_hash(c),
            "review": review,
            "provider": "codex",
        },
    )
    result = admit(collection, settings, {}, [draft], dictionary())
    assert len(result.admitted) == 1
    for table, rows in before.items():
        after = {r[0]: r for r in collection.db.all("select * from " + table)}
        assert all(after[row[0]] == row for row in rows), table
    assert admit(collection, settings, {}, [draft], dictionary()).admitted == []
    note = collection.get_note(result.admitted[0])
    assert len(note.cards()) == 1
    question = note.cards()[0].question()
    assert c.translation in question and "Checked alternatives" not in question
    assert "Checked alternatives" not in note.cards()[0].answer()
    assert "Checked alternatives" in note["Disambiguation"]


def test_pending_new_card_reserves_the_only_slot(collection):
    from chinese_frontier.french.collection import snapshot

    conf = collection.decks.config_dict_for_deck_id(1)
    conf["new"]["perDay"] = 1
    collection.decks.update_config(conf)
    add_cloze(collection, "{{c1::train}}")
    assert snapshot(collection, {"deck_id": 1}, {}, dictionary()).slots == 0
    ahead = snapshot(collection, {"deck_id": 1}, {"lookahead_days": 2}, dictionary())
    assert ahead.slots == 2


def test_paused_settings_never_admit(collection):
    from chinese_frontier.french.collection import SETTINGS, admit

    collection.set_config(SETTINGS, {"enabled": False, "deck_id": 1})
    result = admit(collection, {"enabled": True, "deck_id": 1}, {}, [], dictionary())
    assert not result.admitted


def test_edit_cloze_filters_still_establish_tested_words(collection):
    from chinese_frontier.french.collection import snapshot

    model = collection.models.by_name("Cloze")
    model["tmpls"][0]["qfmt"] = "{{edit:cloze:Text}}"
    collection.models.update_dict(model)
    add_cloze(collection, "{{c1::train}}", learned=True)
    assert (
        "train" in snapshot(collection, {"deck_id": 1}, {}, dictionary()).known.surfaces
    )


def test_subject_resolves_person_without_establishing_other_persons(collection):
    from chinese_frontier.french.collection import snapshot

    lex = dictionary()
    lex = Lexicon(
        [f for fs in lex.forms.values() for f in fs]
        + [Form("prends", "prendre", "VER", "ind:pre:2:s")],
        [],
    )
    add_cloze(collection, "Je {{c1::prends}} le train.", learned=True)
    known = snapshot(collection, {"deck_id": 1}, {}, lex).known
    assert "prends|prendre|VER|ind:pre:1:s" in known.forms
    assert "prends|prendre|VER|ind:pre:2:s" not in known.forms


def test_same_person_with_multiple_tenses_is_not_generalized(collection):
    from chinese_frontier.french.collection import snapshot

    lex = Lexicon(
        [
            Form("finit", "finir", "VER", "ind:pre:3:s"),
            Form("finit", "finir", "VER", "ind:pas:3:s"),
        ],
        [],
    )
    add_cloze(collection, "Il {{c1::finit}}.", learned=True)
    known = snapshot(collection, {"deck_id": 1}, {}, lex).known
    assert "finit" in known.surfaces and not known.forms


def test_real_resource_morphology_splits_syncretic_codes():
    from chinese_frontier.french.lexicon import verb_features

    assert verb_features("ind:pre:1,ind:pre:2,imp:pre:2", "", "s") == [
        "ind:pre:1:s",
        "ind:pre:2:s",
        "imp:pre:2:s",
    ]
    assert verb_features("par:pas:", "f", "p") == ["par:pas:f:p"]


def test_repair_api_cannot_touch_a_legacy_note(collection):
    from chinese_frontier.french.collection import request_repair

    note = add_cloze(collection, "{{c1::train}}")
    before = collection.db.all("select * from notes")
    with pytest.raises(ValueError, match="generated"):
        request_repair(collection, int(note.id))
    assert collection.db.all("select * from notes") == before


def test_lefff_blocks_a_bogus_avoir_participle():
    from chinese_frontier.french.lexicon import lefff_verbs

    forms = lefff_verbs(
        "a\tv\tavoir\tP3s\neu\tv\tavoir\tKms\nemprunte\tv\temprunter\tPS13s"
    )
    assert ("a", "avoir", "ind:pre:3:s") in forms
    assert ("a", "avoir", "par:pas:m:s") not in forms
    assert ("eu", "avoir", "par:pas:m:s") in forms
    assert ("emprunte", "emprunter", "sub:pre:1:s") in forms


def test_lefff_invariable_participle_reads_as_masculine_singular():
    from chinese_frontier.french.lexicon import lefff_verbs

    # Lefff writes invariable participles (été, pu, fallu) as a bare "K".
    assert lefff_verbs("été\tv\têtre\tK\npu\tv\tpouvoir\tK") == {
        ("été", "être", "par:pas:m:s"),
        ("pu", "pouvoir", "par:pas:m:s"),
    }


def test_lefff_supplies_verb_readings_lexique_leaves_incomplete():
    # Lexique 4.1 leaves 8_Nombre empty for many common forms, lists bogus
    # readings (vais as "inf") and misses syncretism (allions as sub:pre).
    header = "1_Mot\t3_Phono_IPA\t4_Lemme\t5_Cgram\t7_Genre\t8_Nombre\t9_InfoVER\t10_FreqMot\t12_FreqLemme"
    rows = [
        "vais\tvɛ\taller\tVER\t\t\tind:pre:1,inf\t300\t900",
        "allons\talɔ̃\taller\tVER\t\t\tind:pre:1,imp:pre:1,inf\t200\t900",
        "ira\tiʁa\taller\tVER\t\t\tind:fut:3\t50\t900",
        "allions\taljɔ̃\taller\tVER\t\tp\tind:imp:1\t5\t900",
        "allé\tale\taller\tVER\tm\ts\tpar:pas\t40\t900",
        "allé\tale\taller\tVER\tm\ts\tpar:pas\t1\t900",
    ] + [f"mot{i}\t\tmot{i}\tNOM\tm\ts\t\t1\t1" for i in range(10000)]
    lefff = "\n".join(
        [
            "vais\tv\taller\tP1s",
            "allons\tv\taller\tP1p",
            "allons\tv\taller\tY1p",
            "ira\tv\taller\tF3s",
            "allions\tv\taller\tI1p",
            "allions\tv\taller\tS1p",
            "allé\tv\taller\tKms",
        ]
        + [f"pad{i}\tv\tpad\tW" for i in range(10000)]
    )
    graded = "word\ttag\n" + "\n".join(f"mot{i}\tN" for i in range(1000))
    lex = Lexicon.parse("\n".join([header] + rows), graded, "", lefff)

    def readings(surface):
        return sorted(f.features for f in lex.analyses(surface))

    assert readings("vais") == ["ind:pre:1:s"]
    assert readings("allons") == ["imp:pre:1:p", "ind:pre:1:p"]
    assert readings("ira") == ["ind:fut:3:s"]
    assert readings("allions") == ["ind:imp:1:p", "sub:pre:1:p"]
    # Duplicate Lexique rows collapse into one form, keeping the larger frequency.
    assert [(f.features, f.frequency, f.ipa) for f in lex.analyses("allé")] == [
        ("par:pas:m:s", 40, "ale")
    ]
    assert lex.analyses("vais")[0].frequency == 300


def test_verb_features_without_lefff_infer_a_missing_number():
    from chinese_frontier.french.lexicon import verb_features

    assert verb_features("ind:pre:1,imp:pre:1", "", "") == [
        "ind:pre:1:s",
        "ind:pre:1:p",
        "imp:pre:1:s",
        "imp:pre:1:p",
    ]


@pytest.mark.parametrize("outdated_policy", [False, True])
def test_generated_repair_preserves_card_ids_and_scheduling(
    collection, outdated_policy
):
    from dataclasses import replace

    from chinese_frontier.french.collection import (
        SETTINGS,
        admit,
        request_repair,
        snapshot,
    )
    from chinese_frontier.french.generation import Draft, candidate_hash

    settings = {"enabled": True, "deck_id": 1}
    collection.set_config(SETTINGS, settings)
    for word in ("je", "le", "train", "regarde", "parle"):
        add_cloze(collection, "{{c1::" + word + "}}", learned=True)
    c = candidate()
    t = target()
    review = {
        "approved": True,
        "context_checks": context_checks(),
        "reason": "clear",
        "search_summary": "Checked rent",
        "alternatives": [
            {
                "example": 0,
                "answer": "loue",
                "fits_context": False,
                "fits_cloze": True,
                "reason": "rent differs",
            }
        ],
    }
    d = Draft(
        t,
        c,
        {
            "policy": POLICY,
            "target_key": t.key,
            "fingerprint": candidate_hash(c),
            "review": review,
        },
    )
    nid = admit(collection, settings, {}, [d], dictionary()).admitted[0]
    before = collection.db.all("select * from cards where nid=?", nid)
    if outdated_policy:
        import html
        import json

        note = collection.get_note(nid)
        metadata = json.loads(html.unescape(note["Source"]))
        metadata["policy"] = POLICY - 1
        note["Source"] = html.escape(json.dumps(metadata))
        collection.update_note(note)
    else:
        request_repair(collection, nid)
    current = snapshot(collection, settings, {}, dictionary())
    repair = current.repairs[t.key]
    assert admit(
        collection,
        settings,
        {},
        [replace(d, repair_note=nid, old_fingerprint=repair[1])],
        dictionary(),
    ).admitted == [nid]
    assert collection.db.all("select * from cards where nid=?", nid) == before
    assert not snapshot(collection, settings, {}, dictionary()).repairs


def test_repair_does_not_overwrite_a_concurrent_edit(collection):
    from dataclasses import replace

    from chinese_frontier.french.collection import (
        SETTINGS,
        admit,
        request_repair,
        snapshot,
    )
    from chinese_frontier.french.generation import Draft, candidate_hash

    settings = {"enabled": True, "deck_id": 1}
    collection.set_config(SETTINGS, settings)
    for word in ("je", "le", "train", "regarde", "parle"):
        add_cloze(collection, "{{c1::" + word + "}}", learned=True)
    c = candidate()
    t = target()
    r = {
        "approved": True,
        "context_checks": context_checks(),
        "reason": "clear",
        "search_summary": "checked",
        "alternatives": [
            {
                "example": 0,
                "answer": "loue",
                "fits_context": False,
                "fits_cloze": True,
                "reason": "different",
            }
        ],
    }
    d = Draft(
        t,
        c,
        {
            "policy": POLICY,
            "target_key": t.key,
            "fingerprint": candidate_hash(c),
            "review": r,
        },
    )
    nid = admit(collection, settings, {}, [d], dictionary()).admitted[0]
    request_repair(collection, nid)
    old = snapshot(collection, settings, {}, dictionary()).repairs[t.key][1]
    note = collection.get_note(nid)
    note["Meaning"] = "user edit"
    collection.update_note(note)
    result = admit(
        collection,
        settings,
        {},
        [replace(d, repair_note=nid, old_fingerprint=old)],
        dictionary(),
    )
    assert not result.admitted and collection.get_note(nid)["Meaning"] == "user edit"


def test_standalone_subject_establishes_present_not_subjunctive(collection):
    from chinese_frontier.french.collection import snapshot

    lex = Lexicon(
        [
            Form("parle", "parler", "VER", "ind:pre:1:s"),
            Form("parle", "parler", "VER", "sub:pre:1:s"),
        ],
        [],
    )
    add_cloze(collection, "Je {{c1::parle}}.", learned=True)
    known = snapshot(collection, {"deck_id": 1}, {}, lex).known
    assert "parle|parler|VER|ind:pre:1:s" in known.forms
    assert "parle|parler|VER|sub:pre:1:s" not in known.forms


@pytest.mark.parametrize(
    "text,indicative",
    [
        ("Le soir, je {{c1::parle}} français.", True),
        ("Est-ce que je {{c1::parle}} trop ?", True),
        ("Qu'est-ce qu'il {{c1::parle}} bien !", True),
        ("Il faut que je {{c1::parle}}.", False),
        ("Il faut qu'il {{c1::parle}}.", False),
        ("Bien qu'elle {{c1::parle}} vite, on comprend.", False),
        ("Quoiqu'il {{c1::parle}} peu, il écoute.", False),
        ("Il faut quʼil {{c1::parle}}.", False),
        ("La raison pour laquelle je {{c1::parle}} est simple.", False),
        # Relative clauses after an indefinite or superlative antecedent can
        # be subjunctive without que.
        ("Je cherche un endroit où je {{c1::parle}} librement.", False),
        ("C'est le seul sujet dont il {{c1::parle}}.", False),
        ("C'est la seule personne à qui je {{c1::parle}}.", False),
        ("C'est le meilleur outil avec lequel je {{c1::parle}}.", False),
    ],
)
def test_subject_without_preceding_que_rules_out_subjunctive(
    collection, text, indicative
):
    from chinese_frontier.french.collection import snapshot

    lex = Lexicon(
        [
            Form("parle", "parler", "VER", feature)
            for feature in (
                "ind:pre:1:s",
                "sub:pre:1:s",
                "ind:pre:3:s",
                "sub:pre:3:s",
            )
        ],
        [],
    )
    add_cloze(collection, text, learned=True)
    known = snapshot(collection, {"deck_id": 1}, {}, lex).known
    person = "1:s" if " je " in f" {text.lower()} " else "3:s"
    assert (f"parle|parler|VER|ind:pre:{person}" in known.forms) == indicative
    assert f"parle|parler|VER|sub:pre:{person}" not in known.forms


def test_contrast_uses_one_card_and_labels_both_sides(collection):
    from chinese_frontier.french.collection import SETTINGS, admit
    from chinese_frontier.french.generation import Draft, candidate_hash

    lex = Lexicon(
        [
            Form("un", "un", "ART", "m:s"),
            Form("une", "un", "ART", "f:s"),
            Form("homme", "homme", "NOM", "m:s"),
            Form("femme", "femme", "NOM", "f:s"),
            Form("arrive", "arriver", "VER", "ind:pre:3:s"),
            Form("fille", "fille", "NOM", "f:s"),
        ],
        [],
    )
    for word in ("un", "une", "femme", "arrive"):
        add_cloze(collection, "{{c1::" + word + "}}", learned=True)
    settings = {"enabled": True, "deck_id": 1}
    collection.set_config(SETTINGS, settings)
    other = {
        "sentence": "Une femme arrive.",
        "answer": "femme",
        "translation": "A woman arrives.",
        "meaning": "woman",
        "mode": "word",
        "cue": "",
        "uses": [
            {
                "surface": "arrive",
                "lemma": "arriver",
                "pos": "VER",
                "features": "ind:pre:3:s",
            }
        ],
        "grammar": ["ind:pre:3:s"],
        "constructions": [],
        "contrast": None,
        "explanation": "",
    }
    c = Candidate(
        "Un homme arrive.",
        "homme",
        "A man arrives.",
        "man",
        "contrast",
        "",
        tuple(other["uses"]),
        ("ind:pre:3:s",),
        (),
        other,
    )
    t = Target("homme", "NOM", "adult-male", "vocabulary", "man", 1, 10)
    alternatives = [
        {
            "example": i,
            "answer": "fille",
            "fits_context": False,
            "fits_cloze": True,
            "reason": "A girl does not match the man/woman translation.",
        }
        for i in (0, 1)
    ]
    audit = {
        "policy": POLICY,
        "target_key": t.key,
        "fingerprint": candidate_hash(c),
        "review": {
            "approved": True,
            "reason": "clear",
            "search_summary": "checked counterparts",
            "context_checks": context_checks("arrive", "arrive"),
            "alternatives": alternatives,
        },
    }
    from dataclasses import replace

    from chinese_frontier.french.collection import snapshot

    known = snapshot(collection, settings, {}, lex).known
    # Avoided words apply to the second example too.
    with pytest.raises(ValidationError, match="avoid: une"):
        validate(c, replace(t, avoid_words=("une",)), known, lex)
    # A reported confusion is answered only by a contrast with that word.
    validate(c, replace(t, reported_confusions=("femme",)), known, lex)
    with pytest.raises(ValidationError, match="reported confusion"):
        validate(c, replace(t, reported_confusions=("fille",)), known, lex)
    # The learner may confuse it with a word they have not learned yet.
    girl = replace(
        c,
        contrast=other | {"sentence": "Une fille arrive.", "answer": "fille"},
    )
    validate(girl, replace(t, reported_confusions=("fille",)), known, lex)
    with pytest.raises(ValidationError, match="established"):
        validate(girl, t, known, lex)
    single = replace(c, mode="word", contrast=None)
    validate(single, t, known, lex)
    # A confusion asks for context that rules it out, not necessarily a pair.
    validate(single, replace(t, reported_confusions=("femme",)), known, lex)
    result = admit(collection, settings, {}, [Draft(t, c, audit)], lex)
    assert len(result.admitted) == 1
    note = collection.get_note(result.admitted[0])
    cards = note.cards()
    assert len(cards) == 1
    assert (
        "Disambiguation" in cards[0].question()
        and "Disambiguation" in cards[0].answer()
    )
    assert (
        "A man arrives." in cards[0].question()
        and "A woman arrives." in cards[0].question()
    )
    assert "checked counterparts" not in cards[0].question()


def test_review_requires_a_target_binding():
    from chinese_frontier.french.generation import Draft, candidate_hash

    c = candidate()
    t = target()
    with pytest.raises(ValidationError, match="matching"):
        Draft(
            t,
            c,
            {
                "policy": POLICY,
                "target_key": "different",
                "fingerprint": candidate_hash(c),
                "review": {},
            },
        ).verify()


def test_deferred_targets_do_not_hide_the_rest_of_the_frontier(tmp_path):
    from threading import Event

    from chinese_frontier.french.generation import choose_targets
    from chinese_frontier.french.lexicon import Entry

    entries = [Entry(f"mot{i}", "NOM", 1, 100 - i) for i in range(60)]
    lex = Lexicon([], entries)
    lex.definitions = lambda entry, folder: [
        {"sense": entry.lemma, "definition": "A source sense."}
    ]
    deferred = {
        Target(
            e.lemma, e.pos, e.lemma, "vocabulary", "A source sense.", 1, e.frequency
        ).key
        for e in entries[:55]
    }
    selected = choose_targets(
        lex, Knowledge(), set(), set(), tmp_path, 2, deferred, Event()
    )
    assert selected and selected[0].lemma == "mot55"


def test_french_contrast_cue_cannot_reveal_the_other_answer():
    from dataclasses import asdict

    other = replace(candidate(), cue="emprunter")
    c = replace(
        candidate("emprunter"),
        sentence="emprunter le train.",
        translation="Borrow the train.",
        mode="contrast",
        grammar=("inf",),
        contrast=json.loads(json.dumps(asdict(other))),
    )
    known = learned("je", "le", "train", "emprunte", "emprunter")

    with pytest.raises(ValidationError, match="reveals the other answer"):
        validate(c, target(), known, dictionary())


def test_contrast_selects_the_declared_verb_not_a_homograph():
    import json
    from dataclasses import asdict

    present = Form("est", "être", "VER", "ind:pre:3:s")
    past = Form("était", "être", "VER", "ind:imp:3:s")
    lex = Lexicon([Form("est", "est", "NOM", "m:s"), present, past], [])
    known = Knowledge({"il": [], "est": []}, {present.key}, {("être", "VER")})
    other = Candidate(
        "Il est ici.",
        "est",
        "He is here.",
        "is",
        "word",
        "être",
        (
            {
                "surface": "est",
                "lemma": "être",
                "pos": "VER",
                "features": present.features,
            },
        ),
        (),
        (),
    )
    known.surfaces["ici"] = []
    c = Candidate(
        "Il était ici.",
        "était",
        "He was here.",
        "was",
        "contrast",
        "être",
        (),
        (),
        (),
        json.loads(json.dumps(asdict(other))),
    )
    t = Target("être", "VER", "established", "conjugation", "be", 1, 10, past.key)
    text = validate(c, t, known, lex).text
    assert 'Il {{c1::était}} ici.<div class="cue">Verb: être</div>' in text
    assert 'Il {{c1::est}} ici.<div class="cue">Verb: être</div>' in text


def test_early_stem_is_saved_for_the_final_fallback():
    import json
    from dataclasses import asdict
    from threading import Event

    from chinese_frontier.french.generation import candidate_hash, generate

    whole = candidate()
    stem = Candidate(**{**asdict(whole), "mode": "stem", "explanation": "empr"})
    t = target()

    class Client:
        count = 0

        def check_login(self):
            pass

        def request(self, prompt, schema):
            self.count += 1
            if self.count in (1, 3):
                c = whole if self.count == 1 else stem
                return json.loads(
                    json.dumps(
                        {"proposals": [{"key": t.key, "candidates": [asdict(c)]}]}
                    )
                )
            c = whole if self.count == 2 else stem
            return {
                "reviews": [
                    {
                        "key": t.key,
                        "fingerprint": candidate_hash(c),
                        "approved": self.count == 4,
                        "context_checks": context_checks(),
                        "reason": "checked",
                        "search_summary": "checked takes versus borrows",
                        "alternatives": [
                            {
                                "example": 0,
                                "answer": "prends",
                                "fits_context": True,
                                "fits_cloze": self.count == 2,
                                "reason": "The competing verb does not match the visible prefix.",
                            }
                        ],
                    }
                ]
            }

    drafts, failures = generate(
        [t],
        learned("je", "le", "train", "regarde", "parle"),
        dictionary(),
        {},
        Event(),
        Client(),
    )
    assert not failures
    assert len(drafts) == 1 and drafts[0].candidate.mode == "stem"


def test_saved_stem_keeps_its_own_illustration(monkeypatch):
    from dataclasses import asdict
    from threading import Event
    from unittest.mock import Mock

    from chinese_frontier.french.generation import candidate_hash, generate

    stem = replace(candidate(), mode="stem", explanation="empr")
    t = target()
    review = dict(
        uncued_competitor_review(), key=t.key, fingerprint=candidate_hash(stem)
    )
    client = Mock(spec=["check_login", "request"])
    client.request.side_effect = [
        {
            "proposals": [
                dict(
                    key=t.key,
                    candidates=[json.loads(json.dumps(asdict(stem)))],
                    illustration="train",
                )
            ]
        },
        {
            "proposals": [
                dict(key=t.key, candidates=[], reason="none", illustration="wrong")
            ]
        },
        {"reviews": [review]},
    ]
    subjects = []
    monkeypatch.setattr(
        "chinese_frontier.french.generation.illustrate",
        lambda subject, *_: subjects.append(subject),
    )
    drafts, failures = generate(
        [t],
        learned("je", "le", "train", "regarde", "parle"),
        dictionary(),
        {"images": "web"},
        Event(),
        client,
    )
    assert not failures
    assert drafts[0].candidate.mode == "stem"
    assert subjects == ["train"]


def test_automatic_refill_stops_at_the_daily_cap(monkeypatch):
    from threading import Event
    from types import SimpleNamespace

    from chinese_frontier.french import runtime

    scheduled = []
    monkeypatch.setattr(
        runtime,
        "mw",
        SimpleNamespace(
            taskman=SimpleNamespace(
                run_in_background=lambda work, done, **kwargs: scheduled.append(
                    (work, done)
                )
            )
        ),
    )
    controller = runtime.Controller.__new__(runtime.Controller)
    controller.valid = lambda epoch: True
    controller.save = lambda: None
    controller.state = {"day": 1, "batches": 8}
    controller.busy = True
    current = SimpleNamespace(
        day=1,
        slots=3,
        repairs={},
        fixes={},
        known=SimpleNamespace(version="known", surfaces={"je": []}),
    )
    controller.scanned(
        current, {}, {"auto_fill": True, "max_batches_per_day": 8}, None, Event(), 0
    )
    assert not scheduled and controller.state["batches"] == 8
    assert controller.status == "French generation resumes next Anki day."
    controller.scanned(
        current, {}, {"auto_fill": True, "max_batches_per_day": 9}, None, Event(), 0
    )
    assert len(scheduled) == 1
    assert controller.state["batches"] == 9


def test_daily_cap_holds_even_when_the_cycle_has_room():
    from chinese_frontier.refill import refill_ready

    state = {"day": 1, "batches": 8, "cycle_batches": 0, "cycle_limit": 32}
    assert not refill_ready(state, 1, 10, 0, {"max_batches_per_day": 8}, 100)
    assert refill_ready(state, 2, 10, 0, {"max_batches_per_day": 8}, 100)


def test_spent_call_budget_stops_refill_for_the_day():
    from chinese_frontier.refill import calls_left, refill_ready

    state = {"day": 1, "batches": 0, "telemetry": {"days": {"1": {"calls": 29}}}}
    config = {"max_calls_per_day": 30}
    assert calls_left(state, config) == 1
    assert refill_ready(state, 1, 10, 0, config, 100)
    state["telemetry"]["days"]["1"]["calls"] = 30
    assert not refill_ready(state, 1, 10, 0, config, 100)
    # Yesterday's calls do not count against a new Anki day.
    assert refill_ready(state, 2, 10, 0, config, 100)


def test_deferral_attempts_survive_vocabulary_changes():
    from chinese_frontier.french.runtime import defer_target

    state = {}
    defer_target(state, "k", "ambiguous", "v1", 0)
    defer_target(state, "k", "ambiguous", "v2", 0)
    assert state["deferred"]["k"]["attempts"] == 2
    assert state["deferred"]["k"]["retry_after"] == 1800 * 4


def test_refill_budget_adapts_to_approval_yield():
    from chinese_frontier.refill import refill_ready

    high = {"day": 1, "attempted": 100, "approved": 80}
    low = {"day": 1, "attempted": 100, "approved": 5}
    assert refill_ready(high, 1, 10, 0, {}, 100)
    assert refill_ready(low, 1, 10, 0, {}, 100)
    assert low["cycle_limit"] > high["cycle_limit"]
    assert low["cycle_limit"] == 32


def test_refill_retries_automatically_on_the_same_day_after_cooldown():
    import json

    from chinese_frontier.refill import refill_ready

    state = {"day": 1, "batches": 4, "cycle_batches": 4, "cycle_limit": 4}
    config = {"refill_retry_seconds": 60}
    assert not refill_ready(state, 1, 3, 0, config, 100)
    state = json.loads(json.dumps(state))  # Profile reopen keeps the cooldown.
    assert not refill_ready(state, 1, 3, 0, config, 159)
    assert refill_ready(state, 1, 3, 0, config, 160)
    assert state["batches"] == 4
    assert state["cycle_batches"] == 0 and state["refill_at"] == 0


def test_refill_budget_shrinks_when_fewer_slots_need_filling():
    from chinese_frontier.refill import refill_ready

    one = {"day": 1, "attempted": 100, "approved": 80}
    ten = dict(one)
    assert refill_ready(one, 1, 1, 0, {}, 100)
    assert refill_ready(ten, 1, 10, 0, {}, 100)
    assert one["cycle_limit"] < ten["cycle_limit"]


def test_no_slots_or_repairs_never_requests_a_refill():
    from chinese_frontier.refill import refill_ready

    state = {"day": 1, "batches": 8}
    assert not refill_ready(state, 1, 0, 0, {}, 100)
    assert "cycle_limit" not in state


def test_new_anki_day_clears_refill_cooldown_and_yield_statistics():
    from chinese_frontier.refill import refill_ready

    state = {
        "day": 1,
        "batches": 32,
        "attempted": 100,
        "approved": 1,
        "cycle_batches": 32,
        "cycle_limit": 32,
        "refill_at": 1000,
    }
    assert refill_ready(state, 2, 3, 0, {}, 100)
    assert state["batches"] == state["attempted"] == state["approved"] == 0
    assert state["refill_at"] == 0


def test_no_eligible_targets_do_not_consume_model_batches_or_spin():
    from chinese_frontier.refill import record_batch, refill_ready, reserve_batch

    state = {"day": 1, "batches": 8}
    assert refill_ready(state, 1, 3, 0, {}, 100)
    reserve_batch(state)
    record_batch(state, 0, 0, {}, 100)
    assert state["batches"] == 8 and state["cycle_batches"] == 0
    assert not refill_ready(state, 1, 3, 0, {}, 101)


def test_explicit_daily_budget_is_respected_when_auto_fill_is_disabled():
    from chinese_frontier.refill import refill_ready

    state = {"day": 1, "batches": 8}
    assert not refill_ready(
        state, 1, 3, 0, {"auto_fill": False, "max_batches_per_day": 8}, 100
    )


def test_a_later_timeout_keeps_earlier_independent_approvals():
    import json
    from dataclasses import asdict
    from threading import Event

    from chinese_frontier.french.generation import candidate_hash, generate

    c, t = candidate(), target()
    other = Target("chaise", "NOM", "chair", "vocabulary", "chair", 1, 10)

    class Client:
        calls = 0

        def check_login(self):
            pass

        def request(self, prompt, schema):
            self.calls += 1
            if self.calls == 1:
                return json.loads(
                    json.dumps(
                        {"proposals": [{"key": t.key, "candidates": [asdict(c)]}]}
                    )
                )
            if self.calls == 2:
                return {
                    "reviews": [
                        {
                            "key": t.key,
                            "fingerprint": candidate_hash(c),
                            "approved": True,
                            "context_checks": context_checks(),
                            "reason": "checked",
                            "search_summary": "checked alternatives",
                            "alternatives": [
                                {
                                    "example": 0,
                                    "answer": "prends",
                                    "fits_context": False,
                                    "fits_cloze": False,
                                    "reason": "different meaning",
                                }
                            ],
                        }
                    ]
                }
            raise TimeoutError("codex generation timed out")

    saved = []
    events = []
    with pytest.raises(TimeoutError) as error:
        generate(
            [t, other],
            learned("je", "le", "train", "regarde", "parle"),
            dictionary(),
            {},
            Event(),
            Client(),
            on_approved=saved.extend,
            progress=events.append,
        )
    assert len(getattr(error.value, "drafts", [])) == 1
    error.value.drafts[0].verify()
    assert len(saved) == 1
    assert events[-1]["finished"] and "timed out" in events[-1]["error"]
    assert events[-1]["target_count"] == 1
    assert events[-1]["targets"][0]["key"] == other.key
    assert events[-1]["elapsed_seconds"] >= 0
    assert error.value.keys == (other.key,)


def test_french_reviews_every_valid_candidate_and_admits_the_shortest():
    from dataclasses import asdict
    from threading import Event

    from chinese_frontier.french.generation import candidate_hash, generate

    t, tight = target(), candidate()
    full = replace(tight, sentence="Le train, je emprunte le train.")

    def review(c):
        return {
            "key": t.key,
            "fingerprint": candidate_hash(c),
            "approved": True,
            "context_checks": context_checks(),
            "reason": "checked",
            "search_summary": "checked alternatives",
            "alternatives": [
                {
                    "example": 0,
                    "answer": "prends",
                    "fits_context": False,
                    "fits_cloze": False,
                    "reason": "different meaning",
                }
            ],
        }

    class Client:
        prompts: list[str] = []

        def check_login(self):
            pass

        def request(self, prompt, schema):
            self.prompts.append(prompt)
            if len(self.prompts) == 1:
                return json.loads(
                    json.dumps(
                        {
                            "proposals": [
                                {
                                    "key": t.key,
                                    "candidates": [asdict(full), asdict(tight)],
                                }
                            ]
                        }
                    )
                )
            return {"reviews": [review(full), review(tight)]}

    client = Client()
    drafts, _failures = generate(
        [t],
        learned("je", "le", "train", "regarde", "parle"),
        dictionary(),
        {},
        Event(),
        client,
    )
    assert [d.candidate.sentence for d in drafts] == [tight.sentence]
    assert len(client.prompts) == 2
    assert full.sentence in client.prompts[1] and tight.sentence in client.prompts[1]


def test_a_competitor_found_on_either_candidate_survives_into_the_lesson():
    from dataclasses import asdict
    from threading import Event

    from chinese_frontier.french.generation import candidate_hash, generate

    t, tight = target(), candidate()
    full = replace(tight, sentence="Le train, je emprunte le train.")

    def review(c, fits):
        return {
            "key": t.key,
            "fingerprint": candidate_hash(c),
            "approved": False,
            "context_checks": context_checks(),
            "reason": "checked",
            "search_summary": "checked alternatives",
            "alternatives": [
                {
                    "example": 0,
                    "answer": "prends",
                    "fits_context": fits,
                    "fits_cloze": fits,
                    "reason": "same meaning" if fits else "different meaning",
                }
            ],
        }

    replies = iter(
        [
            json.loads(
                json.dumps(
                    {
                        "proposals": [
                            {"key": t.key, "candidates": [asdict(tight), asdict(full)]}
                        ]
                    }
                )
            ),
            {"reviews": [review(tight, True), review(full, False)]},
        ]
    )

    class Client:
        def check_login(self):
            pass

        def request(self, prompt, schema):
            return next(replies, {"proposals": [{"key": t.key, "candidates": []}]})

    _drafts, failures = generate(
        [t],
        learned("je", "le", "train", "regarde", "parle"),
        dictionary(),
        {},
        Event(),
        Client(),
    )
    lesson = json.loads(failures[t.key])
    assert any(a["fits_context"] and a["fits_cloze"] for a in lesson["alternatives"])


def test_a_rejected_tight_candidate_falls_back_to_the_approved_fuller_one():
    from dataclasses import asdict
    from threading import Event

    from chinese_frontier.french.generation import candidate_hash, generate

    t, tight = target(), candidate()
    full = replace(tight, sentence="Le train, je emprunte le train.")

    def review(c, approved):
        return {
            "key": t.key,
            "fingerprint": candidate_hash(c),
            "approved": approved,
            "context_checks": context_checks(),
            "reason": "checked",
            "search_summary": "checked alternatives",
            "alternatives": [
                {
                    "example": 0,
                    "answer": "prends",
                    "fits_context": not approved,
                    "fits_cloze": not approved,
                    "reason": "checked",
                }
            ],
        }

    replies = iter(
        [
            json.loads(
                json.dumps(
                    {
                        "proposals": [
                            {"key": t.key, "candidates": [asdict(tight), asdict(full)]}
                        ]
                    }
                )
            ),
            {"reviews": [review(tight, False), review(full, True)]},
        ]
    )

    class Client:
        def check_login(self):
            pass

        def request(self, prompt, schema):
            return next(replies)

    drafts, _failures = generate(
        [t],
        learned("je", "le", "train", "regarde", "parle"),
        dictionary(),
        {},
        Event(),
        Client(),
    )
    assert [d.candidate.sentence for d in drafts] == [full.sentence]


def test_independent_review_omits_irrelevant_vocabulary():
    import json
    from dataclasses import asdict
    from threading import Event

    from chinese_frontier.french.generation import candidate_hash, generate

    c, t = candidate(), target()
    known = learned("je", "le", "train", "regarde", "parle")
    known.surfaces["unrelatedword"] = [{"card": 999, "context": "An unrelated source."}]
    prompts = []

    class Client:
        def check_login(self):
            pass

        def request(self, prompt, schema):
            prompts.append(prompt)
            if len(prompts) == 1:
                return json.loads(
                    json.dumps(
                        {"proposals": [{"key": t.key, "candidates": [asdict(c)]}]}
                    )
                )
            return {
                "reviews": [
                    {
                        "key": t.key,
                        "fingerprint": candidate_hash(c),
                        "approved": True,
                        "context_checks": context_checks(),
                        "reason": "checked",
                        "search_summary": "checked alternatives",
                        "alternatives": [
                            {
                                "example": 0,
                                "answer": "prends",
                                "fits_context": False,
                                "fits_cloze": False,
                                "reason": "different meaning",
                            }
                        ],
                    }
                ]
            }

    drafts, failures = generate([t], known, dictionary(), {}, Event(), Client())
    assert drafts and not failures
    assert "unrelatedword" not in prompts[1]
    assert '"train"' in prompts[1]


def test_reviewed_source_selection_is_relevant_and_does_not_invent_evidence():
    from chinese_frontier.french.generation import source_evidence

    records = [
        {"card": 1, "context": "Il est gentil."},
        {"card": 2, "context": "Le déjeuner est délicieux."},
    ]
    known = Knowledge(surfaces={"est": records})
    selected = source_evidence(
        known, {"est", "unknown"}, "Le déjeuner était délicieux.", 1
    )
    assert selected == {"est": [records[1]]}


def test_conjugation_review_receives_tested_meaning_evidence():
    from chinese_frontier.french.generation import verb_evidence

    lex = dictionary()
    known = learned("prends")
    t = Target(
        "prendre",
        "VER",
        "established",
        "conjugation",
        "take",
        1,
        10,
        "prenions|prendre|VER|ind:imp:1:p",
    )
    assert verb_evidence(t, known, lex) == {"prends": known.surfaces["prends"]}


def test_timeout_automatically_retries_soon_with_a_smaller_batch(monkeypatch):
    from types import SimpleNamespace

    from chinese_frontier.french import runtime

    scheduled = []
    monkeypatch.setattr(
        runtime,
        "mw",
        SimpleNamespace(
            progress=SimpleNamespace(
                single_shot=lambda delay, callback: scheduled.append((delay, callback))
            )
        ),
    )
    monkeypatch.setattr(runtime, "tooltip", lambda *args, **kwargs: None)
    monkeypatch.setattr(runtime.time, "time", lambda: 100)
    controller = runtime.Controller.__new__(runtime.Controller)
    controller.valid = lambda epoch: True
    controller.save = lambda: None
    controller.state = {"active_batch_size": 3}
    controller.busy = True
    controller.failed(TimeoutError("codex generation timed out"), 0)
    assert not controller.busy
    assert controller.state["retry_after"] == 220
    assert controller.state["retry_batch_size"] == 1
    assert "Automatic retry" in controller.status
    assert scheduled[0][0] == 120000


def test_timed_out_targets_are_deferred_without_losing_their_lesson():
    from chinese_frontier.french import runtime

    state = {
        "deferred": {
            "lesson": {
                "reason": "No blade word is established",
                "vocabulary": "v0",
                "attempts": 4,
                "retry_after": 0,
            }
        }
    }
    runtime.defer_timed_out(
        state, ["fresh", "lesson", "approved"], {"approved"}, "v1", 100
    )
    deferred = state["deferred"]
    assert "approved" not in deferred
    assert deferred["fresh"]["retry_after"] > 100
    assert "timed out" in deferred["fresh"]["reason"]
    assert deferred["lesson"]["reason"] == "No blade word is established"
    assert deferred["lesson"]["vocabulary"] == "v1"
    assert deferred["lesson"]["retry_after"] > 100


def test_non_timeout_account_errors_keep_the_longer_backoff(monkeypatch):
    from chinese_frontier.french import runtime

    monkeypatch.setattr(runtime, "tooltip", lambda *args, **kwargs: None)
    monkeypatch.setattr(runtime.time, "time", lambda: 100)
    controller = runtime.Controller.__new__(runtime.Controller)
    controller.valid = lambda epoch: True
    controller.save = lambda: None
    controller.state = {"active_batch_size": 3}
    controller.failed(RuntimeError("subscription unavailable"), 0)
    assert controller.state["retry_after"] == 1900
    assert "retry_batch_size" not in controller.state


def test_settings_status_shows_active_phase_elapsed_time_and_saved_work(monkeypatch):
    from chinese_frontier.french import runtime

    monkeypatch.setattr(runtime.time, "time", lambda: 115)
    controller = runtime.Controller.__new__(runtime.Controller)
    controller.status = "Checking alternative answers (attempt 2/3)"
    controller.request_started_at = 100
    controller.busy = True
    controller.state = {"drafts": [{}]}
    text = controller.status_text()
    assert "Checking alternative answers" in text
    assert "15s elapsed" in text and "approved card" in text


def test_infinitive_complement_recognizes_reviewed_verb_despite_noun_homograph(
    collection,
):
    from chinese_frontier.french.collection import snapshot

    lex = Lexicon(
        [
            Form("doit", "devoir", "VER", "ind:pre:3:s"),
            Form("doit", "doit", "NOM", "m:s"),
            Form("être", "être", "VER", "inf"),
        ],
        [],
    )
    add_cloze(collection, "Ce document {{c1::doit}} être signé.", learned=True)
    known = snapshot(collection, {"deck_id": 1}, {}, lex).known
    assert "doit|devoir|VER|ind:pre:3:s" in known.forms
    assert ("devoir", "VER") in known.meanings
    assert ("doit", "NOM") not in known.meanings


def test_infinitive_complement_does_not_resolve_competing_verb_readings(collection):
    from chinese_frontier.french.collection import snapshot

    lex = Lexicon(
        [
            Form("vit", "vivre", "VER", "ind:pre:3:s"),
            Form("vit", "voir", "VER", "ind:pas:3:s"),
            Form("vit", "vit", "NOM", "m:s"),
            Form("venir", "venir", "VER", "inf"),
        ],
        [],
    )
    add_cloze(collection, "Cet homme {{c1::vit}} venir le train.", learned=True)
    known = snapshot(collection, {"deck_id": 1}, {}, lex).known
    assert not known.forms and not known.meanings


def test_noun_homograph_without_verb_context_remains_unresolved(collection):
    from chinese_frontier.french.collection import snapshot

    lex = Lexicon(
        [
            Form("doit", "devoir", "VER", "ind:pre:3:s"),
            Form("doit", "doit", "NOM", "m:s"),
        ],
        [],
    )
    add_cloze(collection, "Le {{c1::doit}}.", learned=True)
    known = snapshot(collection, {"deck_id": 1}, {}, lex).known
    assert not known.forms and not known.meanings


def test_unseen_live_target_is_covered_without_becoming_known_context(collection):
    from chinese_frontier.french.collection import snapshot

    add_cloze(collection, "Je {{c1::prends}} le train.")
    current = snapshot(collection, {"deck_id": 1}, {}, dictionary())
    assert ("prendre", "VER") in current.covered
    assert "prends|prendre|VER|ind:pre:1:s" in current.covered_forms
    assert not current.known.surfaces and not current.known.forms


def test_suspended_targets_do_not_establish_coverage(collection):
    from chinese_frontier.french.collection import snapshot

    add_cloze(collection, "Je {{c1::prends}} le train.", suspended=True)
    current = snapshot(collection, {"deck_id": 1}, {}, dictionary())
    assert not current.covered and not current.covered_forms


def test_selection_skips_covered_lemma_even_when_morphology_is_unresolved(tmp_path):
    from threading import Event

    from chinese_frontier.french.generation import choose_targets
    from chinese_frontier.french.lexicon import Entry

    lex = Lexicon([], [Entry("homme", "NOM", 1, 100), Entry("enjeu", "NOM", 4, 10)])
    lex.definitions = lambda entry, folder: [
        {"sense": entry.lemma, "definition": "sense"}
    ]
    selected = choose_targets(
        lex,
        Knowledge(),
        set(),
        set(),
        tmp_path,
        1,
        set(),
        Event(),
        covered={("homme", "NOM")},
    )
    assert [t.lemma for t in selected] == ["enjeu"]


def b2_inventory():
    from chinese_frontier.french.lexicon import Entry

    # Thirty established B2 words: the old automatic floor would be B2.
    entries = [Entry(f"known{i}", "NOM", 4, 10) for i in range(30)]
    known = Knowledge(meanings={(f"known{i}", "NOM") for i in range(30)})
    return entries, known


def senses(lex):
    lex.definitions = lambda entry, folder: [
        {"sense": entry.lemma, "definition": "sense"}
    ]
    return lex


def test_vocabulary_targets_are_the_most_frequent_words_checked_as_new(tmp_path):
    from threading import Event

    from chinese_frontier.french.core import WordCheck
    from chinese_frontier.french.generation import choose_targets
    from chinese_frontier.french.lexicon import Entry

    entries, known = b2_inventory()
    entries += [Entry("enjeu", "NOM", 4, 10), Entry("argent", "NOM", 1, 400)]
    lex = senses(Lexicon([], entries))
    check = WordCheck(new=frozenset({("enjeu", "NOM"), ("argent", "NOM")}))
    selected = choose_targets(
        lex, known, set(), set(), tmp_path, 1, set(), Event(), check=check
    )
    assert [t.lemma for t in selected] == ["argent"]


def test_words_checked_as_known_are_never_targets(tmp_path):
    from threading import Event

    from chinese_frontier.french.core import WordCheck
    from chinese_frontier.french.generation import choose_targets
    from chinese_frontier.french.lexicon import Entry

    lex = senses(
        Lexicon([], [Entry("oui", "ADV", 1, 3000), Entry("enjeu", "NOM", 4, 10)])
    )
    check = WordCheck(
        known=frozenset({("oui", "ADV")}), new=frozenset({("enjeu", "NOM")})
    )
    selected = choose_targets(
        lex, Knowledge(), set(), set(), tmp_path, 2, set(), Event(), check=check
    )
    assert [t.lemma for t in selected] == ["enjeu"]


def test_unchecked_words_wait_for_the_word_check(tmp_path):
    from threading import Event

    from chinese_frontier.french.core import WordCheck
    from chinese_frontier.french.generation import choose_targets
    from chinese_frontier.french.lexicon import Entry

    lex = senses(Lexicon([], [Entry("argent", "NOM", 1, 400)]))
    assert not choose_targets(
        lex, Knowledge(), set(), set(), tmp_path, 1, set(), Event(), check=WordCheck()
    )


def test_word_check_lists_unchecked_untested_words_by_frequency():
    from chinese_frontier.french.core import WordCheck
    from chinese_frontier.french.generation import check_candidates
    from chinese_frontier.french.lexicon import Entry

    entries, known = b2_inventory()
    entries += [
        Entry("le", "ART", 1, 9000),
        Entry("oui", "ADV", 1, 3000),
        Entry("homme", "NOM", 1, 1200),
        Entry("argent", "NOM", 1, 400),
        Entry("tuer", "VER", 2, 900),
        Entry("enjeu", "NOM", 4, 10),
    ]
    lex = Lexicon([], entries)
    check = WordCheck(known=frozenset({("oui", "ADV")}))
    shown = check_candidates(lex, known, {("tuer", "VER")}, set(), check, 2)
    assert [(e.lemma, e.pos) for e in shown] == [("homme", "NOM"), ("argent", "NOM")]


def test_word_check_records_ticked_words_as_known_and_the_rest_as_new():
    from chinese_frontier.french.core import WordCheck

    check = WordCheck(known=frozenset({("oui", "ADV")}))
    check = check.record([("homme", "NOM"), ("argent", "NOM")], {("homme", "NOM")})
    assert check.known == {("oui", "ADV"), ("homme", "NOM")}
    assert check.new == {("argent", "NOM")}
    assert WordCheck.read(check.as_dict()) == check


def test_targets_once_omitted_as_too_easy_are_offered_again():
    from chinese_frontier.french.runtime import drop_difficulty_deferrals

    state = {
        "deferred": {
            "easy": {"reason": "Target does not match demonstrated difficulty"},
            "failed": {"reason": "No valid proposal"},
        }
    }
    drop_difficulty_deferrals(state)
    assert list(state["deferred"]) == ["failed"]


def test_coverage_counts_established_content_words_by_level_and_frequency():
    from chinese_frontier.french.generation import coverage
    from chinese_frontier.french.lexicon import Entry

    entries = [
        Entry("le", "ART", 1, 9000),
        Entry("homme", "NOM", 1, 1200),
        Entry("argent", "NOM", 1, 400),
        Entry("enjeu", "NOM", 4, 10),
    ]
    known = Knowledge(meanings={("homme", "NOM"), ("enjeu", "NOM")})
    result = coverage(Lexicon([], entries), known, bands=(2,))
    assert result == {
        "scale": "CEFR level",
        "levels": [["A1", 1, 2], ["B2", 1, 1]],
        "frequency": [["Top 2", 1, 2]],
    }


def test_covered_conjugation_is_not_reintroduced(tmp_path):
    from threading import Event

    from chinese_frontier.french.generation import choose_targets

    f = Form("doit", "devoir", "VER", "ind:pre:3:s", frequency=100)
    lex = Lexicon([f], [])
    known = Knowledge(meanings={("devoir", "VER")})
    assert not choose_targets(
        lex, known, set(), set(), tmp_path, 1, set(), Event(), covered_forms={f.key}
    )


def test_intermediate_selection_does_not_fall_back_to_elementary_conjugations(tmp_path):
    from threading import Event

    from chinese_frontier.french.generation import choose_targets

    lex = Lexicon(
        [
            Form("doit", "devoir", "VER", "ind:pre:3:s", frequency=100),
            Form("devrait", "devoir", "VER", "cnd:pre:3:s", frequency=10),
        ],
        [],
    )
    known = Knowledge(meanings={("devoir", "VER")})
    selected = choose_targets(
        lex, known, set(), set(), tmp_path, 1, set(), Event(), minimum_level=4
    )
    assert [t.form_key for t in selected] == ["devrait|devoir|VER|cnd:pre:3:s"]


def test_selection_uses_current_sense_instead_of_obsolete_first_result(tmp_path):
    from threading import Event

    from chinese_frontier.french.generation import choose_targets
    from chinese_frontier.french.lexicon import Entry

    lex = Lexicon([], [Entry("vaisseau", "NOM", 4, 10)])
    lex.definitions = lambda entry, folder: [
        {"sense": "obsolete", "definition": "(Vieilli) Vase."},
        {"sense": "current", "definition": "Navire."},
    ]
    selected = choose_targets(
        lex, Knowledge(), set(), set(), tmp_path, 1, set(), Event()
    )
    assert [t.sense for t in selected] == ["current"]


def test_target_ranker_cannot_introduce_a_target_outside_the_verified_pool():
    from threading import Event

    from chinese_frontier.french.generation import rank_targets

    class Client:
        def check_login(self):
            pass

        def request(self, prompt, schema):
            return {"selected": [{"key": "invented", "reason": "advanced"}]}

    with pytest.raises(ValidationError, match="supplied targets"):
        rank_targets([target()], 1, learned(), dictionary(), {}, Event(), Client())


def test_target_ranker_uses_reviewed_examples_and_can_choose_fewer_targets():
    from threading import Event

    from chinese_frontier.french.generation import rank_targets
    from chinese_frontier.french.lexicon import Entry

    t = target()
    lex = Lexicon([Form("preuve", "preuve", "NOM")], [Entry("preuve", "NOM", 4, 10)])
    known = Knowledge()
    known.learn("preuve", lex, 123, "Le juge demande une preuve.")

    class Client:
        def check_login(self):
            pass

        def request(self, prompt, schema):
            assert "Le juge demande une preuve." in prompt
            return {"selected": [{"key": t.key, "reason": "Useful new meaning."}]}

    assert rank_targets([t], 4, known, lex, {}, Event(), Client()) == [t]


def test_vocabulary_uses_declared_form_instead_of_first_dictionary_reading():
    from dataclasses import replace

    lex = dictionary()
    lex = Lexicon(
        [f for forms in lex.forms.values() for f in forms]
        + [
            Form("cherche", "chercher", "VER", "imp:pre:2:s"),
            Form("cherche", "chercher", "VER", "ind:pre:1:s"),
        ],
        [],
    )
    known = learned("je", "le", "train", "regarde", "parle")
    c = replace(
        candidate(),
        sentence="Je cherche le train.",
        answer="cherche",
        translation="I'm looking for the train.",
    )
    t = Target("chercher", "VER", "look-for", "vocabulary", "look for", 1, 10)
    valid = validate(c, t, known, lex)
    assert valid.form_key == "cherche|chercher|VER|ind:pre:1:s"


def test_vocabulary_target_form_is_separate_from_context_verb_form():
    from dataclasses import replace

    lex = Lexicon(
        [f for forms in dictionary().forms.values() for f in forms]
        + [
            Form("cherche", "chercher", "VER", "ind:pre:1:s"),
            Form("cherche", "chercher", "VER", "ind:pre:3:s"),
            Form("regarde", "regarder", "VER", "ind:pre:3:s"),
            Form("parle", "parler", "VER", "ind:pre:3:s"),
            Form("pense", "penser", "VER", "ind:pre:1:s"),
            Form("qu'", "que", "CON"),
            Form("il", "il", "PRO"),
        ],
        [],
    )
    known = learned("je", "le", "train", "regarde", "parle")
    for word in ("pense", "qu'", "il"):
        known.learn(word, lex, 1, word)
    for word, lemma in (("regarde", "regarder"), ("parle", "parler")):
        known.learn(
            word, lex, 2, "Il " + word, form_key=word + "|" + lemma + "|VER|ind:pre:3:s"
        )
    c = replace(
        candidate(),
        sentence="Je pense qu'il cherche le train.",
        answer="cherche",
        grammar=("ind:pre:1:s", "ind:pre:3:s"),
        uses=(
            {
                "surface": "pense",
                "lemma": "penser",
                "pos": "VER",
                "features": "ind:pre:1:s",
            },
        ),
    )
    t = Target("chercher", "VER", "look-for", "vocabulary", "look for", 1, 10)
    assert validate(c, t, known, lex).form_key == "cherche|chercher|VER|ind:pre:3:s"


def test_words_inside_a_live_phrase_cloze_are_covered_without_granting_context(
    collection,
):
    from chinese_frontier.french.collection import snapshot

    add_cloze(collection, "Je {{c1::prends le train}}.")
    current = snapshot(collection, {"deck_id": 1}, {}, dictionary())
    assert ("prendre", "VER") in current.covered and ("train", "NOM") in current.covered
    assert not current.known.surfaces


def test_vocabulary_answer_is_not_revealed_verbatim_by_english_translation():
    c = Candidate(
        "Je prends le train.",
        "train",
        "I take the train.",
        "train",
        "word",
        "",
        (
            {
                "surface": "prends",
                "lemma": "prendre",
                "pos": "VER",
                "features": "ind:pre:1:s",
            },
        ),
        ("ind:pre:1:s",),
        (),
    )
    t = Target("train", "NOM", "train", "vocabulary", "train", 1, 10)
    with pytest.raises(ValidationError, match="reveals the French answer"):
        validate(c, t, learned("je", "le", "prends"), dictionary())


def test_review_alternatives_must_be_concrete_cloze_substitutions():
    from chinese_frontier.french.generation import validate_review

    review = {
        "approved": True,
        "context_checks": context_checks(),
        "reason": "correct",
        "search_summary": "checked",
        "alternatives": [
            {
                "example": 0,
                "answer": "explique: indicative / subjunctive",
                "fits_context": True,
                "fits_cloze": True,
                "reason": "Context verb analysis.",
            }
        ],
    }
    with pytest.raises(ValidationError, match="concrete cloze substitution"):
        validate_review(review, candidate(), target())


def test_legacy_context_commentary_cannot_replace_checked_cloze_alternatives():
    from chinese_frontier.french.generation import validate_review

    comment = {
        "example": 0,
        "answer": "context: indicative",
        "fits_context": True,
        "fits_cloze": False,
        "reason": "Not a cloze completion.",
    }
    review = {
        "approved": True,
        "context_checks": context_checks(),
        "reason": "correct",
        "search_summary": "checked",
        "alternatives": [comment],
    }
    with pytest.raises(ValidationError, match="Missing alternatives"):
        validate_review(review, candidate(), target())
    review["alternatives"].append(
        {
            "example": 0,
            "answer": "loue",
            "fits_context": False,
            "fits_cloze": False,
            "reason": "rent is not borrow",
        }
    )
    assert validate_review(review, candidate(), target())


def context_checks(*clues):
    return [
        {
            "example": i,
            "sufficient": True,
            "clues": [clue],
            "reason": "French situational clue.",
        }
        for i, clue in enumerate(clues or ("le train",))
    ]


def test_translation_and_prefix_cannot_override_insufficient_french_context():
    from chinese_frontier.french.generation import validate_review

    c = Candidate(
        "Il explique sa méfiance.",
        "méfiance",
        "He explains his distrust.",
        "distrust",
        "stem",
        "",
        (),
        (),
        (),
        explanation="mé",
    )
    review = {
        "approved": True,
        "reason": "Translation and prefix identify the answer.",
        "search_summary": "Checked défiance.",
        "context_checks": [
            {
                "example": 0,
                "sufficient": False,
                "clues": [],
                "reason": "Explains his could concern anything.",
            }
        ],
        "alternatives": [
            {
                "example": 0,
                "answer": "défiance",
                "fits_context": True,
                "fits_cloze": False,
                "reason": "Different prefix.",
            }
        ],
    }
    assert not validate_review(review, c, target())


def test_context_evidence_cannot_quote_the_hidden_answer_or_translation():
    from chinese_frontier.french.generation import validate_review

    review = {
        "approved": True,
        "reason": "clear",
        "search_summary": "checked",
        "context_checks": context_checks("borrow"),
        "alternatives": [
            {
                "example": 0,
                "answer": "loue",
                "fits_context": False,
                "fits_cloze": True,
                "reason": "Different meaning.",
            }
        ],
    }
    with pytest.raises(ValidationError, match="visible French"):
        validate_review(review, candidate(), target())
    review["context_checks"] = context_checks("emprunte")
    with pytest.raises(ValidationError, match="visible French"):
        validate_review(review, candidate(), target())


def test_french_context_view_removes_the_whole_target_in_stem_and_contrast_modes():
    from dataclasses import asdict, replace

    from chinese_frontier.french.generation import french_contexts

    stem = replace(candidate(), mode="stem", explanation="empr")
    assert french_contexts(stem) == ["Je […] le train."]
    contrast = replace(
        candidate(),
        mode="contrast",
        contrast=asdict(candidate("loue")) | {"sentence": "Je loue le train."},
    )
    assert french_contexts(contrast) == ["Je […] le train.", "Je […] le train."]


def test_every_contrast_example_requires_its_own_french_context_check():
    from dataclasses import asdict, replace

    from chinese_frontier.french.generation import validate_review

    c = replace(candidate(), mode="contrast", contrast=asdict(candidate()))
    review = {
        "approved": True,
        "reason": "clear",
        "search_summary": "checked",
        "context_checks": context_checks(),
        "alternatives": [
            {
                "example": i,
                "answer": "loue",
                "fits_context": False,
                "fits_cloze": True,
                "reason": "Different meaning.",
            }
            for i in (0, 1)
        ],
    }
    with pytest.raises(ValidationError, match="Missing French-only"):
        validate_review(review, c, target())
    review["context_checks"] = context_checks("le train", "le train")
    review["context_checks"][1]["sufficient"] = False
    assert not validate_review(review, c, target())


def test_french_context_view_hides_capitalized_answers_without_matching_inside_words():
    from dataclasses import replace

    from chinese_frontier.french.generation import french_contexts

    c = replace(candidate(), sentence="Emprunte le train.")
    assert french_contexts(c) == ["[…] le train."]
    c = replace(candidate(), sentence="La contrainte du train.", answer="train")
    assert french_contexts(c) == ["La contrainte du […]."]


def test_repair_checkpoints_retain_unadmitted_vocabulary_and_replace_stale_duplicates():
    from dataclasses import replace

    from chinese_frontier.french.generation import Draft, merge_drafts

    queued = Draft(target(), candidate(), {})
    repair = Draft(
        Target("chaise", "NOM", "chair", "vocabulary", "chair", 1, 10),
        candidate(),
        {},
        repair_note=42,
    )
    updated = replace(repair, old_fingerprint="new fingerprint")
    assert merge_drafts([queued, repair], [updated]) == [queued, updated]
    assert merge_drafts([queued], []) == [queued]


def test_approved_french_draft_roundtrips_in_memory_without_a_disk_reload():
    from dataclasses import asdict, replace

    from chinese_frontier.french.generation import Draft, candidate_hash

    c = replace(
        candidate(),
        uses=(
            {
                "surface": "emprunte",
                "lemma": "emprunter",
                "pos": "VER",
                "features": "ind:pre:1:s",
            },
        ),
    )
    t = target()
    review = {
        "approved": True,
        "reason": "clear",
        "search_summary": "checked",
        "context_checks": context_checks(),
        "alternatives": [
            {
                "example": 0,
                "answer": "loue",
                "fits_context": False,
                "fits_cloze": True,
                "reason": "Different meaning.",
            }
        ],
    }
    draft = Draft(
        t,
        c,
        {
            "policy": POLICY,
            "target_key": t.key,
            "fingerprint": candidate_hash(c),
            "review": review,
        },
        repair_note=42,
        old_fingerprint="unchanged",
    )
    draft.verify()
    restored = Draft.read(draft.as_dict())
    restored.verify()
    assert restored == draft
    assert restored.candidate.uses == c.uses
    assert asdict(restored.target) == asdict(t)


def test_cached_french_draft_does_not_abort_a_no_capacity_scan(monkeypatch):
    from threading import Event
    from types import SimpleNamespace

    from chinese_frontier.french import runtime
    from chinese_frontier.french.generation import Draft

    controller = runtime.Controller.__new__(runtime.Controller)
    controller.valid = lambda epoch: True
    controller.state = {
        "day": 1,
        "drafts": [Draft(target(), candidate(), {}).as_dict()],
    }
    controller.busy = True
    controller.save = lambda: None
    controller.failed = lambda error, epoch: pytest.fail(str(error))
    monkeypatch.setattr(runtime, "mw", SimpleNamespace())
    current = SimpleNamespace(
        day=1, slots=0, repairs={}, fixes={}, known=SimpleNamespace(version="v1")
    )
    controller.scanned(current, {}, {}, None, Event(), 0)
    assert not controller.busy
    assert "No French admission slots" in controller.status


@pytest.mark.parametrize("field", ["uses", "grammar", "constructions"])
def test_malformed_model_annotations_remain_rejected(field):
    import json
    from dataclasses import asdict

    raw = json.loads(json.dumps(asdict(candidate())))
    raw[field] = "not an annotation array"
    with pytest.raises(ValidationError, match="invalid annotations"):
        Candidate.read(raw)


def test_context_annotation_reuses_only_proven_readings_and_leaves_claims_to_validation():
    from dataclasses import replace

    from chinese_frontier.french.generation import annotate_context

    lex = dictionary()
    lex = Lexicon(
        [f for forms in lex.forms.values() for f in forms]
        + [
            Form("pages", "page", "NOM", "f:p"),
            Form("pages", "pager", "VER", "ind:pre:2:s"),
        ],
        [],
    )
    known = learned("je", "regarde", "parle")
    known.learn("pages", lex, 1, "Deux cents pages.", form_key="pages|page|NOM|f:p")
    c = replace(candidate(), sentence="Je emprunte 200 pages.")
    fixed = annotate_context(c, known, lex)
    assert fixed.uses == (
        {"surface": "pages", "lemma": "page", "pos": "NOM", "features": "f:p"},
    )
    validate(fixed, target(), known, lex)
    wrong = replace(
        c,
        uses=(
            {
                "surface": "pages",
                "lemma": "pager",
                "pos": "VER",
                "features": "ind:pre:2:s",
            },
        ),
    )
    with pytest.raises(ValidationError, match="Unlearned context verb"):
        validate(annotate_context(wrong, known, lex), target(), known, lex)


def test_french_writer_receives_proven_usage_and_previous_lessons():
    import json
    from threading import Event

    from chinese_frontier.french.generation import generate

    known = learned("je", "le", "train", "regarde", "parle")
    known.surfaces["train"] = [
        {"card": 99, "context": "Je prends le train. Railway travel."}
    ]
    for i in range(1000):
        known.surfaces[f"irrelevant{i}"] = [
            {"card": i, "context": "Unrelated example."}
        ]
    payloads = []

    class Client:
        def check_login(self):
            pass

        def request(self, prompt, schema):
            payloads.append(json.loads(prompt[prompt.index('{"targets"') :]))
            return {"proposals": []}

    drafts, failures = generate(
        [target()],
        known,
        dictionary(),
        {},
        Event(),
        Client(),
        lessons={target().key: {"reason": "Use railway context."}},
    )
    assert not drafts
    assert len(failures) == 1
    assert max(len(p["context_evidence"]) for p in payloads) <= 160
    assert all(p["context_evidence"]["train"][0]["card"] == 99 for p in payloads)
    assert all(
        p["previous_lessons"][target().key]["reason"] == "Use railway context."
        for p in payloads
    )


def test_french_buffer_prepares_at_zero_capacity_and_stops_when_full(
    monkeypatch,
):
    from threading import Event
    from types import SimpleNamespace

    from chinese_frontier.french import runtime
    from chinese_frontier.french.generation import Draft

    scheduled = []
    monkeypatch.setattr(
        runtime,
        "mw",
        SimpleNamespace(
            taskman=SimpleNamespace(
                run_in_background=lambda work, done, **kwargs: scheduled.append(work)
            )
        ),
    )
    controller = runtime.Controller.__new__(runtime.Controller)
    controller.valid = lambda epoch: True
    controller.save = lambda: None
    controller.state = {"day": 1, "drafts": []}
    controller.folder = Path("/tmp")
    controller.busy = True
    known = learned("je")
    current = SimpleNamespace(
        day=1,
        slots=0,
        repairs={},
        fixes={},
        known=known,
        represented=set(),
        keys=set(),
        covered=set(),
        covered_forms=set(),
    )
    controller.scanned(current, {}, {"buffer_notes": 1}, dictionary(), Event(), 0)
    assert len(scheduled) == 1 and current.slots == 0
    controller.state["drafts"] = [Draft(target(), candidate(), {}).as_dict()]
    scheduled.clear()
    controller.scanned(current, {}, {"buffer_notes": 1}, dictionary(), Event(), 0)
    assert not scheduled and not controller.busy


def test_context_annotation_never_guesses_between_two_proven_readings():
    from chinese_frontier.french.generation import annotate_context

    lex = Lexicon(
        [Form("est", "être", "VER", "ind:pre:3:s"), Form("est", "est", "NOM", "m:s")],
        [],
    )
    known = Knowledge()
    known.learn("est", lex, 1, "Il est ici.")
    c = Candidate("Il est ici.", "ici", "He is here.", "here", "word", "", (), (), ())
    assert annotate_context(c, known, lex).uses == ()


def test_french_empty_proposal_reason_guides_next_retrieval_and_is_persisted():
    import json
    from threading import Event

    from chinese_frontier.french.generation import generate

    known = learned("je")
    known.surfaces.update(
        {f"a{i}": [{"card": i, "context": "ordinary"}] for i in range(400)}
    )
    known.surfaces["paiement"] = [{"card": 999, "context": "payment"}]
    payloads = []

    class Client:
        def check_login(self):
            pass

        def request(self, prompt, schema):
            payloads.append(json.loads(prompt[prompt.index('{"targets"') :]))
            return {
                "proposals": [
                    {
                        "key": target().key,
                        "candidates": [],
                        "reason": "Need payment context.",
                    }
                ]
            }

    drafts, failures = generate([target()], known, dictionary(), {}, Event(), Client())
    assert not drafts
    assert "paiement" not in payloads[0]["context_evidence"]
    assert "paiement" in payloads[1]["context_evidence"]
    assert json.loads(failures[target().key])["reason"] == "Need payment context."


def test_review_listing_the_answer_itself_is_not_a_failed_review():
    # Claude often reports the intended answer among checked alternatives.
    from chinese_frontier.french.generation import validate_review

    def alternative(answer, reason):
        return {
            "example": 0,
            "answer": answer,
            "fits_context": answer == "emprunte",
            "fits_cloze": answer == "emprunte",
            "reason": reason,
        }

    review = {
        "approved": True,
        "context_checks": context_checks(),
        "reason": "correct",
        "search_summary": "checked",
        "alternatives": [
            alternative("emprunte", "The intended answer."),
            alternative("loue", "rent is not borrow"),
        ],
    }
    assert validate_review(review, candidate(), target())
    review["alternatives"] = review["alternatives"][:1]
    with pytest.raises(ValidationError, match="Missing alternatives"):
        validate_review(review, candidate(), target())


def test_runtime_errors_record_where_they_were_raised(monkeypatch):
    from chinese_frontier.french import runtime

    monkeypatch.setattr(runtime, "tooltip", lambda *args, **kwargs: None)
    monkeypatch.setattr(runtime, "mw", None)
    controller = runtime.Controller.__new__(runtime.Controller)
    controller.valid = lambda epoch: True
    controller.save = lambda: None
    controller.state = {"day": 1}

    def explode():
        return [].items()

    try:
        explode()
    except AttributeError as exc:
        controller.failed(exc, 0)
    event = controller.state["telemetry"]["events"][-1]
    assert event["stage"] == "runtime"
    assert "explode" in event["where"]
    assert "test_french_frontier.py" in event["where"]


METADATA = {"Source", "Dependencies", "Disambiguation"}


def field_flags(model):
    return {
        f["name"]: (f["excludeFromSearch"], f["collapsed"], f.get("readOnly", False))
        for f in model["flds"]
    }


def test_new_model_hides_metadata_fields(collection):
    from chinese_frontier.french.collection import ensure_model

    flags = field_flags(ensure_model(collection))
    assert flags == {name: (name in METADATA,) * 3 for name in flags}


def test_existing_model_gets_metadata_flags_once(collection):
    from chinese_frontier.french.collection import ensure_model

    model = ensure_model(collection)
    for f in model["flds"]:
        f["excludeFromSearch"] = f["collapsed"] = f["readOnly"] = False
    collection.models.update_dict(model)
    upgraded = ensure_model(collection)
    flags = field_flags(upgraded)
    assert flags == {name: (name in METADATA,) * 3 for name in flags}
    stored = collection.models.get(upgraded["id"])
    assert field_flags(stored) == flags
    before = (stored["mod"], stored["flds"])
    again = ensure_model(collection)
    assert (again["mod"], again["flds"]) == before


def test_self_listed_answer_is_not_a_fitting_alternative_on_retry():
    import json
    from dataclasses import asdict
    from threading import Event

    from chinese_frontier.french.generation import candidate_hash, generate

    c, t = candidate(), target()
    decisions = []

    class Client:
        def check_login(self):
            pass

        def request(self, prompt, schema):
            if "proposals" in json.dumps(schema):
                return json.loads(
                    json.dumps(
                        {"proposals": [{"key": t.key, "candidates": [asdict(c)]}]}
                    )
                )
            checks = context_checks()
            checks[0]["sufficient"] = False
            return {
                "reviews": [
                    {
                        "key": t.key,
                        "fingerprint": candidate_hash(c),
                        "approved": False,
                        "context_checks": checks,
                        "reason": "context too thin",
                        "search_summary": "checked",
                        "alternatives": [
                            {
                                "example": 0,
                                "answer": c.answer,
                                "fits_context": True,
                                "fits_cloze": True,
                                "reason": "The intended answer.",
                            },
                            {
                                "example": 0,
                                "answer": "loue",
                                "fits_context": False,
                                "fits_cloze": False,
                                "reason": "rent is not borrow",
                            },
                        ],
                    }
                ]
            }

    generate(
        [t],
        learned("je", "le", "train", "regarde", "parle"),
        dictionary(),
        {},
        Event(),
        Client(),
        observe=decisions.append,
    )
    assert not any("fitting alternative" in d.get("reason", "") for d in decisions)
    assert [d["stage"] for d in decisions].count("audit") == 3


def test_unreachable_dictionary_falls_back_to_cached_senses(tmp_path):
    from threading import Event

    from chinese_frontier.french.generation import choose_targets
    from chinese_frontier.french.lexicon import Entry

    entries = [Entry(w, "NOM", 1, 10) for w in ("enjeu", "atout", "rouage")]
    lex = Lexicon([], entries)
    looked_up = []

    def definitions(entry, folder):
        looked_up.append(entry.lemma)
        if entry.lemma != "rouage":
            raise OSError("Connection reset by peer")
        return [{"sense": "cog", "definition": "cog"}]

    lex.definitions = definitions
    lex.has_definitions = lambda entry, folder: entry.lemma == "rouage"
    selected = choose_targets(
        lex, Knowledge(), set(), set(), tmp_path, 1, set(), Event()
    )
    assert [t.lemma for t in selected] == ["rouage"]
    # After one failure, uncached senses are not fetched again this batch.
    assert len(looked_up) == 2 and "rouage" in looked_up


def test_unreachable_dictionary_reports_when_nothing_is_cached(tmp_path):
    from threading import Event

    from chinese_frontier.french.generation import choose_targets
    from chinese_frontier.french.lexicon import Entry

    lex = Lexicon([], [Entry("enjeu", "NOM", 1, 10)])

    def definitions(entry, folder):
        raise OSError("Connection reset by peer")

    lex.definitions = definitions
    lex.has_definitions = lambda entry, folder: False
    with pytest.raises(OSError, match="Connection reset"):
        choose_targets(lex, Knowledge(), set(), set(), tmp_path, 1, set(), Event())


def test_corrupt_sense_cache_is_not_mistaken_for_an_outage(tmp_path):
    from threading import Event

    from chinese_frontier.french.generation import choose_targets
    from chinese_frontier.french.lexicon import Entry

    lex = Lexicon([], [Entry(w, "NOM", 1, 10) for w in ("enjeu", "rouage")])

    def definitions(entry, folder):
        if entry.lemma == "enjeu":
            raise ValueError("Expecting value: line 1 column 1")
        return [{"sense": "cog", "definition": "cog"}]

    lex.definitions = definitions
    lex.has_definitions = lambda entry, folder: True
    with pytest.raises(ValueError, match="Expecting value"):
        choose_targets(lex, Knowledge(), set(), set(), tmp_path, 1, set(), Event())


def test_rejected_conjugation_review_can_be_retried(monkeypatch):
    # The audit loop once rebound generate's `records` to an evidence list,
    # so the next attempt crashed: "'list' object has no attribute 'items'".
    import json
    from dataclasses import asdict
    from threading import Event
    from types import SimpleNamespace

    from chinese_frontier.french import generation

    c = candidate()
    t = Target(
        "prendre",
        "VER",
        "established",
        "conjugation",
        "take",
        1,
        10,
        "prenions|prendre|VER|ind:imp:1:p",
    )
    known = learned("je", "le", "train", "prends")
    assert generation.verb_evidence(t, known, dictionary())
    monkeypatch.setattr(generation, "annotate_context", lambda c, known, lex: c)
    monkeypatch.setattr(
        generation,
        "validate",
        lambda c, t, known, lex: SimpleNamespace(
            dependencies=(), text=c.sentence, translation=c.translation
        ),
    )
    phases = []

    class Client:
        def check_login(self):
            pass

        def request(self, prompt, schema):
            writer = "proposals" in json.dumps(schema)
            phases.append("writer" if writer else "review")
            if writer:
                return json.loads(
                    json.dumps(
                        {"proposals": [{"key": t.key, "candidates": [asdict(c)]}]}
                    )
                )
            return {
                "reviews": [
                    {
                        "key": t.key,
                        "fingerprint": generation.candidate_hash(c),
                        "approved": False,
                        "context_checks": context_checks(),
                        "reason": "too generic",
                        "search_summary": "checked",
                        "alternatives": [
                            {
                                "example": 0,
                                "answer": "loue",
                                "fits_context": False,
                                "fits_cloze": False,
                                "reason": "different meaning",
                            }
                        ],
                    }
                ]
            }

    drafts, failures = generation.generate(
        [t], known, dictionary(), {}, Event(), Client()
    )
    assert not drafts and t.key in failures
    assert phases == ["writer", "review"] * 3


def lexique(*rows, graded=()):
    header = "1_Mot\t3_Phono_IPA\t4_Lemme\t5_Cgram\t7_Genre\t8_Nombre\t9_InfoVER\t10_FreqMot\t12_FreqLemme"
    padding = [f"mot{i}\t\tmot{i}\tNOM\tm\ts\t\t1\t1" for i in range(10000)]
    levels = "word\ttag\n" + "\n".join(
        list(graded) + [f"mot{i}\tN" for i in range(1000)]
    )
    return Lexicon.parse("\n".join([header, *rows, *padding]), levels, "")


def test_lexique_closed_class_subtypes_are_kept_by_their_prefix():
    lex = lexique(
        "le\tl@\tle\tART:def\tm\ts\t\t14000\t38000",
        "je\tʒ@\tje\tPRO:per\t\ts\t\t25000\t25000",
        "lui\tlɥi\tlui\tPRO:per\tm\ts\t\t4000\t4000",
        "son\tsɔ̃\tson\tADJ:pos\tm\ts\t\t3000\t3000",
        "a\ta\tavoir\tAUX\t\t\tind:pre:3s\t9000\t18000",
    )
    assert [(f.lemma, f.pos, f.features) for f in lex.analyses("le")] == [
        ("le", "ART", "m:s")
    ]
    assert [(f.pos, f.features) for f in lex.analyses("je")] == [("PRO", "s")]
    assert [f.pos for f in lex.analyses("lui")] == ["PRO"]
    assert [f.pos for f in lex.analyses("son")] == ["ADJ"]
    assert {f.pos for f in lex.analyses("a")} == {"VER"}


def test_pronoun_and_determiner_annotations_validate_as_context():
    from dataclasses import replace

    parsed = lexique(
        "je\tʒ@\tje\tPRO:per\t\ts\t\t25000\t25000",
        "lui\tlɥi\tlui\tPRO:per\tm\ts\t\t4000\t4000",
        "son\tsɔ̃\tson\tADJ:pos\tm\ts\t\t3000\t3000",
    )
    lex = Lexicon(
        [f for forms in dictionary().forms.values() for f in forms if f.pos == "VER"]
        + [f for word in ("je", "lui", "son") for f in parsed.analyses(word)]
        + [Form("train", "train", "NOM", "m:s")],
        [],
    )
    known = Knowledge()
    for word in ("je", "lui", "son", "train", "regarde", "parle"):
        known.learn(word, lex, 1, word)
    c = replace(
        candidate(),
        sentence="Je lui emprunte son train.",
        uses=(
            {"surface": "son", "lemma": "son", "pos": "ADJ", "features": "m:s"},
            {"surface": "je", "lemma": "je", "pos": "PRO", "features": ""},
            {"surface": "lui", "lemma": "lui", "pos": "PRO", "features": ""},
        ),
    )
    assert validate(c, target(), known, lex).dependencies == (
        "je",
        "lui",
        "son",
        "train",
    )


def test_articles_and_pronouns_never_become_vocabulary_targets(tmp_path):
    from threading import Event

    from chinese_frontier.french.generation import choose_targets
    from chinese_frontier.french.lexicon import Entry

    lex = Lexicon(
        [],
        [
            Entry("le", "ART", 1, 38000),
            Entry("il", "PRO", 1, 30000),
            Entry("enjeu", "NOM", 1, 10),
        ],
    )
    lex.definitions = lambda entry, folder: [
        {"sense": entry.lemma, "definition": "sense"}
    ]
    selected = choose_targets(
        lex, Knowledge(), set(), set(), tmp_path, 2, set(), Event()
    )
    assert [t.lemma for t in selected] == ["enjeu"]


def test_lexicon_cache_without_closed_class_words_is_rebuilt(tmp_path, monkeypatch):
    import json

    from chinese_frontier.french import lexicon

    forms = [{"surface": f"m{i}", "lemma": f"m{i}", "pos": "NOM"} for i in range(10000)]
    (tmp_path / "lexicon-v3.json").write_text(
        json.dumps({"version": 3, "forms": forms, "entries": []})
    )

    def offline(url, maximum=0):
        raise OSError("offline")

    monkeypatch.setattr(lexicon, "fetch", offline)
    with pytest.raises(OSError, match="offline"):
        Lexicon.load(tmp_path)
    (tmp_path / "lexicon-v4.json").write_text(
        json.dumps({"version": 4, "forms": forms, "entries": []})
    )
    assert Lexicon.load(tmp_path).analyses("m1")


def test_french_writer_sees_every_established_surface():
    import json
    from threading import Event

    from chinese_frontier.french.generation import generate

    known = learned("je", "le", "train", "regarde", "parle")
    for i in range(1000):
        known.surfaces[f"irrelevant{i}"] = [
            {"card": i, "context": "Unrelated example."}
        ]
    payloads = []

    class Client:
        def check_login(self):
            pass

        def request(self, prompt, schema):
            payloads.append(json.loads(prompt[prompt.index('{"targets"') :]))
            return {"proposals": []}

    generate([target()], known, dictionary(), {}, Event(), Client())
    for payload in payloads:
        assert payload["knowledge"]["established_context"] == sorted(known.surfaces)
        assert "irrelevant999" not in payload["context_evidence"]


def test_elided_clitic_depends_on_its_established_full_form():
    from dataclasses import replace

    known = learned("je", "le", "autre", "train", "regarde", "parle")
    c = replace(candidate(), sentence="Je emprunte l’autre train.")
    valid = validate(c, target(), known, dictionary())
    assert valid.dependencies == ("je", "le", "autre", "train")
    annotated = replace(
        c, uses=({"surface": "l'", "lemma": "le", "pos": "ART", "features": ""},)
    )
    assert validate(annotated, target(), known, dictionary()).dependencies == (
        valid.dependencies
    )
    with pytest.raises(ValidationError, match="Unlearned context: l'"):
        validate(
            c,
            target(),
            learned("je", "autre", "train", "regarde", "parle"),
            dictionary(),
        )


def dawn():
    lex = Lexicon(
        [
            Form("le", "le", "ART"),
            Form("train", "train", "NOM"),
            Form("aube", "aube", "NOM"),
        ],
        [],
    )
    known = Knowledge()
    for surface in ("le", "train", "de"):
        known.learn(surface, lex, 1, surface)
    c = Candidate(
        "Le train de l’aube.", "aube", "The dawn train.", "", "word", "", (), (), ()
    )
    return (
        c,
        Target("aube", "NOM", "dawn", "vocabulary", "dictionary", 1, 10),
        known,
        lex,
    )


def test_answer_after_an_elided_clitic_is_clozed_as_the_whole_word():
    c, t, known, lex = dawn()
    valid = validate(c, t, known, lex)
    assert valid.text == "Le train de l’{{c1::aube}}."
    assert valid.dependencies == ("le", "train", "de")


def test_elided_answer_occurring_twice_is_rejected():
    from dataclasses import replace

    c, t, known, lex = dawn()
    with pytest.raises(ValidationError, match="exactly once"):
        validate(replace(c, sentence="L’aube de l'aube."), t, known, lex)


def test_french_context_view_hides_an_answer_after_an_elided_clitic_only():
    from dataclasses import replace

    from chinese_frontier.french.generation import french_contexts

    c, *_ = dawn()
    assert french_contexts(c) == ["Le train de l’[…]."]
    c = replace(c, sentence="Aujourd'hui le train.", answer="hui")
    assert french_contexts(c) == ["Aujourd'hui le train."]


def clue_review(*clues):
    return {
        "approved": True,
        "reason": "clear",
        "search_summary": "checked",
        "context_checks": [
            {
                "example": 0,
                "sufficient": True,
                "clues": list(clues),
                "reason": "French situational clue.",
            }
        ],
        "alternatives": [
            {
                "example": 0,
                "answer": "loue",
                "fits_context": False,
                "fits_cloze": False,
                "reason": "Different meaning.",
            }
        ],
    }


@pytest.mark.parametrize(
    "clues",
    [
        ["dans son esprit"],
        ["Dans son esprit"],
        ["train d'Anne"],
        ["ne … pas encore"],
        ["ne...pas encore"],
        ["dans  son esprit"],
        ["« dans son esprit »"],
        ["“Dans son esprit,”"],
        ["dans son esprit", "a hallucinated clue"],
    ],
)
def test_audit_clues_are_matched_as_visible_french_text(clues):
    from dataclasses import replace

    from chinese_frontier.french.generation import validate_review

    c = replace(
        candidate(),
        sentence="Dans son esprit, je ne emprunte pas encore le train d’Anne.",
    )
    assert validate_review(clue_review(*clues), c, target())


@pytest.mark.parametrize(
    "clues",
    [
        ["je […] pas"],
        ["a hallucinated clue"],
        ["ne … hallucinated"],
        ["« »"],
        ["ne [ … ] pas"],
        ["sprit"],
        ["n esprit"],
    ],
)
def test_sufficient_check_still_needs_a_genuinely_visible_clue(clues):
    from dataclasses import replace

    from chinese_frontier.french.generation import validate_review

    c = replace(
        candidate(),
        sentence="Dans son esprit, je ne emprunte pas encore le train d’Anne.",
    )
    with pytest.raises(ValidationError, match="visible French"):
        validate_review(clue_review(*clues), c, target())


def sense_lexicon(*lemmas):
    from chinese_frontier.french.lexicon import Entry

    lex = Lexicon([], [Entry(lemma, "ADJ", 1, 10) for lemma in lemmas])
    lex.definitions = lambda entry, folder: [
        {"sense": f"{entry.lemma}-{i}", "definition": f"Sense {i}."}
        for i in range(1, 7)
    ]
    return lex


def test_ranker_chooses_among_the_senses_of_each_lemma(tmp_path):
    from threading import Event

    from chinese_frontier.french.generation import choose_targets

    pools = []

    def ranker(pool, count):
        pools.append(pool)
        return [t for t in pool if t.sense == "crucial-2"]

    lex = sense_lexicon("crucial")
    args = (lex, Knowledge(), set(), set(), tmp_path, 1, set(), Event())
    assert [t.sense for t in choose_targets(*args, ranker=ranker)] == ["crucial-2"]
    # Bounded to four senses per lemma.
    assert [t.sense for t in pools[0]] == [f"crucial-{i}" for i in range(1, 5)]
    assert [t.sense for t in choose_targets(*args)] == ["crucial-1"]


def test_sense_pool_is_bounded_by_lemmas_not_senses(tmp_path):
    from threading import Event

    from chinese_frontier.french.generation import choose_targets

    pools = []
    lex = sense_lexicon(*(f"mot{i}" for i in range(10)))
    choose_targets(
        lex,
        Knowledge(),
        set(),
        set(),
        tmp_path,
        1,
        {Target("mot0", "ADJ", "mot0-1", "vocabulary", "Sense 1.", 1, 10).key},
        Event(),
        ranker=lambda pool, count: pools.append(pool) or pool[:1],
    )
    assert {t.lemma for t in pools[0]} == {"mot0", "mot1", "mot2"}
    assert "mot0-1" not in {t.sense for t in pools[0]}


def test_target_ranker_selects_at_most_one_sense_per_lemma():
    from threading import Event

    from chinese_frontier.french.generation import rank_targets

    first, second = (
        Target("crucial", "ADJ", f"crucial-{i}", "vocabulary", "sense", 4, 10)
        for i in (1, 2)
    )

    class Client:
        def check_login(self):
            pass

        def request(self, prompt, schema):
            assert "at most one sense per lemma" in prompt
            return {
                "selected": [
                    {"key": second.key, "reason": "Current sense."},
                    {"key": first.key, "reason": "Also useful."},
                ]
            }

    assert rank_targets(
        [first, second], 2, learned(), dictionary(), {}, Event(), Client()
    ) == [second]


def homograph_lexicon(*forms):
    return Lexicon(
        [f for forms in dictionary().forms.values() for f in forms] + list(forms), []
    )


def test_dominant_non_verb_reading_is_annotated_as_a_non_verb():
    from dataclasses import replace

    from chinese_frontier.french.generation import annotate_context

    lex = homograph_lexicon(
        Form("plus", "plus", "ADV", frequency=3746),
        Form("plus", "plaire", "VER", "par:pas:m:p", frequency=3.6),
    )
    known = learned("je", "le", "train", "regarde", "parle")
    known.learn("plus", lex, 1, "Je ne regarde plus.")
    c = replace(candidate(), sentence="Je emprunte plus le train.")
    with pytest.raises(ValidationError, match="Missing context verb analysis: plus"):
        validate(c, target(), known, lex)
    fixed = annotate_context(c, known, lex)
    assert fixed.uses == (
        {"surface": "plus", "lemma": "plus", "pos": "ADV", "features": ""},
    )
    assert "plus" in validate(fixed, target(), known, lex).dependencies


def test_noun_answer_does_not_waive_a_verb_analysis_for_its_homograph():
    from dataclasses import replace

    from chinese_frontier.french.generation import annotate_context

    noun = Form("porte", "porte", "NOM", "f:s")
    lex = homograph_lexicon(noun, Form("porte", "porter", "VER", "ind:pre:3:s"))
    known = learned("je", "le", "train", "regarde", "parle")
    known.learn("porte", lex, 1, "Ferme la porte.", form_key=noun.key)
    c = replace(candidate(), sentence="Je emprunte le train porte.")
    with pytest.raises(ValidationError, match="Missing context verb analysis: porte"):
        validate(c, target(), known, lex)
    fixed = annotate_context(c, known, lex)
    assert fixed.uses == (
        {"surface": "porte", "lemma": "porte", "pos": "NOM", "features": "f:s"},
    )
    assert "porte" in validate(fixed, target(), known, lex).dependencies


def test_dominant_verb_reading_still_needs_a_verb_analysis():
    from dataclasses import replace

    lex = homograph_lexicon(
        Form("est", "être", "VER", "ind:pre:3:s", frequency=1000),
        Form("est", "est", "NOM", "m:s", frequency=10),
    )
    known = learned("je", "le", "train", "regarde", "parle")
    known.learn("est", lex, 1, "Il est ici.")
    c = replace(candidate(), sentence="Je emprunte le train est.")
    with pytest.raises(ValidationError, match="Missing context verb analysis: est"):
        validate(c, target(), known, lex)


def test_context_annotation_keeps_an_established_noun_out_of_a_verb_reading():
    from dataclasses import replace

    from chinese_frontier.french.generation import annotate_context

    noun = Form("bois", "bois", "NOM", "m", frequency=75)
    verb = Form("bois", "boire", "VER", "ind:pre:1:s", frequency=10)
    lex = homograph_lexicon(noun, verb)
    known = learned("je", "le", "train", "en", "regarde", "parle")
    known.surfaces["bois"] = [{"card": 1, "context": "Je bois du thé."}]
    known.forms.add(verb.key)
    c = replace(candidate(), sentence="Je emprunte le train en bois.")
    assert annotate_context(c, known, lex).uses == (
        {"surface": "bois", "lemma": "boire", "pos": "VER", "features": "ind:pre:1:s"},
    )
    known.meanings.add(("bois", "NOM"))
    assert annotate_context(c, known, lex).uses == (
        {"surface": "bois", "lemma": "bois", "pos": "NOM", "features": "m"},
    )
    validate(annotate_context(c, known, lex), target(), known, lex)


def test_established_syncretic_surface_is_recognised_in_context():
    import json
    from dataclasses import replace
    from threading import Event

    from chinese_frontier.french.generation import generate

    first = Form("fais", "faire", "VER", "ind:pre:1:s")
    lex = homograph_lexicon(first, Form("fais", "faire", "VER", "ind:pre:2:s"))
    known = learned("je", "le", "train", "et", "regarde", "parle")
    known.learn("fais", lex, 1, "Je fais mes devoirs.")
    assert ("faire", "VER") in known.meanings and not known.licenses(first, lex)
    c = replace(
        candidate(),
        sentence="Je fais et je emprunte le train.",
        uses=(
            {
                "surface": "fais",
                "lemma": "faire",
                "pos": "VER",
                "features": "ind:pre:1:s",
            },
        ),
    )
    assert "fais" in validate(c, target(), known, lex).dependencies
    payloads = []

    class Client:
        def check_login(self):
            pass

        def request(self, prompt, schema):
            payloads.append(json.loads(prompt[prompt.index('{"targets"') :]))
            return {"proposals": []}

    generate([target()], known, lex, {}, Event(), Client())
    assert first.features in payloads[0]["context_analyses"]["fais"]["faire|VER"]


def test_conjugation_audit_judges_the_form_not_the_given_verb():
    from chinese_frontier.french.generation import AUDIT_INSTRUCTIONS

    rule = next(
        line for line in AUDIT_INSTRUCTIONS.splitlines() if '"conjugation"' in line
    )
    assert "infinitive cue as given" in rule
    assert "mood, tense and person" in rule


@pytest.mark.parametrize(
    "surface,noun,verb",
    [
        (
            "été",
            Form("été", "été", "NOM", "m:s"),
            Form("été", "être", "VER", "par:pas:m:s"),
        ),
        (
            "bois",
            Form("bois", "bois", "NOM", "m"),
            Form("bois", "boire", "VER", "ind:pre:1:s"),
        ),
    ],
)
def test_noun_answer_is_not_recognised_as_its_verb_homograph(surface, noun, verb):
    from dataclasses import replace

    lex = homograph_lexicon(noun, verb, Form("est", "être", "VER", "ind:pre:3:s"))
    known = learned("je", "le", "train", "regarde", "parle")
    known.learn(surface, lex, 1, "L'été.", form_key=noun.key)
    known.meanings.add((verb.lemma, "VER"))
    assert not known.recognizes(verb, lex)
    c = replace(
        candidate(),
        sentence=f"Je emprunte le train {surface}.",
        uses=(
            {
                "surface": surface,
                "lemma": verb.lemma,
                "pos": "VER",
                "features": verb.features,
            },
        ),
    )
    with pytest.raises(ValidationError, match="Unlearned context verb form"):
        validate(c, target(), known, lex)


def test_syncretic_verb_answers_are_recognised():
    lex = homograph_lexicon(
        Form("dit", "dire", "VER", "ind:pre:3:s"),
        Form("dit", "dire", "VER", "par:pas:m:s"),
    )
    known = Knowledge()
    known.learn("dit", lex, 1, "Il dit non.")
    assert all(known.recognizes(f, lex) for f in lex.analyses("dit"))


def test_elided_s_reads_as_si_only_before_il():
    from dataclasses import replace

    known = learned("je", "le", "train", "regarde", "parle", "si", "il", "pleut")
    known.learn("ouvre", dictionary(), 1, "ouvre")
    c = replace(candidate(), sentence="Je emprunte le train s'il pleut.")
    assert "si" in validate(c, target(), known, dictionary()).dependencies
    c = replace(candidate(), sentence="Je emprunte le train qui s'ouvre.")
    known.learn("qui", dictionary(), 1, "qui")
    with pytest.raises(ValidationError, match="Unlearned context: s'"):
        validate(c, target(), known, dictionary())


def test_writer_gets_analyses_for_every_established_verb_surface():
    import json
    from threading import Event

    from chinese_frontier.french.generation import generate

    first = Form("fais", "faire", "VER", "ind:pre:1:s")
    lex = homograph_lexicon(first, Form("fais", "faire", "VER", "ind:pre:2:s"))
    known = learned("je", "le", "train", "regarde", "parle")
    for i in range(1000):
        known.surfaces[f"irrelevant{i}"] = [
            {"card": i, "context": "Unrelated example."}
        ]
    known.learn("fais", lex, 1, "Zzz.")
    payloads = []

    class Client:
        def check_login(self):
            pass

        def request(self, prompt, schema):
            payloads.append(json.loads(prompt[prompt.index('{"targets"') :]))
            return {"proposals": []}

    generate([target()], known, lex, {}, Event(), Client())
    assert "fais" not in payloads[0]["context_evidence"]
    assert first.features in payloads[0]["context_analyses"]["fais"]["faire|VER"]


def aller():
    persons = ["1:s", "2:s", "3:s", "1:p", "2:p", "3:p"]
    sub = ["aille", "ailles", "aille", "allions", "alliez", "aillent"]
    ind = ["vais", "vas", "va", "allons", "allez", "vont"]
    paradigm = {"par:pas:m:s": ["allé"]}
    for tense, forms in (("sub:pre", sub), ("ind:pre", ind)):
        for person, surface in zip(persons, forms, strict=True):
            paradigm[tense + ":" + person] = [surface]
    return Lexicon([], [], {"aller": paradigm})


def test_paradigms_come_from_lefff_and_are_cached(tmp_path, monkeypatch):
    from chinese_frontier.french import lexicon as module

    lex = Lexicon(
        [
            Form("aille", "aller", "VER", "sub:pre:3:s"),
            Form("sont", "être", "VER", "ind:pre:3:p"),
        ],
        [],
    )
    mlex = (
        "aille\tv\taller\tS13s\nallions\tv\taller\tS1p\n"
        "sont\tv\têtre\tP3p\nst\tv\têtre\tP3p\nfoo\tv\tfaux\tS3s\n"
    )
    paradigms = module.load_paradigms(tmp_path, lex, mlex)
    assert paradigms == {
        "aller": {
            "sub:pre:1:s": ["aille"],
            "sub:pre:3:s": ["aille"],
            "sub:pre:1:p": ["allions"],
        },
        "être": {"ind:pre:3:p": ["sont"]},
    }
    monkeypatch.setattr(module, "fetch", lambda url: pytest.fail("refetched"))
    assert module.load_paradigms(tmp_path, lex) == paradigms


def test_conjugation_tables_show_tested_tense_and_present_indicative():
    from chinese_frontier.french.collection import conjugation_tables

    tables = conjugation_tables(aller(), "aille|aller|VER|sub:pre:3:s")
    assert tables.index("SUBJONCTIF") < tables.index("INDICATIF")
    assert "<i>que&nbsp;j&#x27;</i><i>aille</i>" in tables
    assert (
        '<i>qu&#x27;il/elle&nbsp;</i><i><font color="#ff0000">aille</font></i>'
        in tables
    )
    assert "<i>qu&#x27;ils/elles&nbsp;</i><i>aillent</i>" in tables
    assert "<i>je&nbsp;</i><i>vais</i>" in tables
    assert tables.count("#ff0000") == 1
    present = conjugation_tables(aller(), "vont|aller|VER|ind:pre:3:p")
    assert present.count("INDICATIF") == 1 and "SUBJONCTIF" not in present
    assert (
        conjugation_tables(aller(), "allé|aller|VER|par:pas:m:s").count("INDICATIF")
        == 1
    )


def test_existing_conjugation_notes_gain_tables_without_regeneration(collection):
    import html
    import json

    from chinese_frontier.french.collection import (
        SETTINGS,
        admit,
        presentation_hash,
        refresh_conjugation_tables,
        snapshot,
    )
    from chinese_frontier.french.generation import Draft, candidate_hash

    settings = {"enabled": True, "deck_id": 1}
    collection.set_config(SETTINGS, settings)
    for word in ("je", "le", "train", "regarde", "parle"):
        add_cloze(collection, "{{c1::" + word + "}}", learned=True)
    c, t = candidate(), target()
    review = {
        "approved": True,
        "context_checks": context_checks(),
        "reason": "clear",
        "search_summary": "Checked rent",
        "alternatives": [
            {
                "example": 0,
                "answer": "loue",
                "fits_context": False,
                "fits_cloze": True,
                "reason": "rent differs",
            }
        ],
    }
    d = Draft(
        t,
        c,
        {
            "policy": POLICY,
            "target_key": t.key,
            "fingerprint": candidate_hash(c),
            "review": review,
        },
    )
    nid = admit(collection, settings, {}, [d], dictionary()).admitted[0]
    # Reshape the note into a legacy conjugation note with a consistent hash.
    note = collection.get_note(nid)
    metadata = json.loads(html.unescape(note["Source"]))
    metadata["target"]["kind"] = "conjugation"
    metadata["form_key"] = "aille|aller|VER|sub:pre:3:s"
    metadata["policy"] = POLICY - 1  # outdated notes still get tables
    note["CardKind"] = "Conjugation"
    metadata["presentation_hash"] = presentation_hash(
        {name: note[name] for name in note.keys()}
    )
    note["Source"] = html.escape(json.dumps(metadata, ensure_ascii=False))
    collection.update_note(note)
    cards = collection.db.all("select * from cards where nid=?", nid)

    refresh_conjugation_tables(collection, aller())
    note = collection.get_note(nid)
    assert note["Extra"].startswith(html.escape(c.explanation))
    assert '<font color="#ff0000">aille</font>' in note["Extra"]
    assert collection.db.all("select * from cards where nid=?", nid) == cards
    # Still queued for regeneration because of its policy, not because of tables.
    assert json.loads(html.unescape(note["Source"]))["policy"] == POLICY - 1
    assert len(snapshot(collection, settings, {}, dictionary()).repairs) == 1
    mod = note.mod
    refresh_conjugation_tables(collection, aller())
    assert collection.get_note(nid).mod == mod


def test_partial_word_conjugation_cards_also_get_tables():
    from chinese_frontier.french.collection import extra_field

    extra = extra_field(
        "x", "conjugation", "aille|aller|VER|sub:pre:3:s", "stem", aller()
    )
    assert extra.startswith("Recall the missing part")
    assert '<font color="#ff0000">aille</font>' in extra
    assert "SUBJONCTIF" not in extra_field(
        "x", "vocabulary", "aille|aller|VER|sub:pre:3:s", "stem", aller()
    )


def test_backfill_without_paradigms_keeps_existing_tables(collection, monkeypatch):
    from chinese_frontier.french import collection as module

    note = collection.new_note(module.ensure_model(collection))
    note["Text"] = "{{c1::aille}}"
    collection.add_note(note, 1)
    monkeypatch.setattr(
        module.Collection, "get_note", lambda *a: pytest.fail("scanned notes")
    )
    module.refresh_conjugation_tables(collection, Lexicon([], []))


def test_backfill_skips_notes_with_a_queued_regeneration(collection, monkeypatch):
    from chinese_frontier.french import collection as module

    note = collection.new_note(module.ensure_model(collection))
    note["Text"] = "{{c1::aille}}"
    collection.add_note(note, 1)
    monkeypatch.setattr(
        module.Collection, "get_note", lambda *a: pytest.fail("touched queued note")
    )
    module.refresh_conjugation_tables(collection, aller(), skip={note.id})


def test_corrupt_paradigm_cache_does_not_block_loading(tmp_path):
    import json

    forms = [{"surface": f"m{i}", "lemma": f"m{i}", "pos": "NOM"} for i in range(10000)]
    (tmp_path / "lexicon-v4.json").write_text(
        json.dumps({"version": 4, "forms": forms, "entries": []})
    )
    (tmp_path / "paradigms-v1.json").write_text(json.dumps({"version": 1}))
    assert Lexicon.load(tmp_path).paradigms == {}


def admitted_french_note(collection, c):
    from chinese_frontier.french.collection import SETTINGS, admit
    from chinese_frontier.french.generation import Draft, candidate_hash

    settings = {"enabled": True, "deck_id": 1}
    collection.set_config(SETTINGS, settings)
    for word in ("je", "le", "train", "regarde", "parle"):
        add_cloze(collection, "{{c1::" + word + "}}", learned=True)
    t = target()
    review = {
        "approved": True,
        "context_checks": context_checks(),
        "reason": "clear",
        "search_summary": "Checked rent",
        "alternatives": [
            {
                "example": 0,
                "answer": "loue",
                "fits_context": False,
                "fits_cloze": c.mode == "word",
                "reason": "rent differs",
            }
        ],
    }
    audit = {
        "policy": POLICY,
        "target_key": t.key,
        "fingerprint": candidate_hash(c),
        "review": review,
    }
    result = admit(collection, settings, {}, [Draft(t, c, audit)], dictionary())
    return settings, collection.get_note(result.admitted[0])


def test_stem_cue_card_is_not_labelled_disambiguation(collection):
    from dataclasses import replace

    _settings, note = admitted_french_note(
        collection, replace(candidate(), mode="stem", explanation="empr")
    )
    assert note["CardKind"] == "" and "disambiguation" not in note.tags
    assert "Disambiguation" not in note.cards()[0].question()


def test_existing_stem_cards_lose_the_label_without_regeneration(collection):
    import html
    import json
    from dataclasses import replace

    from chinese_frontier.french.collection import (
        drop_cue_labels,
        presentation_hash,
        snapshot,
    )

    settings, note = admitted_french_note(
        collection, replace(candidate(), mode="stem", explanation="empr")
    )
    # Reshape into a stem note admitted before cue cards stopped being labelled.
    note["CardKind"] = "Disambiguation"
    note.tags.append("disambiguation")
    metadata = json.loads(html.unescape(note["Source"]))
    metadata["presentation_hash"] = presentation_hash(
        {name: note[name] for name in note.keys()}
    )
    note["Source"] = html.escape(json.dumps(metadata, ensure_ascii=False))
    collection.update_note(note)
    cards = collection.db.all("select * from cards where nid=?", note.id)

    drop_cue_labels(collection, {note.id})
    assert collection.get_note(note.id)["CardKind"] == "Disambiguation"
    drop_cue_labels(collection)
    after = collection.get_note(note.id)
    assert after["CardKind"] == "" and "disambiguation" not in after.tags
    assert collection.db.all("select * from cards where nid=?", note.id) == cards
    # The relabel is not mistaken for a hand edit that needs regeneration.
    assert not snapshot(collection, settings, {}, dictionary()).repairs
    mod = after.mod
    drop_cue_labels(collection)
    assert collection.get_note(note.id).mod == mod


def test_stale_labels_are_cleared_from_any_non_contrast_note(collection):
    import html
    import json

    from chinese_frontier.french.collection import drop_cue_labels, presentation_hash

    _settings, note = admitted_french_note(collection, candidate())
    note.tags.append("disambiguation")
    collection.update_note(note)
    drop_cue_labels(collection)
    assert "disambiguation" not in collection.get_note(note.id).tags

    # A label the user typed on a stem card is theirs, not a migration leftover.
    metadata = json.loads(html.unescape(note["Source"]))
    metadata["mode"] = "stem"
    note = collection.get_note(note.id)
    note["CardKind"] = "Mine"
    metadata["presentation_hash"] = presentation_hash(
        {name: note[name] for name in note.keys()}
    )
    note["Source"] = html.escape(json.dumps(metadata, ensure_ascii=False))
    collection.update_note(note)
    drop_cue_labels(collection)
    assert collection.get_note(note.id)["CardKind"] == "Mine"


def test_repair_drops_a_stale_disambiguation_tag(collection):
    from dataclasses import replace

    from chinese_frontier.french.collection import admit, request_repair, snapshot
    from chinese_frontier.french.generation import Draft, candidate_hash

    settings, note = admitted_french_note(
        collection, replace(candidate(), mode="stem", explanation="empr")
    )
    note.tags.append("disambiguation")
    collection.update_note(note)
    request_repair(collection, note.id)
    repair = snapshot(collection, settings, {}, dictionary()).repairs
    ((key, (nid, fingerprint, t)),) = repair.items()
    c = candidate()
    audit = {
        "policy": POLICY,
        "target_key": t.key,
        "fingerprint": candidate_hash(c),
        "review": {
            "approved": True,
            "context_checks": context_checks(),
            "reason": "clear",
            "search_summary": "Checked rent",
            "alternatives": [
                {
                    "example": 0,
                    "answer": "loue",
                    "fits_context": False,
                    "fits_cloze": True,
                    "reason": "rent differs",
                }
            ],
        },
    }
    draft = Draft(t, c, audit, repair_note=nid, old_fingerprint=fingerprint)
    assert admit(collection, settings, {}, [draft], dictionary()).admitted == [nid]
    assert "disambiguation" not in collection.get_note(nid).tags


def repair_draft(collection, settings, c):
    from chinese_frontier.french.collection import snapshot
    from chinese_frontier.french.generation import Draft, candidate_hash

    ((nid, fingerprint, t),) = snapshot(
        collection, settings, {}, dictionary()
    ).repairs.values()
    audit = {
        "policy": POLICY,
        "target_key": t.key,
        "fingerprint": candidate_hash(c),
        "review": {
            "approved": True,
            "context_checks": context_checks(),
            "reason": "clear",
            "search_summary": "Checked rent",
            "alternatives": [
                {
                    "example": 0,
                    "answer": "loue",
                    "fits_context": False,
                    "fits_cloze": True,
                    "reason": "rent differs",
                }
            ],
        },
    }
    return Draft(t, c, audit, repair_note=nid, old_fingerprint=fingerprint)


def test_learner_feedback_constrains_french_validation():
    from dataclasses import replace

    known = learned("je", "le", "train", "regarde", "parle")
    with pytest.raises(ValidationError, match="rejected"):
        validate(
            candidate(),
            replace(target(), rejected_sentences=("Je emprunte le train.",)),
            known,
            dictionary(),
        )
    with pytest.raises(ValidationError, match="avoid: train"):
        validate(
            candidate(), replace(target(), avoid_words=("Train",)), known, dictionary()
        )
    # An elided clitic is the word the learner asked to avoid.
    elided = replace(candidate(), sentence="J'emprunte le train.")
    with pytest.raises(ValidationError, match="avoid: je"):
        validate(elided, replace(target(), avoid_words=("je",)), known, dictionary())
    # The feedback never changes which target the card tests.
    assert replace(target(), learner_feedback=("x",)).key == target().key


def test_french_feedback_is_kept_and_queues_a_repair(collection):
    from chinese_frontier.french.collection import record_feedback, snapshot

    settings, note = admitted_french_note(collection, candidate())
    result = record_feedback(
        collection,
        note.id,
        reasons=("unnatural",),
        note="  odd  ",
        avoid_words=("train",),
    )
    assert not result.handed_over
    tags = collection.get_note(note.id).tags
    assert "french-frontier::repair" in tags
    assert "french-frontier::feedback::unnatural" in tags
    ((_, _, t),) = snapshot(collection, settings, {}, dictionary()).repairs.values()
    assert t.rejected_sentences == ("Je emprunte le train.",)
    assert t.avoid_words == ("train",)
    assert "Problems: Sounds unnatural" in t.learner_feedback[0]
    assert "Learner note: odd" in t.learner_feedback[0]
    with pytest.raises(ValueError, match="Unknown reason"):
        record_feedback(collection, note.id, reasons=("bogus",))
    with pytest.raises(ValueError, match="other than the answer"):
        record_feedback(collection, note.id, avoid_words=("emprunte",))
    legacy = add_cloze(collection, "{{c1::train}}")
    with pytest.raises(ValueError, match="generated"):
        record_feedback(collection, legacy.id)


def test_french_feedback_hands_over_after_three_repairs(collection):
    from chinese_frontier.french.collection import record_feedback, snapshot

    settings, note = admitted_french_note(collection, candidate())
    for _ in range(3):
        assert not record_feedback(collection, note.id).handed_over
    assert record_feedback(collection, note.id).handed_over
    tags = collection.get_note(note.id).tags
    assert "french-frontier::manual" in tags
    assert "french-frontier::repair" not in tags
    # The learner edits it now, so the earlier hold is released.
    assert "french-frontier::held" not in tags
    assert note.cards()[0].queue == 0
    assert not snapshot(collection, settings, {}, dictionary()).repairs


def test_french_notes_needing_attention(collection):
    from chinese_frontier.attention import EDIT, REJECTED, STUCK
    from chinese_frontier.french.collection import (
        dismiss_handover,
        needs_attention,
        record_feedback,
        release_hold,
        snapshot,
    )

    settings, note = admitted_french_note(collection, candidate())
    record_feedback(collection, note.id)
    current = snapshot(collection, settings, {}, dictionary())
    assert needs_attention(collection, current, {}, False) == []
    ((_, _, t),) = current.repairs.values()
    (item,) = needs_attention(collection, current, {t.key: (4, "odd")}, False)
    assert item.kind == REJECTED and item.word == "emprunter"
    note = collection.get_note(note.id)
    note.tags.append("leech")
    collection.update_note(note)
    current = snapshot(collection, settings, {}, dictionary())
    (item,) = needs_attention(collection, current, {}, False)
    assert item.kind == STUCK and "leech" in item.reason
    release_hold(collection, note.id)
    assert note.cards()[0].queue == 0
    assert needs_attention(collection, current, {}, False) == []
    for _ in range(4):
        record_feedback(collection, note.id)
    (item,) = needs_attention(collection, current, {}, False)
    assert item.kind == EDIT
    dismiss_handover(collection, note.id)
    assert needs_attention(collection, current, {}, False) == []


def test_french_repair_keeps_feedback_and_rejects_drafts_written_without_it(
    collection,
):
    import html
    import json
    from dataclasses import replace

    from chinese_frontier.french.collection import admit, record_feedback, snapshot

    from anki.consts import QUEUE_TYPE_SUSPENDED

    settings, note = admitted_french_note(collection, candidate())
    record_feedback(collection, note.id)
    # The card stays out of reviews until its repair lands, even when a deferred
    # repair takes days, yet stays eligible for the repair.
    assert note.cards()[0].queue == QUEUE_TYPE_SUSPENDED
    assert "french-frontier::held" in collection.get_note(note.id).tags
    fresh = replace(candidate(), sentence="Le train, je emprunte.")
    draft = repair_draft(collection, settings, fresh)
    stale = replace(draft, target=target())
    result = admit(collection, settings, {}, [stale], dictionary())
    # Dropped without a backoff, so the repair is written again at once.
    assert not result.admitted and not result.rejected
    assert admit(collection, settings, {}, [draft], dictionary()).admitted == [note.id]
    assert note.cards()[0].queue != QUEUE_TYPE_SUSPENDED
    assert "french-frontier::held" not in collection.get_note(note.id).tags
    data = json.loads(html.unescape(collection.get_note(note.id)["Source"]))
    assert data["feedback"][0]["sentence"] == "Je emprunte le train."
    assert "rejected_sentences" not in data["target"]
    assert not snapshot(collection, settings, {}, dictionary()).repairs
    # A later complaint still remembers the first rejected sentence.
    record_feedback(collection, note.id)
    ((_, _, t),) = snapshot(collection, settings, {}, dictionary()).repairs.values()
    assert t.rejected_sentences == ("Je emprunte le train.", "Le train, je emprunte.")


def test_french_writer_and_reviewer_see_learner_feedback():
    import json
    from dataclasses import asdict, replace
    from threading import Event

    from chinese_frontier.french.generation import candidate_hash, generate

    c = candidate()
    t = replace(target(), learner_feedback=("Problems: Sounds unnatural",))
    known = learned("je", "le", "train", "regarde", "parle")
    prompts = []

    class Client:
        def check_login(self):
            pass

        def request(self, prompt, schema):
            prompts.append(prompt)
            if len(prompts) == 1:
                return json.loads(
                    json.dumps(
                        {"proposals": [{"key": t.key, "candidates": [asdict(c)]}]}
                    )
                )
            return {
                "reviews": [
                    {
                        "key": t.key,
                        "fingerprint": candidate_hash(c),
                        "approved": True,
                        "context_checks": context_checks(),
                        "reason": "checked",
                        "search_summary": "checked alternatives",
                        "alternatives": [
                            {
                                "example": 0,
                                "answer": "prends",
                                "fits_context": False,
                                "fits_cloze": False,
                                "reason": "different meaning",
                            }
                        ],
                    }
                ]
            }

    drafts, _ = generate([t], known, dictionary(), {}, Event(), Client())
    assert drafts
    assert all("Problems: Sounds unnatural" in prompt for prompt in prompts)
    assert all("learner_feedback" in prompt for prompt in prompts)
    prompts.clear()
    generate([target()], known, dictionary(), {}, Event(), Client())
    assert '"avoid_words"' not in prompts[0]


def test_french_reviewer_menu_offers_feedback_and_retries_now(collection, monkeypatch):
    from types import SimpleNamespace

    from chinese_frontier.french import runtime

    settings, note = admitted_french_note(collection, candidate())
    key = target().key
    monkeypatch.setattr(runtime, "mw", SimpleNamespace(col=collection))

    class ImmediateOp:
        def __init__(self, parent, op):
            self.result = op(collection)

        def success(self, done):
            done(self.result)
            return self

        def run_in_background(self, **_kwargs):
            pass

    monkeypatch.setattr(runtime, "CollectionOp", ImmediateOp)
    controller = runtime.Controller.__new__(runtime.Controller)
    controller.state = {
        "deferred": {key: {"attempts": 4, "retry_after": 9e12, "reason": "x"}},
        "drafts": [{"target": target().stored(), "repair_note": note.id}],
    }
    controller.save = lambda: None
    ticks = []
    controller.tick = lambda force=False: ticks.append(force)
    labels = []
    menu = SimpleNamespace(
        addAction=lambda label: (
            labels.append(label)
            or SimpleNamespace(triggered=SimpleNamespace(connect=lambda _f: None))
        )
    )
    controller.reviewer_menu(SimpleNamespace(card=note.cards()[0]), menu)
    assert labels == ["Fix this sentence..."]
    legacy = add_cloze(collection, "{{c1::train}}")
    # Outside the French deck, the learner's own cards are left alone.
    collection.set_deck([legacy.cards()[0].id], collection.decks.id("elsewhere"))
    labels.clear()
    controller.reviewer_menu(SimpleNamespace(card=legacy.cards()[0]), menu)
    assert labels == []
    controller.submit_feedback(note.id, reasons=("giveaway",), answered="prends")
    assert "french-frontier::feedback::giveaway" in collection.get_note(note.id).tags
    assert controller.state["drafts"] == []
    assert controller.state["deferred"][key]["retry_after"] == 0
    assert ticks == [True]
    assert '"answered": "prends"' in html.unescape(
        collection.get_note(note.id)["Source"]
    )


def test_french_confusions_keep_the_latest_report_last():
    from chinese_frontier.french.collection import confusions

    assert confusions(
        {"feedback": [{"answered": word} for word in ("prends", "regarde", "prends")]},
        dictionary(),
    ) == ("regarde", "prends")


def test_french_confusion_must_be_ruled_out(collection):
    from chinese_frontier.french.collection import record_feedback, snapshot
    from chinese_frontier.french.generation import validate_review

    settings, note = admitted_french_note(collection, candidate())
    record_feedback(collection, note.id, answered=" Prends ")
    ((_, _, t),) = snapshot(collection, settings, {}, dictionary()).repairs.values()
    assert t.reported_confusions == ("prends",)
    # The learner gave another word, so this sentence did not tell them apart.
    assert t.rejected_sentences == ("Je emprunte le train.",)
    with pytest.raises(ValidationError, match="confusion: prends"):
        validate_review(uncued_competitor_review(), candidate(), t)
    review = uncued_competitor_review()
    review["alternatives"].append(
        {
            "example": 0,
            "answer": "Prends",
            "fits_context": False,
            "fits_cloze": True,
            "reason": "take is not borrow",
        }
    )
    validate_review(review, candidate(), t)
    assert "Learner answered: prends" in t.learner_feedback[0]
    assert "reported_confusions" in json.dumps(t.prompt())
    with pytest.raises(ValueError, match="emprunte is this card's answer"):
        record_feedback(collection, note.id, answered="emprunte")
    with pytest.raises(ValueError, match="one other French word"):
        record_feedback(collection, note.id, answered="deux mots")


@pytest.mark.parametrize(
    "mode, explanation, accepted",
    [
        ("word", "", False),
        ("contrast", "", False),
        (
            "contrast",
            "Taking a train means riding it. Borrowing means getting temporary use of it.",
            True,
        ),
    ],
)
def test_french_confusion_requires_an_explained_contrast_pair(
    mode, explanation, accepted
):
    from dataclasses import asdict
    from threading import Event

    from chinese_frontier.french.generation import candidate_hash, generate

    t = replace(target(), reported_confusions=("prends",))
    c = candidate()
    review = uncued_competitor_review()
    review["alternatives"][0].update(answer="prends", fits_context=False)
    if mode == "contrast":
        other = replace(
            candidate("prends"),
            sentence="Je prends le train.",
            translation="I take the train.",
            meaning="take",
        )
        c = replace(c, mode=mode, explanation=explanation, contrast=asdict(other))
        review["context_checks"] = context_checks("le train", "le train")
        review["alternatives"].append(
            {**review["alternatives"][0], "example": 1, "answer": c.answer}
        )
    proposal = json.loads(json.dumps(asdict(c)))
    review.update(key=t.key, fingerprint=candidate_hash(Candidate.read(proposal)))

    class Client:
        def check_login(self):
            pass

        def request(self, prompt, schema):
            return {
                "proposals": [{"key": t.key, "candidates": [proposal]}],
                "reviews": [review],
            }

    drafts, failures = generate(
        [t],
        learned("je", "le", "train", "regarde", "parle"),
        dictionary(),
        {},
        Event(),
        Client(),
    )

    if accepted:
        assert not failures and len(drafts) == 1
        assert drafts[0].candidate.explanation == explanation
        drafts[0].verify()
    else:
        assert drafts == [] and t.key in failures


@pytest.mark.parametrize("example", [0, 1])
def test_french_contrast_audit_must_check_each_answer_in_the_other_blank(example):
    from dataclasses import asdict

    from chinese_frontier.french.generation import validate_review

    t = replace(target(), reported_confusions=("prends",))
    c = replace(candidate(), mode="contrast", contrast=asdict(candidate("prends")))
    review = uncued_competitor_review()
    review["context_checks"] = context_checks("le train", "le train")
    review["alternatives"][0].update(answer="prends", fits_context=False)
    review["alternatives"].append(
        {**review["alternatives"][0], "example": 1, "answer": c.answer}
    )
    review["alternatives"][example]["answer"] = "loue"

    with pytest.raises(ValidationError, match="each answer in the other example"):
        validate_review(review, c, t)


def test_a_reported_unlearned_verb_can_be_contrasted():
    from dataclasses import asdict, replace

    known = learned("je", "le", "train", "regarde", "parle")
    import json

    other = json.loads(json.dumps(asdict(candidate("prends")))) | {
        "sentence": "Je prends le train.",
        "translation": "I take the train.",
        "meaning": "take",
    }
    c = replace(candidate(), mode="contrast", contrast=other)
    t = replace(target(), reported_confusions=("prendre",))
    validate(c, t, known, dictionary())
    with pytest.raises(ValidationError, match="latest reported confusion"):
        validate(
            c,
            replace(t, reported_confusions=("prendre", "regarde")),
            known,
            dictionary(),
        )
    with pytest.raises(ValidationError, match="established"):
        validate(c, target(), known, dictionary())


def test_repair_does_not_credit_old_reviews_to_the_french_contrast_word(collection):
    import time
    from dataclasses import asdict

    from chinese_frontier.french.collection import admit, record_feedback, snapshot

    settings, note = admitted_french_note(collection, candidate())
    card = note.cards()[0]
    card.reps = 1
    collection.update_card(card)
    log_review(collection, card.id, days=2)
    record_feedback(collection, note.id, answered="prends")
    other = replace(
        candidate("prends"),
        sentence="Je prends le train.",
        translation="I take the train.",
        meaning="take",
    )
    c = replace(
        candidate(),
        sentence="Le train, je emprunte.",
        mode="contrast",
        explanation="Taking a train means riding it; borrowing means getting temporary use of it.",
        contrast=json.loads(json.dumps(asdict(other))),
    )
    draft = repair_draft(collection, settings, c)
    review = draft.audit["review"]
    review["explains_distinction"] = True
    review["context_checks"] = context_checks("Le train", "le train")
    review["alternatives"][0]["answer"] = "prends"
    review["alternatives"].append(
        {**review["alternatives"][0], "example": 1, "answer": c.answer}
    )
    config = {"minimum_success_days": 1}
    assert admit(collection, settings, config, [draft], dictionary()).admitted == [
        note.id
    ]

    known = snapshot(collection, settings, config, dictionary()).known
    assert "emprunte" in known.surfaces and "prends" not in known.surfaces

    seconds_into_today = int(time.time()) + 1 - (collection.sched.day_cutoff - 86400)
    log_review(collection, card.id, days=1, at=seconds_into_today)
    assert (
        "prends" in snapshot(collection, settings, config, dictionary()).known.surfaces
    )


def test_french_repair_leaves_a_card_the_learner_suspended_suspended(collection):
    from dataclasses import replace

    from chinese_frontier.french.collection import admit, record_feedback

    from anki.consts import QUEUE_TYPE_SUSPENDED

    settings, note = admitted_french_note(collection, candidate())
    collection.sched.suspend_cards([note.cards()[0].id])
    record_feedback(collection, note.id)
    fresh = replace(candidate(), sentence="Le train, je emprunte.")
    draft = repair_draft(collection, settings, fresh)
    assert admit(collection, settings, {}, [draft], dictionary()).admitted == [note.id]
    assert note.cards()[0].queue == QUEUE_TYPE_SUSPENDED
    assert "french-frontier::held" not in collection.get_note(note.id).tags


def test_french_feedback_and_its_hold_undo_together(collection):
    from chinese_frontier.french.collection import record_feedback

    _settings, note = admitted_french_note(collection, candidate())
    record_feedback(collection, note.id, reasons=("unnatural",))
    collection.undo()
    after = collection.get_note(note.id)
    assert after.cards()[0].queue == 0
    assert "french-frontier::repair" not in after.tags
    assert "french-frontier::held" not in after.tags


def user_fix(collection, **values):
    """A learner's own cloze card in the French deck, with a fix requested."""
    from chinese_frontier.french.collection import SETTINGS, request_fix

    settings = {"enabled": True, "deck_id": 1}
    collection.set_config(SETTINGS, settings)
    for word in ("je", "le", "train", "regarde", "parle"):
        add_cloze(collection, "{{c1::" + word + "}}", learned=True)
    note = add_cloze(
        collection, "Je {{c1::emprunte}} le train.<br>I borrow the train.", learned=True
    )
    card = note.cards()[0]
    key = request_fix(
        collection,
        card.id,
        lemma="emprunter",
        definition="borrow",
        lexicon=dictionary(),
        **values,
    ).key
    return settings, note, card, key


def fix_draft(collection, settings, c, key):
    from chinese_frontier.french.collection import snapshot
    from chinese_frontier.french.generation import Draft, candidate_hash

    card_id, fingerprint, t = snapshot(collection, settings, {}, dictionary()).fixes[
        key
    ]
    review = {
        "approved": True,
        "context_checks": context_checks(),
        "reason": "clear",
        "search_summary": "Checked rent",
        "alternatives": [
            {
                "example": 0,
                "answer": "loue",
                "fits_context": False,
                "fits_cloze": True,
                "reason": "rent differs",
            }
        ],
    }
    audit = {
        "policy": POLICY,
        "target_key": t.key,
        "fingerprint": candidate_hash(c),
        "review": review,
    }
    return Draft(t, c, audit, fix_card=card_id, old_fingerprint=fingerprint)


def test_french_user_card_fix_target(collection):
    from chinese_frontier.french.collection import (
        SETTINGS,
        fix_readings,
        fix_target_for_card,
    )

    collection.set_config(SETTINGS, {"enabled": True, "deck_id": 1})
    note = add_cloze(collection, "Je {{c1::emprunte}} le train.<br>I borrow the train.")
    fix = fix_target_for_card(collection, note.cards()[0].id)
    assert (fix.answer, fix.sentence, fix.translation) == (
        "emprunte",
        "Je emprunte le train.",
        "I borrow the train.",
    )
    assert fix_readings(dictionary(), fix.answer) == [("emprunter", "VER")]
    other = collection.decks.id("elsewhere")
    card = note.cards()[0]
    card.did = other
    collection.update_card(card)
    assert fix_target_for_card(collection, card.id) is None


def test_french_fix_request_suspends_and_queues_a_target(collection):
    from chinese_frontier.french.collection import (
        PENDING_TAG,
        request_fix,
        snapshot,
    )

    settings, note, card, key = user_fix(collection, reasons=("unnatural",))
    assert collection.get_card(card.id).queue == -1
    assert PENDING_TAG in collection.get_note(note.id).tags
    current = snapshot(collection, settings, {}, dictionary())
    card_id, _fp, t = current.fixes[key]
    assert card_id == card.id
    assert (t.lemma, t.definition) == ("emprunter", "borrow")
    assert t.rejected_sentences == ("Je emprunte le train.",)
    assert ("emprunter", "VER") in current.represented
    with pytest.raises(ValueError, match="this card's answer"):
        request_fix(
            collection,
            card.id,
            lemma="emprunter",
            definition="borrow",
            lexicon=dictionary(),
            answered="emprunte",
        )
    with pytest.raises(ValueError, match="not in the French dictionary"):
        request_fix(
            collection, card.id, lemma="xyz", definition="x", lexicon=dictionary()
        )
    twin = add_cloze(collection, "Tu {{c1::emprunte}} le train.")
    with pytest.raises(ValueError, match="already has a fix for emprunter"):
        request_fix(
            collection,
            twin.cards()[0].id,
            lemma="emprunter",
            definition="borrow",
            lexicon=dictionary(),
        )
    collection.undo()  # the twin
    collection.undo()
    assert collection.get_card(card.id).queue != -1
    assert PENDING_TAG not in collection.get_note(note.id).tags
    assert not snapshot(collection, settings, {}, dictionary()).fixes


def test_french_fix_adopts_the_learner_cards_schedule(collection):
    from dataclasses import replace

    from chinese_frontier.collection import _scheduling
    from chinese_frontier.french.collection import (
        ADOPTED_TAG,
        FIXES,
        PENDING_TAG,
        RESTORED_TAG,
        admit,
        adopted_original,
        record_feedback,
        restore_original,
        snapshot,
    )
    from chinese_frontier.french.generation import candidate_hash

    settings, note, card, key = user_fix(collection, reasons=("unnatural",))
    home = collection.decks.id("Default::sub")
    collection.set_deck([card.id], home)
    conf = collection.decks.config_dict_for_deck_id(1)
    conf["new"]["perDay"] = 0
    collection.decks.update_config(conf)
    original = _scheduling(collection.get_card(card.id))
    fresh = replace(candidate(), sentence="Le train, je emprunte.")
    stale = fix_draft(collection, settings, fresh, key)
    stale = replace(stale, target=replace(stale.target, learner_feedback=()))
    result = admit(collection, settings, {}, [stale], dictionary())
    assert not result.admitted and not result.rejected
    draft = fix_draft(collection, settings, fresh, key)
    result = admit(collection, settings, {}, [draft], dictionary())
    (nid,) = result.admitted
    assert result.added_cards == 0
    new = collection.get_note(nid)
    (new_card,) = new.cards()
    assert new_card.did == home
    assert _scheduling(new_card)[2:] == original[2:]
    assert new_card.queue != -1
    assert ADOPTED_TAG in new.tags
    assert "french-frontier::feedback::unnatural" in new.tags
    data = json.loads(html.unescape(new["Source"]))
    assert data["adopted"]["card_id"] == card.id
    assert data["feedback"][0]["reasons"] == ["unnatural"]
    assert collection.get_config(FIXES, {}) == {}
    assert PENDING_TAG not in collection.get_note(note.id).tags
    assert collection.get_card(card.id).queue == -1
    assert not snapshot(collection, settings, {}, dictionary()).fixes
    # A later repair of the new note still knows which card it replaced.
    record_feedback(collection, nid, reasons=("unnatural",))
    repair = snapshot(collection, settings, {}, dictionary()).repairs[key]
    again = replace(draft, target=repair[2], fix_card=0)
    again = replace(
        again,
        candidate=replace(fresh, sentence="Je emprunte, le train."),
        repair_note=nid,
        old_fingerprint=repair[1],
    )
    again.audit["fingerprint"] = candidate_hash(again.candidate)
    again.audit["target_key"] = again.target.key
    result = admit(collection, settings, {}, [again], dictionary())
    assert result.admitted == [nid], result.rejected
    assert adopted_original(collection.get_note(nid))["card_id"] == card.id
    restore_original(collection, nid)
    assert collection.get_card(card.id).queue != -1
    assert collection.get_note(nid).cards()[0].queue == -1
    assert RESTORED_TAG in collection.get_note(nid).tags
    with pytest.raises(ValueError, match="restored"):
        restore_original(collection, nid)
    # A restored note no longer holds the key, so the card can be fixed again.
    assert key not in snapshot(collection, settings, {}, dictionary()).keys


def test_french_fix_can_be_cancelled(collection):
    from chinese_frontier.french.collection import (
        PENDING_TAG,
        cancel_fix,
        pending_fixes,
    )

    _settings, note, card, key = user_fix(collection)
    (pending,) = pending_fixes(collection)
    assert (pending.card_id, pending.lemma, pending.key) == (card.id, "emprunter", key)
    assert not pending.problem
    cancel_fix(collection, card.id)
    assert collection.get_card(card.id).queue != -1
    assert PENDING_TAG not in collection.get_note(note.id).tags
    assert not pending_fixes(collection)


@pytest.fixture
def french_panels(monkeypatch, collection):
    """A French controller whose dialogs open in a fake panel host."""
    from threading import Event
    from types import SimpleNamespace

    from chinese_frontier.french import runtime

    config = {"provider": "codex", "french": {"claude_model": "opus"}}
    written: list[dict] = []
    timers: list = []
    monkeypatch.setattr(
        runtime,
        "mw",
        SimpleNamespace(
            col=collection,
            addonManager=SimpleNamespace(
                getConfig=lambda _module: json.loads(json.dumps(config)),
                writeConfig=lambda _module, value: written.append(value),
            ),
            progress=SimpleNamespace(single_shot=lambda _ms, fn: timers.append(fn)),
        ),
    )

    class ImmediateOp:
        def __init__(self, parent, op):
            self.result = op(collection)

        def success(self, done):
            done(self.result)
            return self

        def run_in_background(self, **_kwargs):
            pass

    monkeypatch.setattr(runtime, "CollectionOp", ImmediateOp)
    monkeypatch.setattr(runtime, "tooltip", lambda *_args, **_kwargs: None)
    controller = runtime.Controller.__new__(runtime.Controller)
    controller.__dict__.update(
        state={}, status="Idle", busy=False, stop=Event(), epoch=0, lexicon=None
    )
    controller.save = lambda: None
    ticks: list[bool] = []
    controller.tick = lambda force=False: ticks.append(force)
    return SimpleNamespace(
        controller=controller,
        ticks=ticks,
        host=FakeHost(monkeypatch),
        written=written,
        timers=timers,
    )


def test_french_fix_panel_requests_a_fix_for_the_chosen_lemma(
    collection, french_panels
):
    from chinese_frontier.french.collection import FIXES, SETTINGS

    p = french_panels
    collection.set_config(SETTINGS, {"enabled": True, "deck_id": 1})
    note = add_cloze(
        collection, "Je {{c1::emprunte}} le train.<br>I borrow the train.", learned=True
    )
    card = note.cards()[0]
    p.controller.open_fix_dialog(card.id, dictionary())
    page = p.host.page()
    assert [i["label"] for i in page["lemma"]["items"]] == ["emprunter (VER)"]
    assert page["answered"]["label"] == "I'm confusing emprunte with"
    page.act("cancel")
    assert page.closed and not collection.get_config(FIXES, {})
    p.controller.open_fix_dialog(card.id, dictionary())
    page = p.host.page()
    page.act(
        "ok",
        meaning="borrow",
        avoid="pourtant, enfin",
        **{"reason.unnatural": True},
    )
    record = collection.get_config(FIXES)[str(card.id)]
    assert record["target"]["lemma"] == "emprunter"
    assert record["target"]["pos"] == "VER"
    (entry,) = record["feedback"]
    assert entry["reasons"] == ["unnatural"]
    assert entry["avoid_words"] == ["pourtant", "enfin"]
    assert page.closed and p.ticks == [True]


def test_french_fix_panel_takes_a_typed_lemma_without_a_part_of_speech(
    collection, french_panels, monkeypatch
):
    from types import SimpleNamespace

    from chinese_frontier.french import runtime
    from chinese_frontier.french.collection import SETTINGS

    p = french_panels
    collection.set_config(SETTINGS, {"enabled": True, "deck_id": 1})
    note = add_cloze(collection, "Je {{c1::emprunte}} le train.", learned=True)
    requested = []
    monkeypatch.setattr(
        runtime,
        "request_fix",
        lambda _col, _card, **values: (
            requested.append(values) or SimpleNamespace(key="k")
        ),
    )
    p.controller.open_fix_dialog(note.cards()[0].id, dictionary())
    p.host.page().act("ok", lemma="emprunter (rare)", meaning="borrow")
    ((lemma, pos),) = [(r["lemma"], r["pos"]) for r in requested]
    assert (lemma, pos) == ("emprunter", "")


def test_the_fix_key_opens_the_menus_fix_dialog(monkeypatch, collection, french_panels):
    from chinese_frontier import fix_key

    p = french_panels
    _settings, note = admitted_french_note(collection, candidate())
    monkeypatch.setattr(fix_key, "_actions", [p.controller.fix_action])
    assert fix_key.open_for(note.cards()[0])
    assert p.host.page().title == "Fix this sentence"


def test_french_feedback_panel_records_the_confusion(collection, french_panels):
    p = french_panels
    _settings, note = admitted_french_note(collection, candidate())
    p.controller.state = {"deferred": {target().key: {"retry_after": 9e12}}}
    p.controller.feedback_dialog(note.id)
    page = p.host.page()
    assert page.title == "Fix this sentence"
    assert page["answered"]["label"] == "I'm confusing emprunte with"
    page.act("ok", answered="prends", **{"reason.giveaway": True})
    assert "french-frontier::feedback::giveaway" in collection.get_note(note.id).tags
    assert p.controller.state["deferred"][target().key]["retry_after"] == 0
    assert page.closed and p.ticks == [True]


def test_french_settings_panel_saves_the_deck_and_generator(collection, french_panels):
    from chinese_frontier.french.collection import SETTINGS

    p = french_panels
    french = collection.decks.id("French")
    p.controller.settings_dialog()
    page = p.host.page()
    assert page.title == "French Frontier" and page["deck"]["value"] == french
    assert not page["check"].get("disabled")
    assert page.change("provider", provider="claude")["fields"]["model"] == {
        "value": "opus"
    }
    p.controller.busy = True
    p.controller.status = "Generating"
    (refresh,) = p.timers
    refresh()
    assert page["check"]["disabled"] and page["status"]["text"] == "Generating"
    page.act("save", enabled=False, provider="claude", model=" opus-5 ")
    assert p.written == [
        {
            "provider": "codex",
            "french": {"claude_model": "opus-5", "provider": "claude"},
        }
    ]
    assert collection.get_config(SETTINGS) == {"enabled": False, "deck_id": french}
    assert page.closed and p.ticks == [True]


def word_check_panel(p):
    from types import SimpleNamespace

    from chinese_frontier.french.lexicon import Entry

    entries = [Entry(f"mot{i}", "NOM", 1, 1000 - i) for i in range(60)]
    p.controller.lexicon = Lexicon([], entries)
    p.controller.last_snapshot = SimpleNamespace(
        known=Knowledge(), represented=set(), covered=set()
    )
    p.controller.settings_dialog()
    return p.host.page()


def test_word_check_save_records_the_shown_list_and_moves_on(collection, french_panels):
    p = french_panels
    page = word_check_panel(p)
    shown = [item["value"] for item in page["words"]["items"]]
    assert shown[:2] == ["mot0|NOM", "mot1|NOM"] and len(shown) == 50
    page.act("words.save", words=["mot0|NOM"])
    check = p.controller.state["word_check"]
    assert check["known"] == ["mot0|NOM"] and len(check["new"]) == 49
    assert page["words"]["items"][0]["value"] == "mot50|NOM"
    assert p.ticks == [True]


def test_a_repeated_word_check_save_does_not_mark_unseen_words_new(
    collection, french_panels
):
    p = french_panels
    page = word_check_panel(p)
    stale = page.values()
    page.act("words.save")
    before = p.controller.state["word_check"]
    page.post({"type": "action", "name": "words.save", "values": stale})
    assert p.controller.state["word_check"] == before


def test_status_asks_for_the_word_check_when_no_checked_word_waits(
    collection, french_panels
):
    from chinese_frontier.french.runtime import CHECK_NEEDED

    p = french_panels
    word_check_panel(p)
    p.controller.count_waiting()
    assert CHECK_NEEDED in p.controller.status_text()
    p.controller.state["word_check"] = {"new": ["mot3|NOM"]}
    p.controller.count_waiting()
    assert CHECK_NEEDED not in p.controller.status_text()


def test_waiting_words_counts_only_words_selection_can_still_use():
    from chinese_frontier.french.core import WordCheck
    from chinese_frontier.french.generation import waiting_words
    from chinese_frontier.french.lexicon import Entry

    lex = Lexicon(
        [],
        [
            Entry("argent", "NOM", 1, 400),
            Entry("enjeu", "NOM", 4, 10),
            Entry("tuer", "VER", 2, 900),
        ],
    )
    check = WordCheck(
        new=frozenset(
            {("argent", "NOM"), ("enjeu", "NOM"), ("tuer", "VER"), ("absent", "NOM")}
        )
    )
    known = Knowledge(meanings={("tuer", "VER")})
    assert waiting_words(lex, known, set(), set(), check) == 2
    assert waiting_words(lex, known, set(), set(), check, minimum_level=3) == 1


def test_french_reviewer_menu_offers_fix_and_restore(collection, monkeypatch):
    from dataclasses import replace
    from types import SimpleNamespace

    from chinese_frontier.french import runtime
    from chinese_frontier.french.collection import admit

    monkeypatch.setattr(runtime, "mw", SimpleNamespace(col=collection))
    controller = runtime.Controller.__new__(runtime.Controller)
    labels = []
    menu = SimpleNamespace(
        addAction=lambda label: (
            labels.append(label)
            or SimpleNamespace(triggered=SimpleNamespace(connect=lambda _f: None))
        )
    )
    settings, _note, _card, key = user_fix(collection)
    mine = add_cloze(collection, "Je {{c1::regarde}} le train.")
    controller.reviewer_menu(SimpleNamespace(card=mine.cards()[0]), menu)
    assert labels == ["Fix this sentence..."]
    fresh = replace(candidate(), sentence="Le train, je emprunte.")
    (nid,) = admit(
        collection,
        settings,
        {},
        [fix_draft(collection, settings, fresh, key)],
        dictionary(),
    ).admitted
    labels.clear()
    controller.reviewer_menu(
        SimpleNamespace(card=collection.get_note(nid).cards()[0]), menu
    )
    assert labels == ["Fix this sentence...", "Restore the original card"]


def test_only_the_french_may_rule_out_competing_words():
    import json
    from dataclasses import asdict
    from threading import Event

    from chinese_frontier.french.generation import (
        AUDIT_INSTRUCTIONS,
        candidate_hash,
        generate,
    )

    assert "translation never rules out" in AUDIT_INSTRUCTIONS
    assert "fits both French and the full visible English" not in AUDIT_INSTRUCTIONS
    assert POLICY >= 3
    c, t = candidate(), target()
    prompts = []

    class Client:
        def check_login(self):
            pass

        def request(self, prompt, schema):
            prompts.append(prompt)
            if len(prompts) == 1:
                return json.loads(
                    json.dumps(
                        {"proposals": [{"key": t.key, "candidates": [asdict(c)]}]}
                    )
                )
            return {
                "reviews": [
                    {
                        "key": t.key,
                        "fingerprint": candidate_hash(c),
                        "approved": True,
                        "context_checks": context_checks(),
                        "reason": "checked",
                        "search_summary": "checked alternatives",
                        "alternatives": [
                            {
                                "example": 0,
                                "answer": "prends",
                                "fits_context": False,
                                "fits_cloze": False,
                                "reason": "different meaning",
                            }
                        ],
                    }
                ]
            }

    known = learned("je", "le", "train", "regarde", "parle")
    generate([t], known, dictionary(), {}, Event(), Client())
    assert "translation never disambiguates" in prompts[0]
    assert "prefix and translation may resolve" not in prompts[0]


def test_cards_checked_under_an_older_policy_still_establish_words(collection):
    import html as html_module

    from chinese_frontier.french.collection import SETTINGS, admit, snapshot
    from chinese_frontier.french.generation import Draft, candidate_hash

    settings = {"enabled": True, "deck_id": 1}
    collection.set_config(SETTINGS, settings)
    for word in ("je", "le", "train", "regarde", "parle"):
        add_cloze(collection, "{{c1::" + word + "}}", learned=True)
    add_cloze(collection, "Je {{c1::prends}} le train.", suspended=True)
    c, t = candidate(), target()
    review = {
        "approved": True,
        "context_checks": context_checks(),
        "reason": "Clear",
        "search_summary": "Checked alternatives",
        "alternatives": [
            {
                "example": 0,
                "answer": "loue",
                "fits_context": False,
                "fits_cloze": True,
                "reason": "different",
            }
        ],
    }
    audit = {
        "policy": POLICY,
        "target_key": t.key,
        "fingerprint": candidate_hash(c),
        "review": review,
        "provider": "codex",
    }
    note_id = admit(collection, settings, {}, [Draft(t, c, audit)], dictionary())
    note = collection.get_note(note_id.admitted[0])
    card = note.cards()[0]
    card.queue = card.type = 2
    card.reps = 2
    card.due = collection.sched.today + 100
    collection.update_card(card)
    for days in (2, 3):
        log_review(collection, card.id, days=days)
    known = snapshot(collection, settings, {}, dictionary()).known
    assert "emprunte" in known.surfaces
    stored = json.loads(html_module.unescape(note["Disambiguation"]))
    stored["policy"] = 2
    note["Disambiguation"] = html_module.escape(json.dumps(stored))
    collection.update_note(note)
    # A stricter ambiguity rule queues a re-check; the learner still knows the word.
    known = snapshot(collection, settings, {}, dictionary()).known
    assert "emprunte" in known.surfaces


def promote_french(collection, key, **category):
    from chinese_frontier import categories

    reg = categories.registry(collection)
    reg["categories"][key] = {
        "label": key.replace("_", " "),
        "description": "",
        "input": "flag",
        "input_label": "",
        "version": 1,
        "promoted": 1,
        **category,
    }
    collection.set_config(categories.REGISTRY_KEY, reg)


def test_french_feedback_accepts_promoted_categories(collection):
    from chinese_frontier.french.collection import record_feedback, snapshot

    settings, note = admitted_french_note(collection, candidate())
    promote_french(collection, "only_translation")
    promote_french(collection, "unknown_hint", input="words")
    with pytest.raises(ValueError):
        record_feedback(collection, note.id, values={"unknown_hint": "emprunte"})
    record_feedback(
        collection,
        note.id,
        reasons=("only_translation",),
        values={"unknown_hint": "Train"},
    )
    tags = collection.get_note(note.id).tags
    assert "french-frontier::feedback::only_translation" in tags
    assert "french-frontier::feedback::unknown_hint" in tags
    ((_, _, t),) = snapshot(collection, settings, {}, dictionary()).repairs.values()
    assert "only translation; unknown hint: train" in t.learner_feedback[0]


def test_french_fix_accepts_promoted_categories_and_is_classified(collection):
    from chinese_frontier import categories
    from chinese_frontier.french.collection import FIXES

    promote_french(collection, "only_translation")
    _settings, note, card, _key = user_fix(
        collection, reasons=("only_translation",), note="la traduction seule aide"
    )
    fields = list(note.fields)
    found = categories.items(collection)
    (item,) = categories.unclassified(found, categories.registry(collection))
    assert item.store == FIXES and item.owner == note.id
    response = {
        "results": [
            {"id": 0, "existing": [{"key": "ambiguous", "value": ""}], "proposed": []}
        ]
    }
    categories.apply(collection, [item], response)
    (entry,) = collection.get_config(FIXES)[str(card.id)]["feedback"]
    assert entry["categories"] == {"ambiguous": True}
    assert entry["reasons"] == ["only_translation"]
    assert collection.get_note(note.id).fields == fields


def test_logged_reviews_never_share_an_id(collection):
    """Revlog ids are milliseconds; reviews of cards whose ids end alike, on
    the same day, must still get their own."""
    card = add_cloze(collection, "{{c1::je}}").cards()[0]
    for _ in range(3):
        log_review(collection, card.id, days=2)
    assert (
        collection.db.scalar("select count() from revlog where cid = ?", card.id) == 3
    )


def test_choose_answer_images_in_french_settings(french_panels):
    p = french_panels
    p.controller.settings_dialog()
    page = p.host.page()
    assert page["images"]["value"] == "off"
    page.act("save", images="generate")
    assert p.written[0]["french"]["images"] == "generate"
    assert "images" not in p.written[0]
