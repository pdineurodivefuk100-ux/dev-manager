"""Streamlit viewer for dev-manager reports.

Usage:
    streamlit run viewer.py

Reads the JSON stats sidecars in reports/ for history comparison and
renders the selected Markdown report inline.
"""
from __future__ import annotations

import json
from pathlib import Path

import streamlit as st

REPORTS_DIR = Path(__file__).resolve().parent / "reports"

st.set_page_config(page_title="dev-manager viewer", page_icon="🩺", layout="wide")


@st.cache_data(ttl=30)
def load_runs() -> list[dict]:
    runs = []
    for path in sorted(REPORTS_DIR.glob("*.json")):
        try:
            stats = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        # a truncated/legacy JSON must not crash the whole viewer
        if not isinstance(stats, dict) or "project" not in stats or "generated_at" not in stats:
            continue
        stats["_stats_path"] = str(path)
        runs.append(stats)
    return runs


def metric_delta(current: dict, previous: dict | None, key: str) -> int | None:
    if previous is None:
        return None
    return current.get(key, 0) - previous.get(key, 0)


runs = load_runs()
st.title("🩺 dev-manager レポートビューア")

if not runs:
    st.info(
        "レポートの統計ファイル（reports/*.json）がまだありません。\n\n"
        "`python main.py <プロジェクトパス>` で解析を実行すると、ここに表示されます。"
        "（統計JSON対応前の古いレポート.mdは一覧に出ません）"
    )
    st.stop()

projects = sorted({r["project"] for r in runs})
project = st.sidebar.selectbox("プロジェクト", projects)

history = sorted((r for r in runs if r["project"] == project), key=lambda r: r["generated_at"])
labels = [r["generated_at"] for r in history]
# select by index, not label — duplicate timestamps would always resolve to the oldest run
idx = st.sidebar.selectbox(
    "実行日時",
    options=list(range(len(history) - 1, -1, -1)),
    format_func=lambda i: f"{history[i]['generated_at']}（{history[i].get('report_file', '?')}）",
)
current = history[idx]
previous = history[idx - 1] if idx > 0 else None

st.subheader(f"{project} — {current['generated_at']}")
st.caption(
    f"言語: {current.get('language', '?')} / "
    f"ソース {current.get('source_files', 0)}件（テスト {current.get('test_files', 0)}件）/ "
    f"{current.get('total_lines', 0):,} 行 / "
    f"モデル: {', '.join(current.get('models') or ['なし'])}"
)

cols = st.columns(4)
metrics = [("TODO", "todos"), ("スタブ", "stubs"), ("テスト未対応", "untested"), ("テスト対応済", "tested")]
for col, (label, key) in zip(cols, metrics):
    delta = metric_delta(current, previous, key)
    # fewer untested/todos is good, more tested is good
    delta_color = ("inverse" if key != "tested" else "normal") if delta is not None else "off"
    col.metric(label, current.get(key, 0), delta=delta, delta_color=delta_color)

if len(history) >= 2:
    with st.expander("📈 推移（全実行）", expanded=False):
        chart_data = {
            "TODO": [r.get("todos", 0) for r in history],
            "テスト未対応": [r.get("untested", 0) for r in history],
            "テスト対応済": [r.get("tested", 0) for r in history],
        }
        st.line_chart(chart_data)
        st.caption(" / ".join(labels))

report_path = REPORTS_DIR / current.get("report_file", "")
issues_path = report_path.with_name(report_path.stem + "_issues.md")

tabs = st.tabs(["📄 レポート", "📮 Issueドラフト"])
with tabs[0]:
    if report_path.is_file():
        st.markdown(report_path.read_text(encoding="utf-8"), unsafe_allow_html=True)
    else:
        st.warning(f"レポートファイルが見つかりません: {report_path.name}")
with tabs[1]:
    if issues_path.is_file():
        st.markdown(issues_path.read_text(encoding="utf-8"))
    else:
        st.caption("この実行にはIssueドラフトがありません（--issues を付けて実行すると生成されます）。")
