# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html
from __future__ import annotations

import sys
import zipfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "addons"))
from chinese_frontier.english.book import Book, read_epub  # noqa: E402
from chinese_frontier.english.cards import (  # noqa: E402
    Candidate,
    parse,
    problems,
    render,
)

INTRO = (
    '<p class="H1"> </p>'
    '<p class="TX"><span epub:type="pagebreak" id="pg_5" title="5"/>'
    'The court kept its <span class="it">ṛta</span>, the order that joins '
    "heaven and earth. Nobody spoke of it at dinner.</p>"
    '<p class="TX">A second paragraph <span epub:type="pagebreak" title="6"/>'
    'about the <span class="it">ṛta</span> once more, and a <i>mot</i>.</p>'
)
CHAPTER = (
    '<p class="H1"><span class="b">THE GRAND BALL</span></p>'
    '<p class="TX"><span epub:type="pagebreak" title="7"/>The dancers '
    'were <span class="it">tricoteuses</span> of a sort.</p>'
    '<p class="H2"><span class="it">Hamon</span></p>'
    '<p class="TX">He spoke of <span class="it">stoicheīa toū</span> '
    '<span class="it">kósmou</span> &amp; more.</p>'
)


def xhtml(body: str) -> str:
    return (
        '<html xmlns="http://www.w3.org/1999/xhtml" '
        'xmlns:epub="http://www.idpf.org/2007/ops"><head>'
        '<link href="../styles/s.css" rel="stylesheet"/></head>'
        f'<body><div class="body">{body}</div></body></html>'
    )


NAV = (
    '<nav epub:type="toc"><a href="xhtml/chapter1.xhtml#ch1">The Grand Ball</a></nav>'
    '<nav epub:type="page-list"><a href="xhtml/introduction.xhtml#pg_5">5</a></nav>'
)


def make_epub(path: Path, nav: str = NAV) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr(
            "META-INF/container.xml",
            '<container><rootfiles><rootfile full-path="OEBPS/package.opf"/>'
            "</rootfiles></container>",
        )
        z.writestr(
            "OEBPS/package.opf",
            '<package xmlns="http://www.idpf.org/2007/opf" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/"><metadata>'
            "<dc:title>The Ruin of Testing</dc:title>"
            "<dc:creator>A. Author</dc:creator></metadata><manifest>"
            '<item id="cover" href="xhtml/cover.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="introduction" href="xhtml/introduction.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="chapter1" href="xhtml/chapter1.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="nav" href="nav.xhtml" properties="nav" media-type="application/xhtml+xml"/>'
            '</manifest><spine><itemref idref="cover"/><itemref idref="introduction"/>'
            '<itemref idref="chapter1"/></spine></package>',
        )
        z.writestr("OEBPS/styles/s.css", "span.it { font-style : italic; }")
        z.writestr("OEBPS/xhtml/cover.xhtml", xhtml("<p>Cover</p>"))
        z.writestr("OEBPS/xhtml/introduction.xhtml", xhtml(INTRO))
        z.writestr("OEBPS/xhtml/chapter1.xhtml", xhtml(CHAPTER))
        z.writestr("OEBPS/nav.xhtml", xhtml(nav))
    return path


@pytest.fixture
def book(tmp_path) -> Book:
    return read_epub(make_epub(tmp_path / "book.epub"), slug="testing")


def rta(**changes) -> Candidate:
    value = Candidate(
        headword="ṛta",
        term="ṛta",
        lang="Sanskrit",
        pos="noun",
        chapter="introduction",
        page=5,
        passage="The court kept its «[[ṛta]]», the order that joins heaven and earth.",
        meaning="Vedic cosmic order",
        inline_gloss="the order that joins heaven and earth",
        literal="what is fitted",
        note="Vedic term for <order>.",
        cue="ṛ…",
    )
    return replace(value, **changes)


