# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html
"""The reviewer key that opens a card's "Fix this sentence..." dialog."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "addons"))
from chinese_frontier import fix_key  # noqa: E402


@pytest.fixture
def actions(monkeypatch) -> list:
    registered: list = []
    monkeypatch.setattr(fix_key, "_actions", registered)
    return registered


def test_the_key_is_bound_only_while_reviewing():
    review: list = []
    fix_key.add_shortcut("review", review)
    assert [keys for keys, _callback in review] == [fix_key.KEY]
    overview: list = []
    fix_key.add_shortcut("overview", overview)
    assert overview == []


def test_the_key_opens_the_fix_of_the_language_that_owns_the_card(actions):
    opened = []
    fix_key.register(lambda card: None)
    fix_key.register(lambda card: ("Fix this sentence...", lambda: opened.append(card)))
    fix_key.register(
        lambda card: ("Fix this sentence...", lambda: opened.append("late"))
    )
    assert fix_key.open_for("card") is True
    assert opened == ["card"]


def test_the_key_does_nothing_on_a_card_without_a_fix(actions):
    fix_key.register(lambda card: None)
    assert fix_key.open_for("card") is False
