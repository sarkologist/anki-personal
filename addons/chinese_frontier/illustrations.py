# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html

"""Ask the writer for a subject, but fetch images only after independent approval."""

from __future__ import annotations

import copy
import logging
import time
import uuid
from threading import Event
from typing import Any

from .providers import CALL_BUDGET, CallBudgetExhausted, resolve_cli
from .telemetry import Observer, decision

Image = dict[str, Any]


def image_schema(
    schema: dict[str, Any], config: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    if config.get("images") not in ("web", "generate"):
        return "", schema
    schema = copy.deepcopy(schema)
    props = schema["properties"]
    # English's candidate and more.items share the same schema object.
    item = props["proposals"]["items"] if "proposals" in props else props["candidate"]
    item["properties"]["illustration"] = {"type": "string"}
    item["required"].append("illustration")
    return (
        "For illustration give a short public English noun phrase (1–4 words) "
        "only for a concrete, easily pictured target in this sense. Otherwise "
        "return an empty string. Omit private details, quotes, names and URLs. "
        "The image appears after recall and must not affect the sentence.\n",
        schema,
    )


def illustrate(
    subject: Any, config: dict[str, Any], stop: Event, progress: Observer | None = None
) -> Image | None:
    kind = config.get("images")
    if (
        kind not in ("web", "generate")
        or not isinstance(subject, str)
        or not subject.strip()
        or stop.is_set()
    ):
        return None
    if (
        len(subject) > 80
        or len(subject.split()) > 6
        or any(c in subject for c in ":/<>@")
    ):
        return None
    event: dict[str, Any] = {}
    try:
        from anki.agent_images import fetch_image

        executable = ""
        if kind == "generate":
            executable = resolve_cli("codex", config.get("codex_path", ""))
            if budget := config.get(CALL_BUDGET):
                budget.spend()
            event = dict(
                type="call",
                call_id=uuid.uuid4().hex,
                phase="Generating illustration",
                provider="codex",
                attempt=1,
                started_at=time.time(),
                finished=False,
                target_count=1,
                targets=[{"key": subject, "target": subject}],
            )
            if progress:
                progress(event.copy())
        image = fetch_image(
            kind,
            subject.strip(),
            stop,
            executable,
            int(config.get("timeout_seconds", 240)),
        )
        event["status"] = "ok"
        return image
    except CallBudgetExhausted:
        return None
    except Exception as exc:
        # An optional picture must never defer an approved language card.
        if event:
            event.update(status="error", error=str(exc))
        decision(progress, "illustration", "skipped", subject, subject, reason=str(exc))
        logging.getLogger(__name__).warning("Skipping illustration: %s", exc)
        return None
    finally:
        if kind == "generate" and event and progress:
            progress(
                dict(
                    event,
                    finished=True,
                    finished_at=time.time(),
                    elapsed_seconds=time.time() - event["started_at"],
                )
            )


def answer_image(col: Any, image: Image | None) -> str:
    if not image:
        return ""
    from anki.agent_images import save_image

    try:
        tag = save_image(col, image)
    except Exception as exc:
        # Admission must still finish, including all siblings of a split.
        logging.getLogger(__name__).warning("Skipping illustration import: %s", exc)
        return ""
    return '<div class="frontier-image">' + tag + "</div>"
