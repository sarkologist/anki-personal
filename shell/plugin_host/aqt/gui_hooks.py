# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html

"""Every aqt hook, from the same generated module, plus the shell's own
below; the shell fires the ones listed in aqt.native."""

from __future__ import annotations

import traceback
from collections.abc import Callable
from dataclasses import dataclass, field

from _aqt.hooks import *  # noqa: F403


@dataclass
class DeckStatsContent:
    """The Stats window's add-on sections, for the page's search (as typed:
    "deck:current", "" for the whole collection, or the learner's own)."""

    search: str
    # HTML each, shown below the graphs in a shadow root: its own styles,
    # the page's font and text colour. <script> tags don't run, but inline
    # handlers (onerror, onload) do, so escape any data you put in it.
    sections: list[str] = field(default_factory=list)


class _DeckStatsWillRenderContentHook:
    """The shell's only: Qt Anki has no such hook, so add-ons that also run
    there test for it (`hasattr(gui_hooks, "deck_stats_will_render_content")`).

        def on_deck_stats_will_render_content(content):
            content.sections.append("<section>my html</section>")
    """

    def __init__(self) -> None:
        self._hooks: list[Callable[[DeckStatsContent], None]] = []

    def append(self, callback: Callable[[DeckStatsContent], None]) -> None:
        self._hooks.append(callback)

    def remove(self, callback: Callable[[DeckStatsContent], None]) -> None:
        if callback in self._hooks:
            self._hooks.remove(callback)

    def count(self) -> int:
        return len(self._hooks)

    def __call__(self, content: DeckStatsContent) -> None:
        # unlike the generated hooks, a failing one is logged and kept, and
        # the others' sections still show
        for hook in list(self._hooks):
            try:
                hook(content)
            except Exception:
                print(f"deck_stats_will_render_content: {hook!r} failed:")
                traceback.print_exc()


deck_stats_will_render_content = _DeckStatsWillRenderContentHook()
