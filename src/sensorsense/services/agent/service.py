"""Agent use cases."""

from __future__ import annotations

import contextvars
import json
import logging
import queue
import threading
from collections.abc import Iterator

from ...assistant import agent, tools
from ...contracts import schemas as s
from ..assets import service as assets
from ..common.errors import Invalid


def ask(asset_id: str, question: str) -> s.AskResponse:
    assets.version(asset_id)  # 404 for an unknown asset
    return s.AskResponse(**agent.answer(question, asset_id=asset_id))


def ask_events(asset_id: str, question: str) -> Iterator[str]:
    """Server-sent events of one ask: tool progress as it happens, then the answer."""
    assets.version(asset_id)  # 404 before the stream starts
    events: queue.Queue = queue.Queue()

    def work() -> None:
        try:
            res = s.AskResponse(**agent.answer(question, asset_id=asset_id, on_event=events.put))
            events.put({"type": "answer", **res.model_dump(mode="json")})
        except Exception as exc:  # the stream has started: report, don't raise
            logging.getLogger("sensorsense.agent").exception("ask stream failed")
            events.put({"type": "error", "detail": type(exc).__name__})
        finally:
            events.put(None)

    # copy_context: the tools need the caller's principal (organisation scoping).
    ctx = contextvars.copy_context()
    threading.Thread(target=ctx.run, args=(work,), daemon=True).start()

    def stream() -> Iterator[str]:
        while (ev := events.get()) is not None:
            yield f"data: {json.dumps(ev, default=str)}\n\n"

    return stream()


def research(question: str) -> s.ResearchResponse:
    out = tools.run_tool("research", {"question": question})
    if "error" in out:
        raise Invalid(out["error"])
    return s.ResearchResponse(**out)
