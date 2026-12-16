# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import urllib.request
from dataclasses import dataclass
from queue import Empty, Queue
from threading import Thread
from typing import Any, Callable, TextIO

from .agent_log import AgentRunLogger, line_count, text_preview
from .codex_client import (
    PROMPT_TEMPLATE,
    AgentPatch,
    AgentResult,
    AgentStopped,
    _parse_json_object,
    _selection_instructions,
    _snapshot_log_payload,
    _validate_optional_agent_patch,
)
from .patches import EditorSnapshot, MultiCardSnapshot

DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"
OLLAMA_CLI_CANDIDATES = (
    "/opt/homebrew/bin/ollama",
    "/usr/local/bin/ollama",
    "/Applications/Ollama.app/Contents/Resources/ollama",
)

OLLAMA_CONTEXT_INSTRUCTIONS = (
    "You are running as a local Ollama model. You do not have Codex tools, shell "
    "access, web access, or project folder access. Use only the current editor "
    "context JSON, Anki-mediated read-only card lookup results, recent "
    "conversation, selected text, and user request. Do not "
    "claim to have inspected files, run commands, or checked external sources."
)


@dataclass(frozen=True)
class OllamaModelInfo:
    name: str
    size: int | None = None
    digest: str = ""
    modified_at: str = ""
    details: dict[str, Any] | None = None


@dataclass(frozen=True)
class _OllamaProcessResult:
    command: list[str]
    returncode: int
    stdout: str
    stderr: str


@dataclass(frozen=True)
class _OllamaParsedResponse:
    message: str
    message_html: str
    proposals: tuple[AgentPatch, ...]
    empty_patch: bool = False
    card_request: Any = None


StopRequestedCallback = Callable[[], bool]


