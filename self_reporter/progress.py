from __future__ import annotations

from datetime import date
from pathlib import Path

from .evidence import Bundle, ItemEvidence
from .gitcollect import WEEKDAY_ZH
from .plan import Item, Plan


def _fmt_date(value: str) -> str:
    try:
        d = date.fromisoformat(value)
    except (TypeError, ValueError):
        return value or "—"
    return f"{value[5:]} {WEEKDAY_ZH[d.weekday()]}"


def _evidence_lines(ev: ItemEvidence, max_commits: int = 3) -> list[str]:
    lines: list[str] = []
    if not ev.item.bound:
        lines.append("- 证据：未绑定路径（在清单里给该项加 `paths: [\"src/**\"]` 才会自动关联）")
    else:
        if ev.commits:
            for commit in ev.commits[-max_commits:]:
                lines.append(f"- 提交：`{commit.short}` {commit.local_time} {commit.subject}")
            if len(ev.commits) > max_commits:
                lines.append(f"- 另有 {len(ev.commits) - max_commits} 条相关提交")
        if ev.dirty:
            files = "、".join(f"`{f.path}`" for f in ev.dirty[:5])
            more = f" 等 {len(ev.dirty)} 个文件" if len(ev.dirty) > 5 else ""
            lines.append(f"- 未提交：{files}{more}")
        if not ev.commits and not ev.dirty:
            lines.append("- 证据：窗口内没有相关改动")
    return lines


def _item_block(item: Item, ev: ItemEvidence, show_notes: bool) -> list[str]:
    lines = [f"### {item.id} {item.title}", ""]
    if item.acceptance:
        lines.append(f"- 验收：{item.acceptance}")
    if show_notes and item.notes:
        for note in item.notes[-3:]:
            lines.append(f"- 进展：{note}")
    if item.blockers:
        for blocker in item.blockers:
            lines.append(f"- 问题：{blocker}")
    for issue in item.issues:
        lines.append(f"- 遗留：{issue}")
    lines.extend(_evidence_lines(ev))
    lines.append("")
    return lines


def render_progress(plan: Plan, bundle: Bundle, summary: str | None, report_date: date) -> str:
    if not plan.active_items():
        return (
            f"# 项目进展 · {plan.display_title} · {_fmt_date(report_date.isoformat())}\n\n"
            "清单里还没有需求项，先用 `self-reporter plan import "
            f"{plan.name} <需求文档>` 或 `plan add {plan.name} \"需求标题\"` 建条目。\n"
        )
    items = plan.active_items()
    counts = plan.counts()
    total = len(items)
    done = counts.get("done", 0)
    rate = f"{round(done * 100 / total)}%" if total else "0%"

    summary_line = (
        f"> 需求 {total} 项：已完成 {done} · 进行中 {counts.get('doing', 0)} · "
        f"受阻 {counts.get('blocked', 0)} · 未开始 {counts.get('todo', 0)}（完成率 {rate}）"
    )

    lines = [
        f"# 项目进展 · {plan.display_title} · {_fmt_date(report_date.isoformat())}",
        "",
        summary_line,
        "",
    ]

    if summary and summary.strip():
        lines.extend([summary.strip(), ""])

    lines.extend(["## 状态总表", "", "| ID | 需求 | 状态 | 最后活动 | 证据 |", "|---|---|---|---|---|"])
    for item in items:
        ev = bundle.get(item)
        last = ev.last_date[5:] if ev.last_date else "—"
        lines.append(f"| {item.id} | {item.title} | {item.status_zh} | {last} | {ev.summary()} |")
    lines.append("")

    sections = [
        ("done", "已完成", True),  # 已完成项也展示备注：完成依据就记在这里
        ("doing", "进行中", True),
        ("blocked", "受阻", True),
        ("todo", "未开始", False),
    ]
    for status, heading, show_notes in sections:
        picked = [i for i in items if i.status == status]
        if not picked:
            continue
        if status == "todo":
            lines.extend([f"## {heading}", ""])
            for item in picked:
                acc = f"（验收：{item.acceptance}）" if item.acceptance else ""
                lines.append(f"- {item.id} {item.title}{acc}")
            lines.append("")
        else:
            lines.extend([f"## {heading}", ""])
            for item in picked:
                lines.extend(_item_block(item, bundle.get(item), show_notes))

    if bundle.unclassified or bundle.unclassified_dirty:
        lines.extend(["## 未归类改动", ""])
        if bundle.classified:
            lines.append("以下提交没有匹配任何需求项绑定的路径，确认是漏项还是无关改动：")
        else:
            lines.append("清单里还没有需求项绑定 `paths`，本次没有做归类；以下改动都尚未归入任何需求：")
        lines.append("")
        for repo_name, commit in bundle.unclassified[-15:]:
            lines.append(f"- {repo_name}：`{commit.short}` {commit.local_time} {commit.subject}")
        if len(bundle.unclassified) > 15:
            lines.append(f"- 另有 {len(bundle.unclassified) - 15} 条未列出")
        if bundle.unclassified_dirty:
            lines.extend(["", "未提交且未归入需求："])
            for repo_name, dirty in bundle.unclassified_dirty[:10]:
                lines.append(f"- {repo_name}：`{dirty.path}`（{dirty.status}）")
            if len(bundle.unclassified_dirty) > 10:
                lines.append(f"- 另有 {len(bundle.unclassified_dirty) - 10} 个未列出")
        lines.append("")

    col = bundle.collection
    deferred = counts.get("deferred", 0)
    lines.extend(
        [
            "---",
            "",
            f"证据窗口：{col.start[:16]} → {col.end[:16]}；涉及 {len(col.repos)} 个有活动的仓库"
            f"（共扫描 {col.scanned_repos} 个，耗时 {col.duration_ms / 1000:.1f}s）；"
            "状态以清单为准，证据只说明相关改动是否存在。",
        ]
    )
    if deferred:
        lines.append(f"另有 {deferred} 项暂不排期，默认不汇报，未计入完成率。")
    if bundle.dismissed:
        lines.append(f"另有 {len(bundle.dismissed)} 条已确认无关的提交，不再列入未归类改动。")
    return "\n".join(lines).rstrip() + "\n"


