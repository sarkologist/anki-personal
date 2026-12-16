# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html

import json
import subprocess
import sys
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace

import pytest

ADDONS = Path(__file__).resolve().parents[2] / "addons"
if str(ADDONS) not in sys.path:
    sys.path.insert(0, str(ADDONS))

from editor_agent_pane import codex_models  # noqa: E402
from editor_agent_pane.model_options import model_options_for  # noqa: E402


def test_codex_catalogue_lists_new_visible_models(monkeypatch):
    def run(command, **kwargs):
        assert command == ["/custom/codex", "debug", "models"]
        assert kwargs["timeout"] > 0
        return subprocess.CompletedProcess(
            command,
            0,
            stdout=json.dumps(
                {
                    "models": [
                        {"slug": "future-codex", "visibility": "list"},
                        {"slug": "internal", "visibility": "hide"},
                        {"slug": "older-codex", "visibility": "list"},
                        {"slug": "future-codex", "visibility": "list"},
                    ]
                }
            ),
        )

    monkeypatch.setattr(codex_models.subprocess, "run", run)

    models = codex_models.discover_codex_models("/custom/codex")
    assert model_options_for("codex", "saved-codex", codex_models=models) == (
        ("Codex default", ""),
        ("future-codex", "future-codex"),
        ("older-codex", "older-codex"),
        ("saved-codex", "saved-codex"),
    )


@pytest.mark.parametrize("output", ["invalid JSON", '{"models": null}'])
def test_codex_catalogue_falls_back_on_invalid_output(monkeypatch, output):
    monkeypatch.setattr(
        codex_models.subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(
            command, 0, stdout=output
        ),
    )

    assert codex_models.discover_codex_models("/custom/codex") is None


def test_pickers_share_pending_codex_lookup_and_keep_last_result(monkeypatch):
    catalogue = codex_models.CodexModelCatalogue()
    jobs = []
    taskman = SimpleNamespace(
        run_in_background=lambda task, done, **kwargs: jobs.append((task, done))
    )
    clock = iter((0, 61, 61))
    monkeypatch.setattr(codex_models, "monotonic", lambda: next(clock))
    responses = iter((("future-codex",), None))
    monkeypatch.setattr(
        codex_models, "discover_codex_models", lambda _path: next(responses)
    )

    class Picker:
        def __init__(self):
            self.updates = []

        def update(self, path):
            self.updates.append(catalogue.models(path))

    pane, queue = Picker(), Picker()
    path = "/custom/codex"
    catalogue.refresh(path, taskman, pane.update)
    catalogue.refresh(path, taskman, queue.update)
    assert len(jobs) == 1

    def complete_job():
        task, done = jobs.pop()
        future = Future()
        future.set_result(task())
        done(future)

    complete_job()
    assert pane.updates == queue.updates == [("future-codex",)]

    catalogue.refresh(path, taskman, pane.update)
    complete_job()
    assert catalogue.models(path) == ("future-codex",)
    assert pane.updates == [("future-codex",)]