class OllamaCliAgent:
    def __init__(
        self,
        *,
        ollama_path: str,
        ollama_host: str,
        model: str,
        timeout_seconds: int,
        custom_instructions: str = "",
    ) -> None:
        self.ollama_path = resolve_ollama_path(ollama_path)
        self.ollama_host = normalize_ollama_host(ollama_host)
        self.model = model.strip()
        self.timeout_seconds = timeout_seconds
        self.custom_instructions = custom_instructions.strip()

    def send(
        self,
        *,
        prompt: str,
        snapshot: EditorSnapshot | MultiCardSnapshot,
        project_root: str,
        history: list[tuple[str, str]],
        event_callback: Callable[[dict[str, Any]], None] | None = None,
        run_logger: AgentRunLogger | None = None,
        stop_requested: StopRequestedCallback | None = None,
    ) -> AgentResult:
        del project_root
        del event_callback
        if not self.model:
            raise RuntimeError("Select an Ollama model first.")
        _log_agent_event(
            run_logger,
            "run_start",
            provider="ollama",
            model=self.model,
            timeout_seconds=self.timeout_seconds,
            **_snapshot_log_payload(snapshot),
            prompt_chars=len(prompt),
            history_count=len(history),
            history_user_chars=sum(len(user) for user, _assistant in history),
            history_assistant_chars=sum(len(assistant) for _user, assistant in history),
        )

        command = self._command()
        _log_agent_event(
            run_logger,
            "cli_launch",
            command=_ollama_command_log_payload(command),
        )
        try:
            completed = self._run(
                command,
                self._prompt(prompt, snapshot, history),
                run_logger=run_logger,
                stop_requested=stop_requested,
            )
        except AgentStopped:
            _log_agent_event(run_logger, "run_stopped")
            raise
        except Exception as exc:
            _log_agent_event(
                run_logger,
                "run_failure",
                stage="run",
                error_type=type(exc).__name__,
                error_preview=text_preview(str(exc)),
            )
            raise

        if completed.returncode != 0:
            _log_agent_event(
                run_logger,
                "run_failure",
                stage="cli_exit",
                returncode=completed.returncode,
                stdout_lines=line_count(completed.stdout),
                stderr_lines=line_count(completed.stderr),
                stderr_preview=text_preview(completed.stderr),
            )
            raise RuntimeError(_format_ollama_error(completed))

        try:
            data = _parse_json_object(completed.stdout)
        except Exception as exc:
            _log_agent_event(
                run_logger,
                "run_failure",
                stage="final_json_parse",
                returncode=completed.returncode,
                stdout_lines=line_count(completed.stdout),
                stderr_lines=line_count(completed.stderr),
                output_chars=len(completed.stdout),
                error_type=type(exc).__name__,
                error_preview=text_preview(str(exc)),
            )
            raise

        parsed_response = _parse_ollama_agent_response(
            data,
            snapshot,
            returncode=completed.returncode,
            run_logger=run_logger,
            validation_stage="patch_validation",
        )
        repair_attempted = False
        if parsed_response.empty_patch:
            repair_attempted = True
            _log_agent_event(run_logger, "repair_start", reason="empty_patch")
            try:
                completed = self._run(
                    command,
                    self._repair_prompt(prompt, snapshot, data),
                    run_logger=run_logger,
                    stop_requested=stop_requested,
                )
            except AgentStopped:
                _log_agent_event(run_logger, "run_stopped")
                raise
            except Exception as exc:
                _log_agent_event(
                    run_logger,
                    "run_failure",
                    stage="repair_run",
                    error_type=type(exc).__name__,
                    error_preview=text_preview(str(exc)),
                )
                raise
            if completed.returncode != 0:
                _log_agent_event(
                    run_logger,
                    "run_failure",
                    stage="repair_cli_exit",
                    returncode=completed.returncode,
                    stdout_lines=line_count(completed.stdout),
                    stderr_lines=line_count(completed.stderr),
                    stderr_preview=text_preview(completed.stderr),
                )
                raise RuntimeError(_format_ollama_error(completed))
            try:
                repair_data = _parse_json_object(completed.stdout)
            except Exception as exc:
                _log_agent_event(
                    run_logger,
                    "run_failure",
                    stage="repair_json_parse",
                    returncode=completed.returncode,
                    stdout_lines=line_count(completed.stdout),
                    stderr_lines=line_count(completed.stderr),
                    output_chars=len(completed.stdout),
                    error_type=type(exc).__name__,
                    error_preview=text_preview(str(exc)),
                )
                raise
            parsed_response = _parse_ollama_agent_response(
                repair_data,
                snapshot,
                returncode=completed.returncode,
                run_logger=run_logger,
                validation_stage="repair_patch_validation",
            )

        _log_agent_event(
            run_logger,
            "run_finish",
            returncode=completed.returncode,
            stdout_lines=line_count(completed.stdout),
            stderr_lines=line_count(completed.stderr),
            final_response_present=True,
            message_chars=len(parsed_response.message),
            message_html_chars=len(parsed_response.message_html),
            proposal_count=len(parsed_response.proposals),
            repair_attempted=repair_attempted,
        )
        return AgentResult(
            text=parsed_response.message,
            html=parsed_response.message_html,
            proposals=parsed_response.proposals,
            event_count=0,
            card_request=parsed_response.card_request,
        )

    def _command(self) -> list[str]:
        return [
            self.ollama_path,
            "run",
            self.model,
            "--format",
            "json",
            "--hidethinking",
            "--nowordwrap",
        ]

    def _prompt(
        self,
        prompt: str,
        snapshot: EditorSnapshot | MultiCardSnapshot,
        history: list[tuple[str, str]],
    ) -> str:
        recent_history = history[-6:]
        if recent_history:
            history_text = "\n".join(
                f"User: {user}\nAssistant: {assistant}"
                for user, assistant in recent_history
            )
        else:
            history_text = "(none)"
        return PROMPT_TEMPLATE.format(
            custom_instructions=self.custom_instructions or "(none)",
            context_json=json.dumps(snapshot.as_tool_result(), ensure_ascii=False),
            image_instructions=_ollama_image_instructions(snapshot),
            selection_instructions=_selection_instructions(snapshot),
            history=history_text,
            user_prompt=prompt,
            project_access_instructions=OLLAMA_CONTEXT_INSTRUCTIONS,
        )

    def _repair_prompt(
        self,
        prompt: str,
        snapshot: EditorSnapshot | MultiCardSnapshot,
        previous_response: dict[str, Any],
    ) -> str:
        return f"""Your previous JSON response for the Anki editor pane had a non-null patch object, but that patch contained no field or tag changes and no new notes.

Original user request:
{prompt}

Current editor context is JSON:
{json.dumps(snapshot.as_tool_result(), ensure_ascii=False)}

Previous response JSON:
{json.dumps(previous_response, ensure_ascii=False)}

Return only a corrected JSON object with message, message_html, and patch.
If the user requested a note edit or a new note, patch must contain actual changes:
- patch has summary, note_updates, note_creates, assumptions and questions.
- To edit the current note, give one note_updates entry with note_id,
  notetype_id, non-empty field_updates and tags.
- To add a note, give a note_creates entry with notetype_id, deck_id, every
  field of the note type, and tags.
- Use exact field names from context_json.fields.
- Each field update must contain the full proposed HTML for that field.
- Field update HTML must be an Anki field fragment only. Do not include
  StartFragment/EndFragment comments, <!doctype>, <html>, <head>, or <body>
  wrapper tags.
- Preserve unrelated field HTML and tags.
- MathJax delimiters are \\(...\\) for inline math and \\[...\\] for display
  math. Do not use [$]...[/$], [$$]...[/$$], or raw dollar delimiters.

If no note edit should be proposed, set patch to null and make message/message_html accurately say no proposal was made.
"""

    def _run(
        self,
        command: list[str],
        prompt: str,
        *,
        run_logger: AgentRunLogger | None,
        stop_requested: StopRequestedCallback | None,
    ) -> _OllamaProcessResult:
        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                env=_ollama_env(self.ollama_host),
            )
        except FileNotFoundError as exc:
            raise RuntimeError(
                "Could not find Ollama CLI. Set the Ollama CLI path in the pane."
            ) from exc

        assert process.stdout is not None
        assert process.stderr is not None
        lines: Queue[tuple[str, str | None]] = Queue()
        stdout_chunks: list[str] = []
        stderr_chunks: list[str] = []
        stdout_done = False
        stderr_done = False

        stdout_reader = _start_reader(process.stdout, "stdout", lines)
        stderr_reader = _start_reader(process.stderr, "stderr", lines)

        try:
            if process.stdin is not None:
                process.stdin.write(prompt)
                process.stdin.close()
        except BrokenPipeError:
            pass

        deadline = time.monotonic() + self.timeout_seconds
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _log_agent_event(run_logger, "timeout_kill")
                process.kill()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
                stdout_reader.join(timeout=1)
                stderr_reader.join(timeout=1)
                raise RuntimeError("Ollama CLI timed out.")

            try:
                stream_name, line = lines.get(timeout=min(0.05, remaining))
            except Empty:
                stream_name = ""
                line = ""

            if stream_name == "stdout":
                if line is None:
                    stdout_done = True
                else:
                    stdout_chunks.append(line)
            elif stream_name == "stderr":
                if line is None:
                    stderr_done = True
                else:
                    stderr_chunks.append(line)

            returncode = process.poll()
            if returncode is not None and stdout_done and stderr_done:
                stdout_reader.join(timeout=1)
                stderr_reader.join(timeout=1)
                return _OllamaProcessResult(
                    command=command,
                    returncode=returncode,
                    stdout="".join(stdout_chunks),
                    stderr="".join(stderr_chunks),
                )

            if stop_requested is not None and stop_requested():
                _log_agent_event(run_logger, "stop_terminate")
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    _log_agent_event(run_logger, "stop_kill")
                    process.kill()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
                stdout_reader.join(timeout=1)
                stderr_reader.join(timeout=1)
                raise AgentStopped("Ollama run stopped.")


