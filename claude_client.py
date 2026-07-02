"""Claude API client for --hybrid mode (optional, high-accuracy path).

Used only for the judgment-heavy phases (suggestions, --deep full-text
analysis). Requires the official `anthropic` SDK and credentials
(ANTHROPIC_API_KEY env var, or an `ant auth login` profile).
On any failure the caller falls back to the local Ollama model.
"""
from __future__ import annotations

import copy
import json

MODEL = "claude-opus-4-8"
MAX_TOKENS = 16000


class ClaudeError(RuntimeError):
    pass


def _strictify(schema: dict) -> dict:
    """Structured outputs require additionalProperties:false and required on every object."""
    schema = copy.deepcopy(schema)

    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "object" and "properties" in node:
                node["additionalProperties"] = False
                node["required"] = list(node["properties"].keys())
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(schema)
    return schema


def chat_json(system: str, user: str, schema: dict, log=print) -> tuple[dict, str]:
    """Return (parsed_json, model_used). Raises ClaudeError on any failure."""
    try:
        import anthropic
    except ImportError as e:
        raise ClaudeError("anthropic SDKが未インストール (pip install anthropic)") from e

    try:
        client = anthropic.Anthropic()
    except Exception as e:
        raise ClaudeError(f"Claude API初期化失敗（ANTHROPIC_API_KEY 未設定の可能性）: {e}") from e
    try:
        response = client.messages.create(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            thinking={"type": "adaptive"},
            system=system,
            output_config={"format": {"type": "json_schema", "schema": _strictify(schema)}},
            messages=[{"role": "user", "content": user}],
        )
    except anthropic.AuthenticationError as e:
        raise ClaudeError("Claude API認証エラー: ANTHROPIC_API_KEY を設定してください") from e
    except anthropic.RateLimitError as e:
        raise ClaudeError("Claude APIレート制限") from e
    except anthropic.APIStatusError as e:
        raise ClaudeError(f"Claude APIエラー ({e.status_code}): {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise ClaudeError(f"Claude API接続エラー: {e}") from e

    if response.stop_reason == "refusal":
        raise ClaudeError("Claude APIが応答を拒否 (refusal)")

    text = next((b.text for b in response.content if b.type == "text"), "")
    if not text:
        raise ClaudeError("Claude API: 空応答")
    try:
        return json.loads(text), MODEL
    except json.JSONDecodeError as e:
        raise ClaudeError(f"Claude API: JSON解析失敗 ({e})") from e
