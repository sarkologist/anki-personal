# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html
from __future__ import annotations

import ast
import inspect
import re
import sys
import textwrap
from pathlib import Path

import pytest

from anki.collection import Collection

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "addons"))
from chinese_frontier import deck_stats  # noqa: E402
from chinese_frontier.charts import (  # noqa: E402
    AUDIT_MESSAGES,
    charts_html,
    reason_label,
    writer_theme,
)
from chinese_frontier.telemetry import observe  # noqa: E402


def decision(store, day, stage, outcome, reason=""):
    observe(
        store,
        {"type": "decision", "stage": stage, "outcome": outcome, "reason": reason},
        day,
    )


def call(store, day, i, phase, prompt_chars, elapsed, status="ok"):
    observe(
        store,
        {
            "type": "call",
            "call_id": f"c{i}",
            "phase": phase,
            "finished": True,
            "started_at": 1000 + i,
            "prompt_chars": prompt_chars,
            "elapsed_seconds": elapsed,
            "status": status,
        },
        day,
    )


def sample() -> dict:
    store: dict = {}
    observe(store, {"type": "batch", "attempted": 100, "approved": 1}, 8)
    observe(store, {"type": "batch", "attempted": 6, "approved": 2}, 10)
    observe(store, {"type": "batch", "attempted": 3, "approved": 0}, 10)
    observe(
        store,
        {"type": "batch", "attempted": 1, "approved": 0, "outcome": "error"},
        10,
    )
    for _ in range(3):
        decision(store, 10, "writer", "empty", "No established article le/la.")
    decision(store, 10, "writer", "empty", "Needs a word for a knife.")
    decision(store, 10, "writer", "empty", "The sense is unclear.")
    decision(store, 10, "validation", "rejected", "Missing context verb analysis: lui")
    decision(store, 10, "validation", "rejected", "Missing context verb analysis: plus")
    decision(store, 8, "audit", "rejected", "Another word also fits the blank.")
    decision(store, 10, "audit", "rejected", "Approval must cite visible French")
    decision(store, 10, "runtime", "error", "boom")
    call(store, 10, 1, "Writing sentences", 53_000, 30.5)
    call(store, 10, 2, "Checking alternative answers", 9_000, 12.0)
    call(store, 10, 3, "Writing sentences", 120_000, 60.0, status="timeout")
    call(store, 10, 4, "Selecting targets", 4_000, 5.0)
    return store


def test_yield_per_day_labels_relative_days_and_rates():
    html = charts_html(sample(), {"day": 10})
    assert "today · attempted: 10</title>" in html
    assert "today · approved: 2</title>" in html
    assert "-2 · attempted: 100</title>" in html
    assert ">20% approved</text>" in html and ">1% approved</text>" in html
    assert "Cumulative approval yield: 3/110 (3%)" in html
    assert "share of that day&#x27;s attempts that passed the audit" in html


def test_daily_charts_share_days_even_without_attempts():
    store = sample()
    decision(store, 9, "writer", "empty", "Needs a word.")
    yields, losses = charts_html(store, {"day": 10}).split("<section>")[2:4]
    assert ">-1</text>" in yields and ">-1</text>" in losses
    assert "no attempts</text>" in yields


def test_losses_per_day_stack_rejection_kinds_with_legend():
    html = charts_html(sample(), {"day": 10})
    assert "today · empty writer proposals: 5</title>" in html
    assert "today · validation rejections: 2</title>" in html
    assert "-2 · audit rejections: 1</title>" in html
    assert "today · runtime failures: 1</title>" in html
    assert 'class="legend"' in html


def test_recent_batches_mark_errors():
    html = charts_html(sample(), {"day": 10})
    assert html.count('class="mark"') >= 2  # error batch and timeout call
    assert "batch 4 · error" in html


def test_writer_prompt_size_reports_latest_and_max_in_start_order():
    html = charts_html(sample(), {"day": 10})
    assert "Latest 120k chars · max 120k chars · 2 writer calls" in html
    assert "call 1 · input characters: 53,000</title>" in html
    assert "call 4 · Selecting targets: 5.0s</title>" in html
    assert "call 3 · timeout" in html


