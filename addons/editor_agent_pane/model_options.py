# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from aqt.qt import QComboBox

PROVIDER_CODEX = "codex"
PROVIDER_OLLAMA = "ollama"
PROVIDER_CLAUDE = "claude"
DEFAULT_PROVIDER = PROVIDER_CODEX

KNOWN_PROVIDERS: frozenset[str] = frozenset(
    {PROVIDER_CODEX, PROVIDER_OLLAMA, PROVIDER_CLAUDE}
)

PROVIDER_OPTIONS: tuple[tuple[str, str], ...] = (
    ("Codex", PROVIDER_CODEX),
    ("Ollama", PROVIDER_OLLAMA),
    ("Claude", PROVIDER_CLAUDE),
)

# Used while the Codex catalogue loads or when discovery is unavailable.
MODEL_OPTIONS: tuple[tuple[str, str], ...] = (
    ("Codex default", ""),
    ("gpt-6.1-sol", "gpt-6.1-sol"),
    ("gpt-6-sol", "gpt-6-sol"),
    ("gpt-6-astra", "gpt-6-astra"),
    ("gpt-5.6-sol", "gpt-5.6-sol"),
    ("gpt-5.6-terra", "gpt-5.6-terra"),
    ("gpt-5.6-luna", "gpt-5.6-luna"),
    ("gpt-5.5", "gpt-5.5"),
    ("gpt-5.4", "gpt-5.4"),
    ("gpt-5.4-mini", "gpt-5.4-mini"),
    ("gpt-5.2", "gpt-5.2"),
)

# Family aliases rather than pinned ids, so each one follows the latest model
# the installed claude CLI maps it to. Opus 5 is listed by its full id as well,
# because the CLI resolves the `opus` alias per version and current builds still
# point it at Opus 4.8; the CLI passes an unrecognised --model straight through,
# so the pinned id works whether or not that build knows the name.
CLAUDE_MODEL_OPTIONS: tuple[tuple[str, str], ...] = (
    ("Claude default", ""),
    ("Fable", "fable"),
    ("Opus (latest)", "opus"),
    ("Opus 5", "claude-opus-5"),
    ("Sonnet", "sonnet"),
    ("Haiku", "haiku"),
)


def provider_value(provider: object) -> str:
    value = str(provider).strip()
    if value in KNOWN_PROVIDERS:
        return value
    return DEFAULT_PROVIDER


def provider_option_index(provider: object) -> int:
    value = provider_value(provider)
    for index, (_label, option_value) in enumerate(PROVIDER_OPTIONS):
        if option_value == value:
            return index
    return 0


def model_options_with_legacy(
    model: object,
    options: tuple[tuple[str, str], ...] = MODEL_OPTIONS,
) -> tuple[tuple[str, str], ...]:
    value = _model_value(model)
    known = {option_value for _label, option_value in options}
    if value and value not in known:
        return (*options, (value, value))
    return options


def model_option_index(
    model: object,
    options: tuple[tuple[str, str], ...] = MODEL_OPTIONS,
) -> int:
    value = _model_value(model)
    for index, (_label, option_value) in enumerate(
        model_options_with_legacy(value, options)
    ):
        if option_value == value:
            return index
    return 0


def _model_value(model: object) -> str:
    return str(model).strip()


def ollama_model_options_with_legacy(
    model: object,
    discovered_models: tuple[str, ...],
    *,
    unavailable: bool = False,
) -> tuple[tuple[str, str], ...]:
    value = _model_value(model)
    options = tuple((name, name) for name in discovered_models if name.strip())
    if value and value not in {option_value for _label, option_value in options}:
        return (*options, (value, value))
    if options:
        return options
    if value:
        return ((value, value),)
    if unavailable:
        return (("Ollama unavailable", ""),)
    return (("No Ollama models installed", ""),)


def ollama_model_option_index(
    model: object,
    discovered_models: tuple[str, ...],
    *,
    unavailable: bool = False,
) -> int:
    value = _model_value(model)
    for index, (_label, option_value) in enumerate(
        ollama_model_options_with_legacy(
            value,
            discovered_models,
            unavailable=unavailable,
        )
    ):
        if option_value == value:
            return index
    return 0


def model_options_for(
    provider: object,
    model: object = "",
    ollama_models: tuple[str, ...] = (),
    *,
    ollama_unavailable: bool = False,
    codex_models: tuple[str, ...] | None = None,
) -> tuple[tuple[str, str], ...]:
    """The Model pulldown for ``provider``, keeping ``model`` if unlisted."""
    value = provider_value(provider)
    if value == PROVIDER_OLLAMA:
        return ollama_model_options_with_legacy(
            model, ollama_models, unavailable=ollama_unavailable
        )
    if value == PROVIDER_CLAUDE:
        return model_options_with_legacy(model, CLAUDE_MODEL_OPTIONS)
    options = MODEL_OPTIONS
    if codex_models is not None:
        options = (MODEL_OPTIONS[0], *((name, name) for name in codex_models))
    return model_options_with_legacy(model, options)


def fill_model_combo(
    combo: QComboBox, options: tuple[tuple[str, str], ...], model: str
) -> None:
    combo.clear()
    for label, value in options:
        combo.addItem(label, value)
    values = [value for _label, value in options]
    selected = model.strip()
    combo.setCurrentIndex(values.index(selected) if selected in values else 0)