def _parse_ollama_agent_response(
    data: dict[str, Any],
    snapshot: EditorSnapshot | MultiCardSnapshot,
    *,
    returncode: int,
    run_logger: AgentRunLogger | None,
    validation_stage: str,
) -> _OllamaParsedResponse:
    message = str(data.get("message") or "").strip()
    message_html = str(data.get("message_html") or "").strip()
    patch_data = data.get("patch")
    proposals: tuple[AgentPatch, ...] = ()
    empty_patch = False
    if patch_data is not None:
        try:
            patch = _validate_optional_agent_patch(
                _normalize_ollama_patch_data(patch_data, snapshot),
                snapshot,
            )
            if patch is None:
                empty_patch = True
            else:
                proposals = (patch,)
        except Exception as exc:
            _log_agent_event(
                run_logger,
                "run_failure",
                stage=validation_stage,
                returncode=returncode,
                error_type=type(exc).__name__,
                error_preview=text_preview(str(exc)),
            )
            raise
    return _OllamaParsedResponse(
        message=message,
        message_html=message_html,
        proposals=proposals,
        empty_patch=empty_patch,
        card_request=data.get("card_request"),
    )


def _normalize_ollama_patch_data(
    patch_data: Any,
    snapshot: EditorSnapshot | MultiCardSnapshot,
) -> Any:
    """Fill defaults a local model tends to leave out, before validation.

    Accepts the unified shape, the legacy single-note shape (field_updates at
    the top level) and a bare list of field updates.
    """
    if isinstance(snapshot, EditorSnapshot) and isinstance(patch_data, list):
        return {
            "summary": "Proposed note update",
            "note_updates": [
                {
                    "note_id": snapshot.note_id,
                    "notetype_id": snapshot.notetype_id,
                    "field_updates": _normalize_ollama_field_updates(patch_data),
                    "tags": _normalize_ollama_tags(None),
                }
            ],
        }
    if not isinstance(patch_data, dict):
        return patch_data
    normalized = dict(patch_data)
    normalized.setdefault("summary", "Proposed note update")
    creates = normalized.get("note_creates")
    if isinstance(creates, list):
        normalized["note_creates"] = [
            _normalize_ollama_note_create(create) for create in creates
        ]
    updates = normalized.get("note_updates")
    if isinstance(updates, list):
        normalized["note_updates"] = [
            _normalize_ollama_note_update(update, snapshot) for update in updates
        ]
        return normalized
    if isinstance(snapshot, MultiCardSnapshot) or not (
        "field_updates" in normalized or "tags" in normalized
    ):
        return normalized

    # Legacy single-note shape.
    normalized.setdefault("note_id", snapshot.note_id)
    normalized.setdefault("notetype_id", snapshot.notetype_id)
    normalized["field_updates"] = _normalize_ollama_field_updates(
        normalized.get("field_updates", [])
    )
    normalized["tags"] = _normalize_ollama_tags(normalized.get("tags"))
    return normalized


