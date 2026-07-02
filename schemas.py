"""JSON Schemas passed to Ollama's `format` parameter.

Forcing schema-conformant output makes small local models reliable:
no free-text drift, no parse failures.
"""

OVERVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "プロジェクト全体の3〜4文の日本語要約"},
        "purpose": {"type": "string", "description": "このプロジェクトが解決する目的(1文)"},
        "main_components": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "role": {"type": "string"},
                },
                "required": ["name", "role"],
            },
        },
    },
    "required": ["summary", "purpose", "main_components"],
}

PRIORITY_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "対応すべき内容の短い日本語(優先度の語は書かない。例:「generateのエラー処理をテストする」)"},
                    "kind": {"type": "string", "enum": ["todo", "stub", "test_gap"]},
                    "location": {"type": "string", "description": "ファイルパス:行番号"},
                    "priority": {"type": "string", "enum": ["high", "medium", "low"]},
                    "reason": {"type": "string", "description": "その優先度にした理由(日本語)"},
                },
                "required": ["title", "kind", "location", "priority", "reason"],
            },
        },
    },
    "required": ["items"],
}

DEEP_SCHEMA = {
    "type": "object",
    "properties": {
        "file_summary": {"type": "string", "description": "このファイルの役割と実装の3文以内の日本語要約"},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "lineno": {"type": "integer"},
                    "kind": {"type": "string", "enum": ["bug", "quality", "improvement"]},
                    "description": {"type": "string", "description": "所見(日本語・根拠が薄ければ控えめに)"},
                },
                "required": ["lineno", "kind", "description"],
            },
        },
    },
    "required": ["file_summary", "findings"],
}

COMMIT_SCHEMA = {
    "type": "object",
    "properties": {
        "type": {"type": "string", "enum": ["feat", "fix", "docs", "refactor", "test", "chore", "perf"]},
        "subject": {"type": "string", "description": "変更内容の要約(日本語・50字以内・句点なし)"},
        "body": {"type": "string", "description": "変更の詳細(日本語・箇条書き可・不要なら空文字)"},
    },
    "required": ["type", "subject", "body"],
}

SUGGESTION_SCHEMA = {
    "type": "object",
    "properties": {
        "bug_candidates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "location": {"type": "string"},
                    "description": {"type": "string", "description": "疑わしい点(日本語・断定しない)"},
                },
                "required": ["location", "description"],
            },
        },
        "quality_notes": {
            "type": "array",
            "items": {"type": "string"},
            "description": "コード品質に関する所見(日本語)",
        },
        "next_features": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["title", "reason"],
            },
        },
    },
    "required": ["bug_candidates", "quality_notes", "next_features"],
}
