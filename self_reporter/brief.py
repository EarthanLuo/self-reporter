"""一页式进度简报：给只关心目标与结果的人看。

与进度报告的分工：报告按需求逐条摆证据，简报只留结论、关键进展、风险、下一步。
正文由 agent/用户写，代码只补统计口径与排版，并且刻意不输出提交号、文件路径。
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import re

from .evidence import Bundle
from .gitcollect import WEEKDAY_ZH
from .plan import Plan

BRIEF_SECTIONS = ("## 结论", "## 关键进展", "## 风险与卡点", "## 下一步")

# 简报里的状态用词：交付由需求方评估，所以"做完了"只能写"待交付"
BRIEF_STATUS = {"done": "待交付", "doing": "推进中", "blocked": "受阻", "todo": "待启动"}


def _note_for(item) -> str:
    """备注只写对读者有用的信息。

    - 已完成：只认"代码已完成"，不写测试（交付与验收由需求方评估）；顺带写暴露出的问题
    - 受阻：写卡点
    - 推进中：写最近一条进展
    - 待启动：留空
    """
    if item.status == "done":
        parts = ["代码已完成"]
        parts.extend(item.issues)
        text = "；".join(p.strip() for p in parts if p.strip())
    elif item.blockers:
        text = item.blockers[0]
    elif item.status == "doing" and item.notes:
        text = item.notes[-1]
    else:
        return "—"
    text = re.sub(r"^\d{4}-\d{2}-\d{2}\s*", "", text).strip()
    return (text[:80] + "…") if len(text) > 80 else (text or "—")


def _overview_table(plan: Plan) -> list[str]:
    items = plan.active_items()
    if not items:
        return []
    lines = ["## 进度一览", "", "| 事项 | 进度 | 备注 |", "|---|---|---|"]
    for item in items:
        lines.append(f"| {item.title} | {BRIEF_STATUS.get(item.status, item.status)} | {_note_for(item)} |")
    lines.append("")
    return lines


def _header_line(plan: Plan, report_date: date) -> str:
    counts = plan.counts()
    total = len(plan.active_items())
    done = counts.get("done", 0)
    rate = round(done * 100 / total) if total else 0
    parts = [f"需求 {total} 项", f"{BRIEF_STATUS['done']} {done}"]
    for key in ("doing", "blocked", "todo"):
        if counts.get(key):
            parts.append(f"{BRIEF_STATUS[key]} {counts[key]}")
    parts.append(f"完成率 {rate}%")
    stamp = f"{report_date.isoformat()} {WEEKDAY_ZH[report_date.weekday()]}"
    return f"> {' · '.join(parts)} ｜ {stamp}"


def _auto_body(plan: Plan, bundle: Bundle) -> str:
    counts = plan.counts()
    total = len(plan.active_items())
    done = counts.get("done", 0)
    lines = [f"## 结论\n需求 {total} 项，已完成 {done} 项，其余 "
             f"{counts.get('doing', 0)} 项进行中、{counts.get('blocked', 0)} 项受阻、"
             f"{counts.get('todo', 0)} 项未开始。\n"]
    pending = [i for i in plan.active_items() if i.status in ("doing", "blocked", "todo")]
    if pending:
        lines.append("## 下一步")
        for item in pending[:3]:
            lines.append(f"- {item.title}")
        lines.append("")
    return "\n".join(lines)


def render_brief(
    plan: Plan,
    bundle: Bundle,
    body: str | None,
    report_date: date,
    window_days: int,
) -> str:
    text = (body or "").strip() or _auto_body(plan, bundle).strip()
    lines = [
        f"# {plan.display_title} · 进度简报",
        "",
        _header_line(plan, report_date),
        "",
        text,
        "",
    ]
    lines.extend(_overview_table(plan))
    lines.extend([
        "---",
        "",
        f"数据口径：清单状态为准，证据窗口 {window_days} 天；技术细节与逐条证据见同日进度报告。",
    ])
    return "\n".join(lines).rstrip() + "\n"


def brief_path(reports_root: Path, plan: Plan, report_date: date) -> Path:
    return reports_root / plan.name / f"{report_date.isoformat()}-brief.md"