def _normalize_ollama_note_update(
    update: Any,
    snapshot: EditorSnapshot | MultiCardSnapshot,
) -> Any:
    if not isinstance(update, dict):
        return update
    normalized = dict(update)
    if isinstance(snapshot, MultiCardSnapshot):
        note_id = normalized.get("note_id")
        try:
            note = snapshot.note_by_id(int(note_id))
        except Exception:
            note = None
        if note is not None:
            normalized.setdefault("notetype_id", note.notetype_id)
    else:
        normalized.setdefault("note_id", snapshot.note_id)
        normalized.setdefault("notetype_id", snapshot.notetype_id)
    normalized["field_updates"] = _normalize_ollama_field_updates(
        normalized.get("field_updates", [])
    )
    normalized["tags"] = _normalize_ollama_tags(normalized.get("tags"))
    return normalized


def _normalize_ollama_note_create(create: Any) -> Any:
    if not isinstance(create, dict):
        return create
    normalized = dict(create)
    normalized["fields"] = _normalize_ollama_field_updates(normalized.get("fields"))
    tags = normalized.get("tags")
    if tags is None:
        normalized["tags"] = []
    elif isinstance(tags, str):
        normalized["tags"] = tags.split()
    return normalized


def _normalize_ollama_field_updates(raw_updates: Any) -> Any:
    if isinstance(raw_updates, dict):
        if "name" in raw_updates and "html" in raw_updates:
            return [raw_updates]
        return [{"name": str(name), "html": html} for name, html in raw_updates.items()]
    return raw_updates


def _normalize_ollama_tags(raw_tags: Any) -> dict[str, Any]:
    if not isinstance(raw_tags, dict):
        return {"replace": None, "add": [], "remove": []}
    tags = dict(raw_tags)
    tags.setdefault("replace", None)
    tags.setdefault("add", [])
    tags.setdefault("remove", [])
    return tags


def discover_ollama_models(
    *,
    ollama_path: str = "",
    ollama_host: str = "",
    timeout_seconds: float = 2.0,
) -> tuple[OllamaModelInfo, ...]:
    host = normalize_ollama_host(ollama_host)
    try:
        return _discover_ollama_models_from_api(host, timeout_seconds)
    except Exception as api_exc:
        try:
            return _discover_ollama_models_from_cli(
                resolve_ollama_path(ollama_path),
                host,
                timeout_seconds,
            )
        except Exception as cli_exc:
            raise RuntimeError(
                f"Could not discover Ollama models. API: {api_exc}; CLI: {cli_exc}"
            ) from cli_exc


def ollama_model_names(models: tuple[OllamaModelInfo, ...]) -> tuple[str, ...]:
    return tuple(model.name for model in models if model.name.strip())


def discover_ollama_model_names(
    ollama_path: str, ollama_host: str
) -> tuple[tuple[str, ...], str | None]:
    try:
        models = discover_ollama_models(
            ollama_path=ollama_path, ollama_host=ollama_host
        )
    except Exception as exc:
        return (), str(exc)
    return ollama_model_names(models), None


