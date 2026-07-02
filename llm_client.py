"""Ollama chat client with JSON Schema structured output.

Primary model: qwen3.6:35b-a3b (project-wide default for text tasks).
Fallback:      gemma4:12b (used when the primary errors out or returns empty).
Standard library only (urllib), no external dependencies.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request

OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
MODEL = "qwen3.6:35b-a3b"
FALLBACK_MODEL = "gemma4:12b"
TIMEOUT_SEC = 900
NUM_CTX = 16384  # Kotlin projects produce ~16k-char digests; 8192 truncated the prompt and caused empty responses

THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)


class LlmError(RuntimeError):
    pass


def _post(payload: dict) -> dict:
    req = urllib.request.Request(
        OLLAMA_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as res:
            return json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        # surface Ollama's error body (e.g. "model 'x' not found") instead of a bare status line
        body = e.read().decode("utf-8", "replace")[:300]
        raise LlmError(f"HTTP {e.code}: {body}") from e


def _chat_once(model: str, system: str, user: str, schema: dict) -> dict:
    payload = {
        "model": model,
        "stream": False,
        "format": schema,
        "options": {"temperature": 0.2, "num_ctx": NUM_CTX},
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    data = _post(payload)
    content = data.get("message", {}).get("content", "")
    content = THINK_RE.sub("", content).strip()
    if not content:
        diag = f"done_reason={data.get('done_reason')} prompt_tokens={data.get('prompt_eval_count')} out_tokens={data.get('eval_count')}"
        raise LlmError(f"{model}: empty response ({diag})")
    try:
        return json.loads(content)
    except json.JSONDecodeError as e:
        raise LlmError(f"{model}: invalid JSON ({e})") from e


def chat_json(system: str, user: str, schema: dict, model: str = MODEL, log=print) -> tuple[dict, str]:
    """Return (parsed_json, model_actually_used). Falls back once on failure."""
    for attempt_model in (model, FALLBACK_MODEL):
        start = time.time()
        try:
            result = _chat_once(attempt_model, system, user, schema)
            log(f"    -> {attempt_model} 応答OK ({time.time() - start:.0f}秒)")
            return result, attempt_model
        except (LlmError, urllib.error.URLError, TimeoutError, OSError) as e:
            log(f"    -> {attempt_model} 失敗: {e}")
            if attempt_model == FALLBACK_MODEL:
                raise LlmError(f"全モデル失敗 (最後のエラー: {e})") from e
    raise LlmError("unreachable")


def check_server() -> bool:
    try:
        req = urllib.request.Request("http://127.0.0.1:11434/api/tags")
        with urllib.request.urlopen(req, timeout=5):
            return True
    except OSError:
        return False
