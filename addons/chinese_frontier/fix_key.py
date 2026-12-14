# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html
"""One reviewer key opens the reviewed card's "Fix this sentence..." (or
"Make a sentence for this word...") dialog, whichever language owns the card.

Each language registers its fix_action, which the reviewer menu uses too, so
the key opens exactly what the menu offers."""

from __future__ import annotations

from typing import Any, Callable

KEY = "x"

# card -> (menu label, open the dialog), or None when the card has no fix
FixAction = Callable[[Any], "tuple[str, Callable[[], None]] | None"]
_actions: list[FixAction] = []


def register(action: FixAction) -> None:
    _actions.append(action)


def open_for(card: Any) -> bool:
    """Open the first registered language's fix for the card."""
    for action in _actions:
        if found := action(card):
            found[1]()
            return True
    return False


def add_shortcut(state: str, shortcuts: list[tuple[str, Callable]]) -> None:
    if state == "review":
        shortcuts.append((KEY, _open_for_reviewed_card))


def _open_for_reviewed_card() -> None:
    from aqt import mw

    if mw and mw.col and mw.reviewer.card:
        open_for(mw.reviewer.card)


def install() -> None:
    from aqt import gui_hooks

    gui_hooks.state_shortcuts_will_change.append(add_shortcut)
