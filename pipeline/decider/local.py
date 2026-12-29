"""Synchronous boundary repair through a local Ollama model."""
from __future__ import annotations

import json
import time
import urllib.request
from collections.abc import Callable
from typing import Any

from ..model import Document, Mark
from .repair import build_request, parse_marks


def _post(url: str, body: dict) -> dict:
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request) as response:
        return json.load(response)


def ask_local(
    doc: Document, cfg: dict, post: Callable[[str, dict], dict] | None = None
) -> tuple[list[Mark] | str, dict]:
    """Ask Ollama for validated boundary marks, returning a reason on any failure."""
    started = time.monotonic()
    usage = {"seconds": 0.0, "prompt_tokens": 0, "output_tokens": 0}
    try:
        request = build_request(doc, cfg)
        llm = cfg.get("llm", {})
        prompt = request["messages"][0]["content"]
        num_ctx = int(llm.get("num_ctx", 16384))
        max_tokens = int(request["max_tokens"])
        if len(prompt) / 3 > num_ctx - max_tokens:
            usage["seconds"] = time.monotonic() - started
            return "too long", usage

        body = {
            "model": llm.get("local_model", "qwen3.5:9b"),
            "messages": request["messages"],
            "format": request["output_config"]["format"]["schema"],
            "stream": False,
            "think": False,
            "options": {"temperature": 0, "num_ctx": num_ctx, "num_predict": max_tokens},
        }
        url = llm.get("ollama_url", "http://localhost:11434").rstrip("/") + "/api/chat"
        response = (post or _post)(url, body)
        usage["prompt_tokens"] = int(response.get("prompt_eval_count", 0))
        usage["output_tokens"] = int(response.get("eval_count", 0))
        return parse_marks(doc, response["message"]["content"], cfg), usage
    except Exception as exc:
        reason = str(exc).strip() or type(exc).__name__
        return reason[:200], usage
    finally:
        usage["seconds"] = time.monotonic() - started