def report_path(reports_root: Path, plan: Plan, report_date: date) -> Path:
    return reports_root / plan.name / f"{report_date.isoformat()}-progress.md"


def status_digest(plan: Plan, bundle: Bundle) -> str:
    """给 agent 读的证据摘要：每项需求 + 证据 + 未归类改动。"""
    counts = plan.counts()
    items = plan.active_items()
    header = (
        f"- 需求 {len(items)} 项：已完成 {counts.get('done', 0)} · 进行中 {counts.get('doing', 0)} · "
        f"受阻 {counts.get('blocked', 0)} · 未开始 {counts.get('todo', 0)}"
    )
    if counts.get("deferred"):
        header += f"（另有 {counts['deferred']} 项暂不排期，已忽略）"
    lines = [
        f"# 需求证据 · {plan.display_title}",
        "",
        header,
        f"- 证据窗口：{bundle.collection.start[:16]} → {bundle.collection.end[:16]}",
        "",
    ]
    for item in items:
        ev = bundle.get(item)
        lines.append(f"## {item.id} {item.title}（{item.status_zh}）")
        lines.append("")
        if item.acceptance:
            lines.append(f"- 验收：{item.acceptance}")
        for note in item.notes[-3:]:
            lines.append(f"- 进展：{note}")
        for blocker in item.blockers:
            lines.append(f"- 问题：{blocker}")
        lines.extend(_evidence_lines(ev))
        lines.append("")

    if bundle.unclassified or bundle.unclassified_dirty:
        lines.extend(["## 未归类改动", ""])
        if not bundle.classified:
            lines.extend(["> 没有任何需求项配置 `paths`，本次未做归类。", ""])
        for repo_name, commit in bundle.unclassified[-15:]:
            lines.append(f"- {repo_name}：`{commit.short}` {commit.local_time} {commit.subject}")
        if bundle.unclassified_dirty:
            lines.extend(["", "未提交且未归入需求："])
            for repo_name, dirty in bundle.unclassified_dirty[:10]:
                lines.append(f"- {repo_name}：`{dirty.path}`（{dirty.status}）")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