RTA_FIELDS = {
    "Text": "<div>The court kept its <i>{{c1::ṛta::ṛ…}}</i>, "
    "{{c2::the order that joins heaven and earth}}.</div><div><br></div>"
    "<div><i>Sanskrit</i>, noun</div>"
    "<div>{{c1::ṛta}} — {{c2::Vedic cosmic order}}</div>",
    "Extra": "<div><b>ṛta</b> · Sanskrit · noun</div>"
    "<div>literally ‘what is fitted’</div>"
    "<div><br></div><div>Vedic term for &lt;order&gt;.</div>",
    "source": "ruin of testing, p. 5 (Introduction)",
}


# Book


def test_epub_chapters_keep_spine_order_pages_and_italics(book):
    assert [c.name for c in book.chapters] == ["cover", "introduction", "chapter1"]
    assert book.title == "The Ruin of Testing"
    intro = book.chapter("introduction")
    assert intro.text == (
        "⟨p5⟩The court kept its «ṛta», the order that joins heaven and earth. "
        "Nobody spoke of it at dinner.\n\n"
        "A second paragraph ⟨p6⟩about the «ṛta» once more, and a «mot»."
    )


def test_chapter_titles_come_from_the_toc_else_the_heading_else_the_file(book):
    assert book.chapter("chapter1").title == "The Grand Ball"
    assert book.chapter("introduction").title == "Introduction"


def test_heading_text_titles_a_chapter_missing_from_the_toc(tmp_path):
    path = make_epub(tmp_path / "b.epub", nav="<nav></nav>")
    assert read_epub(path, slug="x").chapter("chapter1").title == "The Grand Ball"


def test_book_round_trips_through_its_saved_file(book, tmp_path):
    book.save(tmp_path)
    assert Book.load(tmp_path, "testing") == book


def test_locate_gives_the_chapter_and_the_page_at_the_term(book):
    assert book.locate("A second paragraph about the «[[ṛta]]»") == (
        "introduction",
        6,
    )
    assert book.locate("The court kept its «[[ṛta]]»") == ("introduction", 5)
    assert book.locate("The court kept its «[[rta]]»") is None


def test_passages_are_the_paragraphs_containing_the_term(book):
    found = book.passages("ṛta")
    assert [(p.chapter, p.page) for p in found] == [
        ("introduction", 5),
        ("introduction", 5),
    ]
    assert found[1].text.startswith("A second paragraph about")
    assert "⟨p" not in found[1].text
    assert book.passages("TRICOTEUSES")[0].chapter == "chapter1"


# Cards


def test_render_matches_the_pipeline_html():
    assert render(rta(), label="ruin of testing", title="Introduction") == RTA_FIELDS


def test_render_without_optional_parts():
    fields = render(
        rta(inline_gloss=None, literal=None, note=None, cue=None),
        label="x",
        title="Introduction",
    )
    assert fields["Text"].startswith(
        "<div>The court kept its <i>{{c1::ṛta}}</i>, the order"
    )
    assert fields["Extra"] == "<div><b>ṛta</b> · Sanskrit · noun</div>"


def test_parse_reads_back_what_render_wrote():
    parsed = parse(RTA_FIELDS)
    assert parsed.label == "ruin of testing"
    assert parsed.page == 5
    assert parsed.candidate == replace(rta(), chapter="")


def test_parse_rejects_fields_the_pipeline_did_not_write():
    assert parse({**RTA_FIELDS, "Text": "{{c1::fatuous}} remarks"}) is None
    assert parse({**RTA_FIELDS, "source": "my notes"}) is None


def test_problems_flag_a_passage_not_in_the_book(book):
    assert problems(rta(), book) == []
    assert problems(rta(passage="The court kept «[[ṛta]]»", inline_gloss=None), book)
    assert problems(
        rta(passage="The court kept its «ṛta», the order", inline_gloss=None), book
    )
    assert problems(rta(inline_gloss="not in the passage"), book)


