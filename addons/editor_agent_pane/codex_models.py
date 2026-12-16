# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from concurrent.futures import Future
from time import monotonic
from typing import TYPE_CHECKING
from weakref import WeakMethod

from .codex_client import resolve_codex_path

if TYPE_CHECKING:
    from aqt.taskman import TaskManager


def discover_codex_models(codex_path: str) -> tuple[str, ...] | None:
    """The selectable model IDs, in Codex's catalogue order."""
    try:
        result = subprocess.run(
            [codex_path, "debug", "models"],
            capture_output=True,
            check=True,
            timeout=10,
        )
        catalogue = json.loads(result.stdout)["models"]
        if not isinstance(catalogue, list):
            return None
        return tuple(
            dict.fromkeys(
                model["slug"]
                for model in catalogue
                if model.get("visibility") == "list" and model["slug"]
            )
        )
    except (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
    ):
        return None


class CodexModelCatalogue:
    """Share recent results and in-flight lookups between both pickers."""

    def __init__(self) -> None:
        self._models: dict[str, tuple[str, ...]] = {}
        self._checked_at: dict[str, float] = {}
        self._pending: dict[str, set[WeakMethod]] = {}

    def models(self, configured_path: str) -> tuple[str, ...] | None:
        return self._models.get(resolve_codex_path(configured_path))

    def refresh(
        self,
        configured_path: str,
        taskman: TaskManager,
        on_update: Callable[[str], None],
    ) -> None:
        path = resolve_codex_path(configured_path)
        checked_at = self._checked_at.get(path)
        if checked_at is not None and monotonic() - checked_at < 60:
            return
        callback = WeakMethod(on_update)
        if path in self._pending:
            self._pending[path].add(callback)
            return
        self._pending[path] = {callback}

        def on_done(future: Future[tuple[str, ...] | None]) -> None:
            callbacks = self._pending.pop(path)
            self._checked_at[path] = monotonic()
            models = future.result()
            if models is None or models == self._models.get(path):
                return
            self._models[path] = models
            for ref in callbacks:
                if update := ref():
                    update(path)

        taskman.run_in_background(
            lambda: discover_codex_models(path), on_done, uses_collection=False
        )


codex_model_catalogue = CodexModelCatalogue()
