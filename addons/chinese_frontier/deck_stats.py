# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html
"""Established words by level on the native shell's Stats window, for each
language whose Frontier decks hold cards the page's search finds. The
coverage is the last scan's (the Charts tab's), never recomputed here."""

from __future__ import annotations

import traceback
from dataclasses import dataclass
from html import escape
from typing import Any, Callable

from .charts import coverage_chart
from .notes import _descendants

# The settings' deck lists, as the scans read them: the language's deck,
# then (Chinese only) extra source and vocabulary decks, each with children.
DECK_LISTS = ("source_deck_ids", "vocabulary_deck_ids")

# Scoped to the section's shadow root on the stats page; the text takes the
# page's colour, and the bars' mid-tone fills read on light and dark.
STYLE = """<style>
section { margin: 0; }
h3 { margin: 8px 0 2px; font-size: 1.1em; }
p { margin: 2px 0 6px; }
.caption, .empty { opacity: 0.7; font-size: 12px; }
svg { max-width: 100%; height: auto; }
svg text { fill: currentColor; font-size: 10px; }
</style>"""


@dataclass(frozen=True)
class Language:
    name: str
    # The collection config holding its settings (`deck_id`, ...).
    settings_key: str
    # The last scan's coverage, {} before one.
    coverage: Callable[[], dict[str, Any]]


def decks(col: Any, settings_key: str) -> set[int]:
    """The decks the language's scan reads."""
    settings = col.get_config(settings_key, {}) or {}
    roots = [settings.get("deck_id", 0)]
    for key in DECK_LISTS:
        roots += settings.get(key, [])
    all_decks = {int(d["id"]): d for d in col.decks.all()}
    found: set[int] = set()
    for root in roots:
        if int(root) in all_decks:
            found |= _descendants(all_decks, int(root))
    return found


def finds_cards_in(col: Any, search: str, deck_ids: set[int]) -> bool:
    from anki.errors import SearchError

    if not deck_ids:
        return False
    decks = "did:" + ",".join(map(str, sorted(deck_ids)))
    try:
        # each part parsed on its own, so the search can't escape a group
        return bool(col.find_cards(col.build_search_string(search, decks)))
    except SearchError:
        # the page shows the search's error itself
        return False


def section(coverage: dict[str, Any], name: str = "") -> str:
    if not coverage:
        return (
            f'{STYLE}<p class="empty">{escape(name)}: word coverage shows here '
            "after its first scan.</p>"
        )
    note = (
        f'<p class="caption">For all of {escape(name)}&#x27;s decks.</p>'
        if name
        else ""
    )
    return STYLE + coverage_chart({"coverage": coverage}) + note


def sections(col: Any, search: str, languages: list[Language]) -> list[str]:
    """A language that fails (a busy collection, odd settings) is left out
    and logged, so the others still show and the hook stays installed."""
    found = []
    for language in languages:
        try:
            if finds_cards_in(col, search, decks(col, language.settings_key)):
                found.append(section(language.coverage(), language.name))
        except Exception:
            print(f"{language.name}: no Stats section:")
            traceback.print_exc()
    return found


def install(
    hooks: Any, collection: Callable[[], Any], languages: list[Language]
) -> bool:
    """Only where `hooks` (aqt.gui_hooks) has the shell's Stats hook: Qt
    Anki loads the same add-on folder."""
    hook = getattr(hooks, "deck_stats_will_render_content", None)
    if hook is None:
        return False

    def render(content: Any) -> None:
        if col := collection():
            content.sections.extend(sections(col, content.search, languages))

    hook.append(render)
    return True