def test_problems_flag_a_cloze_that_is_not_the_term(book):
    assert problems(rta(term="mot"), book)


def test_only_the_first_heading_is_the_title_later_ones_are_text(book):
    assert book.chapter("chapter1").text.split("\n\n") == [
        "⟨p7⟩The dancers were «tricoteuses» of a sort.",
        "«Hamon»",
        "He spoke of «stoicheīa toū» «kósmou» & more.",
    ]


def test_a_term_across_two_italic_runs_round_trips(book):
    c = rta(
        headword="stoicheîa toû kósmou",
        term="stoicheīa toū» «kósmou",
        chapter="chapter1",
        page=7,
        passage="He spoke of «[[stoicheīa toū» «kósmou]]» & more.",
        inline_gloss=None,
        cue=None,
    )
    fields = render(c, label="x", title="The Grand Ball")
    assert "<i>{{c1::stoicheīa toū</i> <i>kósmou}}</i> &amp; more" in fields["Text"]
    assert parse(fields).candidate == replace(c, chapter="")
    assert problems(c, book) == []


# Collection


@pytest.fixture
def collection(tmp_path):
    from anki.collection import Collection

    col = Collection(str(tmp_path / "test.anki2"))
    yield col
    col.close()


def book_model(col):
    """The learner's own cloze type, as the Kasch notes use it."""
    model = col.models.new("Cloze-book")
    model["type"] = 1
    for name in ("Text", "Extra", "source"):
        col.models.add_field(model, col.models.new_field(name))
    template = col.models.new_template("Cloze")
    template["qfmt"] = "{{cloze:Text}}"
    template["afmt"] = "{{cloze:Text}}<br>{{Extra}}"
    col.models.add_template(model, template)
    col.models.add(model)
    return col.models.by_name("Cloze-book")


def add_book_note(col, candidate=None, tags=("testing", "testing::intro"), **fields):
    note = col.new_note(col.models.by_name("Cloze-book") or book_model(col))
    values = {
        **render(candidate or rta(), label="ruin of testing", title="Introduction"),
        **fields,
    }
    for name, value in values.items():
        note[name] = value
    note.tags = list(tags)
    col.add_note(note, col.decks.id("english"))
    return note


def attached(collection, book, candidate=None):
    from chinese_frontier.english.collection import attach_book

    note = add_book_note(collection, candidate)
    attach_book(collection, book, "testing")
    return collection.get_note(note.id)


def test_attaching_a_book_adopts_its_parseable_notes(collection, book):
    from chinese_frontier.english.collection import TAG, attach_book, settings

    good = add_book_note(collection)
    edited = add_book_note(collection, Text="my own {{c1::cloze}}")
    elsewhere = add_book_note(collection, rta(passage="Not in the «[[ṛta]]» book."))
    untagged = add_book_note(collection, tags=())
    result = attach_book(collection, book, "testing")
    assert result.adopted == [good.id]
    assert {nid for nid, _why in result.skipped} == {edited.id, elsewhere.id}
    assert TAG in collection.get_note(good.id).tags
    for other in (edited, elsewhere, untagged):
        assert TAG not in collection.get_note(other.id).tags
    assert settings(collection)["books"]["testing"] == {
        "title": "The Ruin of Testing",
        "author": "A. Author",
        "tag": "testing",
        "label": "ruin of testing",
    }


def test_attaching_a_book_with_no_matching_notes_is_refused(collection, book):
    from chinese_frontier.english.collection import attach_book

    add_book_note(collection, tags=("other",))
    with pytest.raises(ValueError):
        attach_book(collection, book, "testing")