def parse_ollama_list(output: str) -> tuple[OllamaModelInfo, ...]:
    models: list[OllamaModelInfo] = []
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("NAME "):
            continue
        parts = line.split(maxsplit=3)
        if not parts:
            continue
        models.append(
            OllamaModelInfo(
                name=parts[0],
                digest=parts[1] if len(parts) > 1 else "",
            )
        )
    return tuple(models)


def normalize_ollama_host(ollama_host: str) -> str:
    host = str(ollama_host).strip() or DEFAULT_OLLAMA_HOST
    if "://" not in host:
        host = f"http://{host}"
    return host.rstrip("/")


def resolve_ollama_path(configured_path: str) -> str:
    configured = configured_path.strip()
    if configured:
        return configured
    if path := shutil.which("ollama"):
        return path
    for path in OLLAMA_CLI_CANDIDATES:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return "ollama"


def _discover_ollama_models_from_api(
    ollama_host: str,
    timeout_seconds: float,
) -> tuple[OllamaModelInfo, ...]:
    with urllib.request.urlopen(  # noqa: S310 - local user-configured Ollama host
        f"{ollama_host}/api/tags",
        timeout=timeout_seconds,
    ) as response:
        raw = response.read().decode("utf-8")
    parsed = json.loads(raw)
    raw_models = parsed.get("models") if isinstance(parsed, dict) else None
    if not isinstance(raw_models, list):
        raise RuntimeError("Ollama tags response did not include models.")
    models: list[OllamaModelInfo] = []
    for raw_model in raw_models:
        if not isinstance(raw_model, dict):
            continue
        name = str(raw_model.get("name") or raw_model.get("model") or "").strip()
        if not name:
            continue
        size = raw_model.get("size")
        models.append(
            OllamaModelInfo(
                name=name,
                size=size if type(size) is int else None,
                digest=str(raw_model.get("digest") or ""),
                modified_at=str(raw_model.get("modified_at") or ""),
                details=(
                    dict(raw_model["details"])
                    if isinstance(raw_model.get("details"), dict)
                    else None
                ),
            )
        )
    return tuple(models)


def _discover_ollama_models_from_cli(
    ollama_path: str,
    ollama_host: str,
    timeout_seconds: float,
) -> tuple[OllamaModelInfo, ...]:
    completed = subprocess.run(
        [ollama_path, "list"],
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
        env=_ollama_env(ollama_host),
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(_format_ollama_discovery_error(completed))
    return parse_ollama_list(completed.stdout)


def _ollama_image_instructions(snapshot: EditorSnapshot | MultiCardSnapshot) -> str:
    if not snapshot.image_paths():
        return ""
    return (
        "context_json.images may list Anki media filenames referenced by the note. "
        "This local Ollama pane has not attached image files, so do not infer visual "
        "details that are not present in the text context."
    )


def _start_reader(
    stream: TextIO,
    stream_name: str,
    lines: Queue[tuple[str, str | None]],
) -> Thread:
    def read_lines() -> None:
        try:
            for line in stream:
                lines.put((stream_name, line))
        finally:
            lines.put((stream_name, None))

    thread = Thread(target=read_lines, daemon=True)
    thread.start()
    return thread


def _ollama_env(ollama_host: str) -> dict[str, str]:
    env = dict(os.environ)
    env["OLLAMA_HOST"] = normalize_ollama_host(ollama_host)
    return env


def _ollama_command_log_payload(command: list[str]) -> dict[str, Any]:
    return {
        "program": command[0] if command else "",
        "subcommand": command[1] if len(command) > 1 else "",
        "model": command[2] if len(command) > 2 else "",
        "json_format": "--format" in command and "json" in command,
    }


def _format_ollama_error(completed: _OllamaProcessResult) -> str:
    stderr = completed.stderr.strip()
    stdout = completed.stdout.strip()
    details = stderr or stdout or "no output"
    return f"Ollama CLI failed with exit code {completed.returncode}: {details[-1200:]}"


def _format_ollama_discovery_error(completed: subprocess.CompletedProcess[str]) -> str:
    details = completed.stderr.strip() or completed.stdout.strip() or "no output"
    return f"`ollama list` failed with exit code {completed.returncode}: {details}"


def _log_agent_event(
    run_logger: AgentRunLogger | None,
    event: str,
    **payload: Any,
) -> None:
    if run_logger is None:
        return
    try:
        run_logger.record(event, **payload)
    except Exception:
        pass