def test_rejection_reasons_group_suffixes_and_substantive_audits():
    assert reason_label("validation", "Missing context verb analysis: lui") == (
        "Missing context verb analysis"
    )
    assert reason_label("audit", "Another word also fits.") == (
        "Audit: substantive rejection"
    )
    assert reason_label("audit", AUDIT_MESSAGES[0]) == AUDIT_MESSAGES[0]
    assert len(reason_label("validation", "x" * 200)) == 60
    html = charts_html(sample(), {"day": 10})
    assert "Missing context verb analysis: 2</title>" in html


def test_writer_themes_are_keyword_buckets():
    assert writer_theme("No established article le/la.") == "articles/pronouns missing"
    assert writer_theme("Needs a word for a knife.") == "vocabulary missing"
    assert writer_theme("The sense is unclear.") == "sense/other"
    html = charts_html(sample(), {"day": 10})
    assert "articles/pronouns missing: 3</title>" in html


def test_audit_messages_cover_every_fixed_validate_review_error():
    from chinese_frontier.french.generation import validate_review

    source = textwrap.dedent(inspect.getsource(validate_review))
    # A message with details appended is labelled by its fixed prefix.
    raised = {
        getattr(node.args[0], "left", node.args[0]).value.removesuffix(": ")
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and getattr(node.func, "id", "") == "ValidationError"
    }
    assert raised and raised <= set(AUDIT_MESSAGES)


def test_empty_store_renders_no_data_for_every_chart():
    html = charts_html({}, {})
    assert html.count("no data yet") == html.count("<section>") == 8
    assert "<script" not in html.lower() and "http" not in html


def test_untrusted_reasons_are_escaped():
    store: dict = {}
    decision(store, 10, "validation", "rejected", "<script>alert(1)</script>")
    decision(store, 10, "writer", "empty", "<img src=x onerror=alert(1)>")
    html = charts_html(store, {"day": 10})
    assert "<script" not in html and "<img" not in html
    assert "&lt;script&gt;" in html


def test_dark_mode_changes_only_colours():
    light = charts_html(sample(), {"day": 10})
    dark = charts_html(sample(), {"day": 10}, dark=True)
    assert light != dark
    strip = lambda s: re.sub(r"#[0-9a-f]{6}", "", s)  # noqa: E731
    assert strip(light) == strip(dark)


def test_coverage_chart_shows_established_share_of_each_level():
    state = {
        "coverage": {
            "scale": "CEFR level",
            "levels": [["A1", 447, 1361], ["B2", 112, 4891]],
            "frequency": [["Top 1000", 404, 1000]],
        }
    }
    coverage = charts_html({}, state).split("<section>")[1]
    assert "Established words by CEFR level" in coverage
    assert "A1" in coverage and "447 / 1361 (33%)" in coverage
    assert "Top 1000" in coverage and "404 / 1000 (40%)" in coverage


# The Stats window's section (deck_stats_will_render_content)
##################################################################

HSK = {"scale": "HSK level", "levels": [["HSK 1", 120, 150], ["HSK 2", 40, 150]]}
CEFR = {
    "scale": "CEFR level",
    "levels": [["A1", 447, 1361]],
    "frequency": [["Top 1000", 404, 1000]],
}


@pytest.fixture
def languages(tmp_path):
    """Languages::Chinese and Languages::French set up in each language's
    Frontier settings, an unrelated deck, and a note in each."""
    col = Collection(str(tmp_path / "test.anki2"))
    ids = {
        name: col.decks.id(name)
        for name in ("Languages::Chinese", "Languages::French", "Other")
    }
    for did in ids.values():
        note = col.new_note(col.models.by_name("Basic"))
        note["Front"] = "front"
        col.add_note(note, did)
    col.set_config("chineseFrontier", {"deck_id": ids["Languages::Chinese"]})
    col.set_config("frenchFrontier", {"deck_id": ids["Languages::French"]})
    coverage = {"chineseFrontier": HSK, "frenchFrontier": CEFR}
    yield col, ids, coverage
    col.close()


def stats(col, coverage, search):
    known = [
        deck_stats.Language(
            "Chinese Frontier", "chineseFrontier", lambda: coverage["chineseFrontier"]
        ),
        deck_stats.Language(
            "French Frontier", "frenchFrontier", lambda: coverage["frenchFrontier"]
        ),
    ]
    return "".join(deck_stats.sections(col, search, known))