def test_feedback_holds_the_note_and_keeps_the_learners_suspensions(collection, book):
    from chinese_frontier.english.collection import (
        HOLD_TAG,
        held_notes,
        record_feedback,
        release_hold,
        settings,
    )

    note = attached(collection, book)
    term_card, meaning_card = sorted(note.cards(), key=lambda c: c.ord)
    collection.sched.suspend_cards([meaning_card.id])
    result = record_feedback(collection, note.id, answered="dharma", note="too easy")
    assert not result.handed_over
    after = collection.get_note(note.id)
    assert HOLD_TAG in after.tags
    assert {c.queue for c in after.cards()} == {-1}
    record = settings(collection)["notes"][str(note.id)]
    assert record["held"] == [term_card.id]
    assert record["feedback"][0]["answered"] == "dharma"
    assert record["feedback"][0]["passage"] == rta().passage
    assert held_notes(collection) == [note.id]
    release_hold(collection, note.id)
    queues = {c.ord: c.queue for c in collection.get_note(note.id).cards()}
    assert queues == {0: 0, 1: -1}
    assert held_notes(collection) == []


def test_feedback_naming_the_cards_own_term_is_refused(collection, book):
    from chinese_frontier.english.collection import record_feedback

    note = attached(collection, book)
    with pytest.raises(ValueError):
        record_feedback(collection, note.id, answered="Ṛta")


def test_feedback_and_its_hold_undo_together(collection, book):
    from chinese_frontier.english.collection import HOLD_TAG, record_feedback, settings

    note = attached(collection, book)
    record_feedback(collection, note.id, answered="dharma")
    collection.undo()
    after = collection.get_note(note.id)
    assert HOLD_TAG not in after.tags
    assert {c.queue for c in after.cards()} == {0}
    assert str(note.id) not in settings(collection)["notes"]


def test_the_fourth_complaint_hands_the_note_over(collection, book):
    from chinese_frontier.english.collection import (
        HOLD_TAG,
        MANUAL_TAG,
        record_feedback,
        release_hold,
    )

    note = attached(collection, book)
    for _ in range(3):
        record_feedback(collection, note.id)
        release_hold(collection, note.id)
    assert record_feedback(collection, note.id).handed_over
    after = collection.get_note(note.id)
    assert MANUAL_TAG in after.tags and HOLD_TAG not in after.tags
    assert {c.queue for c in after.cards()} == {0}


def test_feedback_on_an_edited_note_hands_it_over(collection, book):
    from chinese_frontier.english.collection import MANUAL_TAG, record_feedback

    note = attached(collection, book)
    note["Text"] += " my edit"
    collection.update_note(note)
    assert record_feedback(collection, note.id, answered="dharma").handed_over
    assert MANUAL_TAG in collection.get_note(note.id).tags


def repaired(**changes):
    return rta(
        passage="A second paragraph about the «[[ṛta]]» once more",
        inline_gloss=None,
        page=6,
        **changes,
    )


def test_a_repair_rewrites_the_note_in_place_and_releases_it(collection, book):
    from chinese_frontier.english.collection import (
        HOLD_TAG,
        apply_repair,
        record_feedback,
        repair_job,
        settings,
    )

    note = attached(collection, book)
    card_ids = sorted(c.id for c in note.cards())
    record_feedback(collection, note.id, answered="dharma")
    job = repair_job(collection, note.id, book)
    assert job.candidate.chapter == "introduction"
    assert job.feedback[0]["answered"] == "dharma"
    apply_repair(collection, job, repaired(chapter="introduction"), "Introduction")
    after = collection.get_note(note.id)
    assert after["Text"].startswith(
        "<div>A second paragraph about the <i>{{c1::ṛta::ṛ…}}</i> once more</div>"
    )
    assert after["source"] == "ruin of testing, p. 6 (Introduction)"
    assert sorted(c.id for c in after.cards()) == card_ids
    assert {c.queue for c in after.cards()} == {0}
    assert HOLD_TAG not in after.tags
    entry = settings(collection)["notes"][str(note.id)]["feedback"][0]
    assert entry["repaired"]["passage"] == repaired().passage


