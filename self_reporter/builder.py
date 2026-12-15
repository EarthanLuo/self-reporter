from __future__ import annotations

from datetime import date
from pathlib import Path

from .gitcollect import WEEKDAY_ZH, Collection, is_noise
from .notes import Note

STATUS_LABEL = {
    "M": "修改",
    "A": "新增",
    "D": "删除",
    "R": "重命名",
    "C": "复制",
    "??": "未跟踪",
    "UU": "冲突",
    "AM": "新增后修改",
    "MM": "修改后暂存",
}


def _fmt_period_label(col: Collection) -> str:
    day = date.fromisoformat(col.date)
    if col.period == "day":
        return f"日报 · {col.date} {WEEKDAY_ZH[day.weekday()]}"
    start = date.fromisoformat(col.start_date)
    return f"周报 · {col.start_date}（{WEEKDAY_ZH[start.weekday()]}）~ {col.date}（{WEEKDAY_ZH[day.weekday()]}）"


def _daily_breakdown(col: Collection) -> list[str]:
    per_day: dict[str, list[int]] = {}
    for repo in col.repos:
        for c in repo.commits:
            d = c.committed_at[:10]
            slot = per_day.setdefault(d, [0, 0, 0])
            slot[0] += 1
            slot[1] += c.insertions
            slot[2] += c.deletions
    if len(per_day) <= 1:
        return []
    lines = ["## 按日分布", "", "| 日期 | 提交 | 新增 | 删除 |", "|---|---:|---:|---:|"]
    for d in sorted(per_day):
        commits, ins, dels = per_day[d]
        wd = WEEKDAY_ZH[date.fromisoformat(d).weekday()]
        lines.append(f"| {d} {wd} | {commits} | +{ins} | -{dels} |")
    lines.append("")
    return lines


def _repo_files(repo) -> list:
    """提交涉及的文件，剔除噪音路径。"""
    seen: dict[str, object] = {}
    for c in repo.commits:
        for f in c.files:
            if is_noise(f.path):
                continue
            seen.setdefault(f.path, f)
    return list(seen.values())


def render_report(col: Collection, notes: list[Note], summary: str | None) -> str:
    lines = [f"# {_fmt_period_label(col)}", ""]

    if summary and summary.strip():
        lines.extend([summary.strip(), ""])

    lines.extend(["## 提交明细", ""])
    if not col.repos or col.commit_count == 0:
        lines.extend(["该窗口内匹配作者没有提交记录。", ""])
    for repo in col.repos:
        if not repo.commits:
            continue
        lines.append(f"### {repo.name}")
        lines.extend(["", f"{len(repo.commits)} commits，+{repo.insertions} / -{repo.deletions}", ""])
        for c in repo.commits:
            files = [_unquote_path(f.path) for f in c.files if not is_noise(f.path)]
            shown = "，".join(files[:3])
            extra = f" 等 {len(files)} 个文件" if len(files) > 3 else ""
            lines.append(
                f"- `{c.local_time}` `{c.short}` {c.subject}"
                f"（+{c.insertions}/-{c.deletions}{'，' + shown + extra if shown else ''}）"
            )
        lines.append("")

    dirty = [r for r in col.repos if r.worktree]
    if dirty:
        lines.extend(["## 进行中（未提交）", ""])
        for repo in dirty:
            lines.extend(
                [
                    f"### {repo.name}",
                    "",
                    f"{len(repo.worktree)} 个条目（含目录），{repo.worktree_summary()}",
                    "",
                ]
            )
            for f in repo.worktree[:15]:
                label = STATUS_LABEL.get(f.status, f.status)
                if "?" in f.status:
                    lines.append(f"- `{f.path}`（{label}，行数未统计）")
                else:
                    lines.append(f"- `{f.path}`（{label}，+{f.insertions}/-{f.deletions}）")
            if len(repo.worktree) > 15:
                lines.append(f"- 另有 {len(repo.worktree) - 15} 个条目未列出")
            lines.append("")

    if col.commit_count:
        lines.extend(
            [
                "## 代码统计",
                "",
                "| 仓库 | 提交 | 新增 | 删除 | 涉及文件 |",
                "|---|---:|---:|---:|---:|",
            ]
        )
        for repo in col.repos:
            if not repo.commits:
                continue
            lines.append(
                f"| {repo.name} | {len(repo.commits)} | +{repo.insertions} | -{repo.deletions} | "
                f"{len(repo.files())} |"
            )
        all_files = {p for r in col.repos for p in r.files()}
        lines.append(
            f"| **合计** | {col.commit_count} | +{col.insertions} | -{col.deletions} | {len(all_files)} |"
        )
        lines.append("")

    lines.extend(_daily_breakdown(col))

    plain_notes = [n for n in notes if n.type == "note"]
    todos = [n for n in notes if n.type == "todo"]
    if plain_notes:
        lines.extend(["## 笔记", ""])
        for n in plain_notes:
            tags = f" `{' '.join('#' + t for t in n.tags)}`" if n.tags else ""
            lines.append(f"- {n.date} {n.text}{tags}")
        lines.append("")
    if todos:
        lines.extend(["## 待办", ""])
        for n in todos:
            mark = "x" if n.done else " "
            tags = f" `{' '.join('#' + t for t in n.tags)}`" if n.tags else ""
            lines.append(f"- [{mark}] {n.text}{tags}")
        lines.append("")

    if col.errors:
        lines.extend(["## 采集警告", ""])
        lines.extend(f"- {e}" for e in col.errors)
        lines.append("")

    lines.extend(
        [
            "---",
            "",
            f"窗口：{col.start} → {col.end}；扫描 {col.scanned_repos} 个仓库，"
            f"耗时 {col.duration_ms / 1000:.1f}s；未提交改动反映快照采集时的状态。",
        ]
    )
    return "\n".join(lines).rstrip() + "\n"


def _unquote_path(path: str) -> str:
    if len(path) > 1 and path.startswith('"') and path.endswith('"'):
        return path.strip('"')
    return path


def report_path(cfg_data_dir: Path, col: Collection, reports_dir: Path | None = None) -> Path:
    name = f"{col.date}-{col.period}.md"
    return (reports_dir or (cfg_data_dir / "reports")) / name