def test_a_chinese_deck_shows_hsk_levels_only(languages):
    col, _ids, coverage = languages
    html = stats(col, coverage, 'deck:"Languages::Chinese"')
    assert "Established words by HSK level" in html and "120 / 150 (80%)" in html
    assert "CEFR" not in html


def test_a_french_deck_shows_cefr_levels_and_frequency_bands(languages):
    col, _ids, coverage = languages
    html = stats(col, coverage, 'deck:"Languages::French"')
    assert "Established words by CEFR level" in html
    assert "447 / 1361 (33%)" in html and "Top 1000" in html
    assert "HSK" not in html


def test_a_parent_of_both_shows_both(languages):
    col, _ids, coverage = languages
    html = stats(col, coverage, "deck:Languages")
    assert "HSK level" in html and "CEFR level" in html


def test_another_deck_shows_nothing(languages):
    col, _ids, coverage = languages
    assert stats(col, coverage, "deck:Other") == ""


def test_the_current_deck_is_the_collections(languages):
    col, ids, coverage = languages
    col.decks.select(ids["Languages::French"])
    assert "CEFR level" in stats(col, coverage, "deck:current")
    col.decks.select(ids["Other"])
    assert stats(col, coverage, "deck:current") == ""


def test_the_whole_collection_shows_every_language(languages):
    col, _ids, coverage = languages
    html = stats(col, coverage, "")
    assert "HSK level" in html and "CEFR level" in html


def test_chinese_vocabulary_decks_count_as_chinese(languages):
    col, ids, coverage = languages
    settings = col.get_config("chineseFrontier")
    col.set_config(
        "chineseFrontier", settings | {"vocabulary_deck_ids": [ids["Other"]]}
    )
    assert "HSK level" in stats(col, coverage, "deck:Other")


def test_a_language_without_a_deck_shows_nothing(languages):
    col, _ids, coverage = languages
    col.remove_config("frenchFrontier")
    assert stats(col, coverage, "").count("<section") == 1


def test_before_the_first_scan_a_line_says_so(languages):
    col, _ids, coverage = languages
    coverage["chineseFrontier"] = {}
    html = stats(col, coverage, 'deck:"Languages::Chinese"')
    assert "<svg" not in html
    assert "Chinese Frontier" in html and "scan" in html


def test_an_invalid_search_shows_nothing(languages):
    col, _ids, coverage = languages
    assert stats(col, coverage, "deck:(") == ""


def test_the_section_takes_the_pages_text_colour():
    html = deck_stats.section(CEFR)
    assert "currentColor" in html
    assert not re.search(r"(?<![\w-])color:\s*#", html)


def test_installs_only_where_the_hook_exists():
    class Hook(list):
        pass

    shell_hooks = type("GuiHooks", (), {"deck_stats_will_render_content": Hook()})
    assert deck_stats.install(shell_hooks, lambda: None, [])
    assert len(shell_hooks.deck_stats_will_render_content) == 1
    # Qt Anki loads the same add-on folder; its gui_hooks have no such hook
    assert not deck_stats.install(object(), lambda: None, [])


def test_an_unbalanced_search_cant_escape_to_other_decks(languages):
    col, _ids, coverage = languages
    assert stats(col, coverage, "deck:Other) OR (deck:Other") == ""


def test_a_failing_language_is_skipped_and_stays_installed(languages):
    col, _ids, coverage = languages

    class Hook(list):
        pass

    hooks = type("GuiHooks", (), {"deck_stats_will_render_content": Hook()})

    def broken():
        raise RuntimeError("collection busy")

    known = [
        deck_stats.Language("Chinese Frontier", "chineseFrontier", broken),
        deck_stats.Language(
            "French Frontier", "frenchFrontier", lambda: coverage["frenchFrontier"]
        ),
    ]
    deck_stats.install(hooks, lambda: col, known)
    content = type("Content", (), {"search": "", "sections": []})()
    for render in hooks.deck_stats_will_render_content:
        render(content)
    assert len(content.sections) == 1 and "CEFR level" in content.sections[0]