def test_a_repair_into_another_chapter_moves_the_chapter_tag(collection, book):
    from chinese_frontier.english.collection import (
        apply_repair,
        record_feedback,
        repair_job,
    )

    note = attached(collection, book)
    record_feedback(collection, note.id)
    job = repair_job(collection, note.id, book)
    moved = rta(
        term="tricoteuses",
        headword="tricoteuses",
        lang="French",
        chapter="chapter1",
        page=7,
        passage="The dancers were «[[tricoteuses]]» of a sort.",
        inline_gloss=None,
    )
    apply_repair(collection, job, moved, "The Grand Ball")
    tags = collection.get_note(note.id).tags
    assert "testing::ch01" in tags and "testing::intro" not in tags


def test_a_repair_of_a_note_changed_since_is_dropped(collection, book):
    from chinese_frontier.english.collection import (
        apply_repair,
        record_feedback,
        repair_job,
    )

    note = attached(collection, book)
    record_feedback(collection, note.id)
    job = repair_job(collection, note.id, book)
    record_feedback(collection, note.id, note="again")
    assert apply_repair(collection, job, repaired(chapter="introduction"), "x") is None
    assert collection.get_note(note.id)["Text"] == note["Text"]


def test_failed_repairs_keep_lessons_then_hand_over(collection, book):
    from chinese_frontier.english.collection import (
        MANUAL_TAG,
        record_failure,
        record_feedback,
        repair_job,
        settings,
    )

    note = attached(collection, book)
    record_feedback(collection, note.id)
    for attempt in range(3):
        job = repair_job(collection, note.id, book)
        assert job.lessons == tuple(f"no {i}" for i in range(attempt))
        result = record_failure(collection, job, f"no {attempt}")
    assert result.handed_over
    after = collection.get_note(note.id)
    assert MANUAL_TAG in after.tags
    assert {c.queue for c in after.cards()} == {0}
    assert settings(collection)["notes"][str(note.id)]["handed_over"] == "no 2"


# Repair


class FakeGenerator:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.prompts = []

    def request(self, prompt, schema):
        if budget := getattr(self, "budget", None):
            budget.spend()
        self.prompts.append((prompt, schema))
        return self.replies.pop(0)

    def __call__(self, config, _stop):
        """Stands in for CliGenerator, spending the batch's call budget like it."""
        from chinese_frontier.providers import CALL_BUDGET

        self.budget = config[CALL_BUDGET]
        return self


def job(book, *feedback, lessons=()):
    from chinese_frontier.english.collection import Job

    return Job(
        1,
        book.slug,
        rta(),
        "ruin of testing",
        "Introduction",
        tuple(feedback) or ({"answered": "dharma", "note": "too easy"},),
        tuple(lessons),
        ("", "", ""),
    )


def written(**changes):
    data = repaired().stored()
    for key in ("chapter", "page"):
        data.pop(key)
    return {
        "verdict": "revise",
        "candidate": {**data, **changes},
        "competitors": ["dharma: the passage says order, not duty"],
        "reason": "",
    }


APPROVED = {
    "alternatives": [{"answer": "dharma", "fits": False, "why": "duty, not order"}],
    "problems": [],
    "approved": True,
}


def test_the_writer_sees_the_feedback_and_every_passage_with_the_term(book):
    from chinese_frontier.english.generation import writer_prompt

    prompt = writer_prompt(job(book, lessons=("rta also fits",)), book)
    assert 'answered "dharma" instead; said: too easy' in prompt
    assert 'must rule out: "dharma"' in prompt
    assert "- rta also fits" in prompt
    assert "[introduction, p. 5]" in prompt
    assert "A second paragraph ⟨p6⟩" not in prompt
    assert "A second paragraph about the «ṛta» once more" in prompt
    assert "The court kept its «[ṛ…]», the order" in prompt


def test_a_term_across_italic_runs_finds_its_other_passages(book):
    from chinese_frontier.english.generation import _excerpts

    c = rta(
        term="stoicheīa toū» «kósmou",
        headword="stoicheîa toû kósmou",
        chapter="chapter1",
        passage="He spoke of «[[stoicheīa toū» «kósmou]]» & more.",
    )
    assert any("stoicheīa" in e.text for e in _excerpts(book, c))


def test_an_approved_repair_is_placed_in_the_book(book):
    from chinese_frontier.english.generation import Repaired, repair

    generator = FakeGenerator(written(), APPROVED)
    result = repair(generator, job(book), book)
    assert isinstance(result, Repaired)
    assert result.candidate == repaired(chapter="introduction")
    assert result.title == "Introduction"
    review_prompt = generator.prompts[1][0]
    assert 'The learner answered "dharma"' in review_prompt
    assert "A second paragraph about the «[ṛ…]» once more" in review_prompt


def test_a_card_failing_the_checks_gets_one_retry(book):
    from chinese_frontier.english.generation import Repaired, repair

    generator = FakeGenerator(
        written(passage="A paraphrase of the «[[ṛta]]»"), written(), APPROVED
    )
    assert isinstance(repair(generator, job(book), book), Repaired)
    assert "passage is not verbatim from the book" in generator.prompts[1][0]
    generator = FakeGenerator(
        written(passage="A paraphrase of the «[[ṛta]]»"),
        written(passage="Still «[[ṛta]]» invented"),
    )
    result = repair(generator, job(book), book)
    assert "failed checks" in result.reason and len(generator.prompts) == 2


def test_the_reviewer_must_test_the_reported_word(book):
    from chinese_frontier.english.generation import Failed, repair

    review = {
        **APPROVED,
        "alternatives": [{"answer": "rita", "fits": False, "why": ""}],
    }
    result = repair(FakeGenerator(written(), review), job(book), book)
    assert isinstance(result, Failed)
    assert result.reason == "the reviewer did not test dharma"


def test_a_fitting_alternative_rejects_the_repair(book):
    from chinese_frontier.english.generation import Failed, repair

    review = {
        **APPROVED,
        "alternatives": [{"answer": "Dharma", "fits": True, "why": "order too"}],
    }
    result = repair(FakeGenerator(written(), review), job(book), book)
    assert result == Failed("Dharma also fits: order too")


def test_a_dropped_card_gives_up_at_once(book):
    from chinese_frontier.english.generation import Failed, repair

    reply = {**written(), "verdict": "drop", "reason": "every passage glosses it"}
    assert repair(FakeGenerator(reply), job(book), book) == Failed(
        "every passage glosses it", True
    )


def test_a_repair_into_another_chapter_takes_that_chapters_title(book):
    from chinese_frontier.english.generation import repair

    reply = written(
        term="tricoteuses",
        headword="tricoteuses",
        passage="The dancers were «[[tricoteuses]]» of a sort.",
    )
    review = {
        **APPROVED,
        "alternatives": [{"answer": "dharma", "fits": False, "why": ""}],
    }
    result = repair(FakeGenerator(reply, review), job(book), book)
    assert (result.candidate.chapter, result.candidate.page) == ("chapter1", 7)
    assert result.title == "The Grand Ball"


# Runtime


@pytest.fixture
def controller(monkeypatch, collection, book, tmp_path):
    """An English controller whose operations run at once on the test collection."""
    from chinese_frontier.english import runtime

    config = {"provider": "claude", "max_calls_per_day": 150, "english": {}}
    monkeypatch.setattr(runtime, "FOLDER", tmp_path / "user_files")
    book.save(tmp_path / "user_files" / "books")

    class ImmediateOp:
        def __init__(self, parent, op):
            self.error = None
            try:
                self.result = op(collection)
            except Exception as exc:
                self.error = exc

        def success(self, done):
            if self.error is None:
                done(self.result)
            return self

        def failure(self, f):
            if self.error is not None:
                f(self.error)
            return self

        def run_in_background(self, **_kwargs):
            pass

    def run_in_background(work, done, uses_collection=True):
        from concurrent.futures import Future

        future = Future()
        try:
            future.set_result(work())
        except BaseException as exc:
            future.set_exception(exc)
        done(future)

    monkeypatch.setattr(
        runtime,
        "mw",
        SimpleNamespace(
            col=collection,
            addonManager=SimpleNamespace(getConfig=lambda _m: config),
            taskman=SimpleNamespace(run_in_background=run_in_background),
        ),
    )
    monkeypatch.setattr(runtime, "CollectionOp", ImmediateOp)
    monkeypatch.setattr(runtime, "tooltip", lambda *_a, **_k: None)
    c = runtime.Controller()
    c.later = lambda seconds: None
    return c


def menu_labels(controller, card):
    labels = []
    menu = SimpleNamespace(
        addAction=lambda label: (
            labels.append(label)
            or SimpleNamespace(triggered=SimpleNamespace(connect=lambda _f: None))
        )
    )
    controller.reviewer_menu(SimpleNamespace(card=card), menu)
    return labels


def test_the_reviewer_menu_offers_feedback_on_adopted_notes_only(
    controller, collection, book
):
    note = attached(collection, book)
    other = add_book_note(collection, tags=("unrelated",))
    assert menu_labels(controller, note.cards()[0]) == ["Fix this sentence..."]
    assert menu_labels(controller, other.cards()[0]) == []


def test_feedback_from_the_reviewer_runs_a_repair_that_lands(
    controller, collection, book, monkeypatch
):
    from chinese_frontier.english import runtime
    from chinese_frontier.english.collection import HOLD_TAG

    note = attached(collection, book)
    generator = FakeGenerator(written(), APPROVED)
    monkeypatch.setattr(runtime, "CliGenerator", generator)
    controller.submit_feedback(note.id, answered="dharma", note="")
    after = collection.get_note(note.id)
    assert "A second paragraph about the" in after["Text"]
    assert HOLD_TAG not in after.tags
    assert {c.queue for c in after.cards()} == {0}
    assert 'The learner answered "dharma"' in generator.prompts[1][0]
    assert controller.calls_left() == 18


def test_english_has_its_own_daily_call_cap(controller, collection, book, monkeypatch):
    from chinese_frontier.english import runtime
    from chinese_frontier.english.collection import HOLD_TAG

    controller.spend(18, collection.sched.today)
    note = attached(collection, book)
    monkeypatch.setattr(
        runtime, "CliGenerator", lambda _c, _s: pytest.fail("no call over the cap")
    )
    controller.submit_feedback(note.id, answered="dharma", note="")
    assert HOLD_TAG in collection.get_note(note.id).tags


def test_a_failed_repair_waits_before_the_next_attempt(
    controller, collection, book, monkeypatch
):
    from chinese_frontier.english import runtime
    from chinese_frontier.english.collection import settings

    note = attached(collection, book)
    review = {
        **APPROVED,
        "alternatives": [{"answer": "dharma", "fits": True, "why": "x"}],
    }
    generator = FakeGenerator(written(), review)
    monkeypatch.setattr(runtime, "CliGenerator", generator)
    controller.submit_feedback(note.id, answered="dharma", note="")
    record = settings(collection)["notes"][str(note.id)]
    assert record["attempts"] == 1 and record["lessons"] == ["dharma also fits: x"]
    assert generator.replies == []
    controller.kick()  # waiting for retry_after, so no new calls
    assert len(generator.prompts) == 2


def test_the_reviewer_listing_the_cards_own_term_does_not_reject_it(book):
    from chinese_frontier.english.generation import Repaired, repair

    review = {
        **APPROVED,
        "alternatives": APPROVED["alternatives"]
        + [{"answer": "Ṛta", "fits": True, "why": "This is the target term."}],
    }
    assert isinstance(
        repair(FakeGenerator(written(), review), job(book), book), Repaired
    )


def test_the_reviewer_sees_the_book_around_the_passage_and_is_told_it_is_verbatim(
    book,
):
    from chinese_frontier.english.generation import reviewer_prompt

    prompt = reviewer_prompt(job(book), repaired(chapter="introduction"), book)
    assert "already been checked by code to be verbatim" in prompt
    assert "Nobody spoke of it at dinner." in prompt
    assert "only on the back" in prompt


# Review findings


def test_a_held_note_whose_feedback_record_is_gone_is_not_repaired(collection, book):
    from chinese_frontier.english.collection import (
        CONFIG,
        record_feedback,
        repair_job,
        settings,
    )

    note = attached(collection, book)
    record_feedback(collection, note.id, answered="dharma")
    # Another device's config write won the sync; the held tag still arrived.
    collection.set_config(CONFIG, {**settings(collection), "notes": {}})
    assert repair_job(collection, note.id, book) is None


def test_a_repair_for_withdrawn_feedback_is_dropped(collection, book):
    from chinese_frontier.english.collection import (
        apply_repair,
        record_feedback,
        repair_job,
    )

    note = attached(collection, book)
    record_feedback(collection, note.id, answered="foo")
    job = repair_job(collection, note.id, book)
    collection.undo()
    record_feedback(collection, note.id, answered="bar")
    assert apply_repair(collection, job, repaired(chapter="introduction"), "x") is None


def test_markup_in_a_cue_or_term_is_rejected(book):
    assert problems(rta(cue="<b>ṛ</b>"), book)
    assert problems(rta(cue="ṛ & co"), book)


def test_a_failed_attach_keeps_the_stored_book(
    controller, collection, book, tmp_path, monkeypatch
):
    from chinese_frontier.english import runtime

    class ImmediateQuery:
        def __init__(self, parent, op, success):
            self.op, self.done = op, success

        def failure(self, f):
            self.fail = f
            return self

        def without_collection(self):
            return self

        def run_in_background(self, **_kwargs):
            self.done(self.op(None))

    warnings = []
    monkeypatch.setattr(runtime, "QueryOp", ImmediateQuery)
    monkeypatch.setattr(runtime, "showWarning", warnings.append)
    stored = runtime.FOLDER / "books" / "testing.json"
    before = stored.read_text(encoding="utf-8")
    other = tmp_path / "other.epub"
    make_epub(other)
    add_book_note(collection, tags=("unrelated",))
    controller.attach(other, "nothing-has-this-tag", slug="testing")
    assert stored.read_text(encoding="utf-8") == before
    assert warnings


# In the shell's aqt, attaching asks for the path and tag in text dialogs.
SHELL_ATTACH = """
from types import SimpleNamespace
from chinese_frontier.english import runtime
asked, attached = [], []
runtime.QInputDialog.getText = staticmethod(
    lambda parent, title, label, *a, **k: asked.append(label)
    or (("~/book.epub" if "epub" in label else "kasch"), True)
)
runtime.mw = SimpleNamespace(col=object())
c = runtime.Controller()
c.attach = lambda path, tag: attached.append((path.name, tag))
c.attach_dialog()
assert attached == [("book.epub", "kasch")], (asked, attached)
"""


def test_the_add_on_loads_in_anki_shells_plugin_host():
    """The shell's plugin host has its own aqt: an English import it lacks
    would fail the whole add-on there, Chinese and French included."""
    import os
    import subprocess

    repo = Path(__file__).resolve().parents[2]
    paths = [str(p) for p in sys.path if p.endswith(("out/pylib", "out/qt"))]
    paths += [str(repo / "pylib"), str(repo / "addons")]
    shim = repo / "shell" / "plugin_host"
    result = subprocess.run(
        [sys.executable, "-c", SHELL_ATTACH],
        env={**os.environ, "PYTHONPATH": os.pathsep.join([str(shim), *paths])},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-500:]
