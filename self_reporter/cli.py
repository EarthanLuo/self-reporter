from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from datetime import date, timedelta
from pathlib import Path

from . import brief, builder, evidence, export, gitcollect, progress
from . import plan as plan_mod
from .config import ConfigError, load_config, resource_path, set_reports_dir, write_default_config
from .notes import NoteStore

SKELETONS = {
    "team": """## 概览
（3-5 句：这段时间的主线是什么，做到什么程度）

## 关键进展
- （按主题聚合，写交付结果或解决的问题，不要逐条抄提交标题）

## 进行中
- （未提交的工作 → 当前状态 → 预计完成）

## 问题与风险
- （问题 → 影响 → 需要谁支持；没有就删掉这段）

## 下一步
- （只写采集、笔记或用户口述支持的下一步；没有就写"待确认"）
""",
    "manager": """## 概览
（1-3 句，先说结论：做成了什么、推进到哪一步）

## 关键进展
- （结果 + 可验证的影响或数字；不写文件路径和实现细节）

## 风险与需要的支持
- （风险 → 影响 → 需要的决策或资源）

## 下一步
- （下一个里程碑与时间点）
""",
    "self": """## 概览
（一句话：今天/本周实际推进了什么）

## 做了什么
- （可以带技术细节：模块、文件、踩到的坑）

## 卡住的
- （具体阻塞点，以及已经查到的线索）

## 接下来
- （最近要做的两三件事）
""",
}


def _today() -> date:
    return date.today()


def _parse_date(value: str | None) -> date:
    if not value:
        return _today()
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise SystemExit(f"--date 需要 YYYY-MM-DD: {value}") from exc


def _store(cfg) -> NoteStore:
    return NoteStore(cfg.notes_file)


def _print_notes(notes) -> None:
    if not notes:
        print("（无笔记）")
        return
    for n in notes:
        mark = "x" if n.done else " "
        tags = f"  #{' #'.join(n.tags)}" if n.tags else ""
        kind = "TODO" if n.type == "todo" else "NOTE"
        print(f"#{n.id:<3} {n.date} [{mark}] {kind} {n.text}{tags}")


def cmd_init(args) -> int:
    target = write_default_config(Path(args.path).expanduser() if args.path else None)
    if getattr(args, "reports_dir", None):
        target = set_reports_dir(args.reports_dir, Path(args.path).expanduser() if args.path else None)
    print(f"配置: {target}")
    cfg = load_config()
    cfg.ensure_dirs()
    print(f"数据目录: {cfg.report.data_dir}")
    if cfg.report.reports_dir:
        print(f"报告目录: {cfg.reports_dir}（来自配置）")
    else:
        print(f"报告目录: {cfg.reports_dir}（默认，未指定）")
        print("提示: 用 `self-reporter init --reports-dir <路径>` 指定后续报告的存放目录。")
    if not cfg.author.names:
        print("提示: 在配置的 [author].names 里填你的 git name/email，否则会收集所有人的提交。")
    return 0


PROGRESS_SKELETONS = {
    "team": """## 概览
（2-3 句：对照需求清单，整体推进到哪一步；先说结论和完成率）

## 本轮推进
- （需求 ID：从什么状态到什么状态，依据是哪个提交/文件；只写清单和证据支持的变化）

## 卡住的地方
- （需求 ID → 问题 → 影响 → 需要什么支持）

## 下一步
- （优先做哪几项需求，为什么，预计多久）
""",
    "manager": """## 概览
（1-3 句，先说结论：需求完成到什么程度）

## 关键进展
- （需求 ID + 交付结果 + 可验证的影响；不写文件路径）

## 风险与需要的支持
- （需求 ID → 风险 → 需要的决策或资源）

## 下一步
- （下一个里程碑与时间点）
""",
    "self": """## 概览
（一句话：对照清单今天/本周实际推进了什么）

## 本轮推进
- （可以带技术细节：模块、文件、踩到的坑）

## 卡点
- （具体阻塞点，以及已经查到的线索）

## 接下来
- （最近要做的两三件事，最好对到需求 ID）
""",
}


BRIEF_SKELETON = """## 结论
（2-3 句：整体做到什么程度，最关键的一件事是什么）

## 关键进展
- （最多 3 条，写结果和影响，不写文件路径、模块名和提交号）

## 风险与卡点
- （会影响目标达成的事，以及需要谁给什么支持；没有就删掉这段）

## 下一步
- （最重要的一到两步，尽量带时间点）
"""


def cmd_guide(args) -> int:
    if args.kind == "brief":
        print("<!-- 一页简报骨架：给只看目标与结果的人；替换括号提示后交给 brief --body -->")
        print(BRIEF_SKELETON, end="")
        return 0
    table = PROGRESS_SKELETONS if args.kind == "progress" else SKELETONS
    if args.audience not in table:
        raise SystemExit(f"--audience 只能是 {'/'.join(table)}")
    hint = "build --summary" if args.kind == "activity" else "report --summary"
    print(f"<!-- 摘要骨架 · kind={args.kind} audience={args.audience}：替换括号提示后写入临时文件，再交给 {hint} -->")
    print(table[args.audience], end="")
    return 0


def cmd_config(args) -> int:
    cfg = load_config()
    print(f"配置文件: {cfg.source or '（未找到，使用默认值）'}")
    print(f"数据目录: {cfg.report.data_dir}")
    if cfg.report.reports_dir:
        print(f"报告目录: {cfg.reports_dir}（来自配置）")
    else:
        print(f"报告目录: {cfg.reports_dir}（默认，未指定）")
    print(f"作者过滤: {', '.join(cfg.author.names) if cfg.author.names else '（不过滤，全部作者）'}")
    print(f"扫描根: {', '.join(str(r) for r in cfg.scan.roots) or '（无）'}")
    print(f"显式仓库: {', '.join(str(r) for r in cfg.scan.repos) or '（无）'}")
    return 0


def cmd_repos(args) -> int:
    cfg = load_config()
    day = _parse_date(args.date)
    start, end_exclusive, _ = gitcollect.period_window(day, args.period)
    end = end_exclusive - timedelta(seconds=1)
    repos, errors = gitcollect.discover_repos(cfg)
    print(f"发现 {len(repos)} 个仓库（窗口 {start} → {end}）")
    for repo in repos:
        try:
            n = len(gitcollect.collect_repo(repo, start, end_exclusive, cfg.author))
        except RuntimeError as exc:
            print(f"  ! {repo} 读取失败: {exc}")
            continue
        print(f"  {'*' if n else ' '} {gitcollect._repo_label(repo, cfg)}  ({n} commits)  {repo}")
    for e in errors:
        print(f"  ! {e}")
    return 0


def _snapshot_path(cfg, col) -> Path:
    return cfg.work_dir / f"collect-{col.period}-{col.date}.json"


def _save_snapshot(cfg, col) -> Path:
    path = _snapshot_path(cfg, col)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(col.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _load_snapshot(path: Path):
    if not path.is_file():
        raise SystemExit(f"快照文件不存在: {path}")
    return gitcollect.collection_from_dict(json.loads(path.read_text(encoding="utf-8")))


def _collect(cfg, args):
    return gitcollect.collect(
        cfg, _parse_date(args.date), args.period,
        include_worktree=not getattr(args, "no_worktree", False),
    )


def _commit_keys(col) -> set[tuple[str, str]]:
    return {(r.name, c.hash) for r in col.repos for c in r.commits}


def cmd_digest(args) -> int:
    cfg = load_config()
    if args.from_json:
        col = _load_snapshot(Path(args.from_json).expanduser())
        print(gitcollect.digest_markdown(col, args.limit or cfg.report.max_commits_per_repo), end="")
        return 0
    col = _collect(cfg, args)
    print(gitcollect.digest_markdown(col, args.limit or cfg.report.max_commits_per_repo), end="")
    snapshot = _save_snapshot(cfg, col)
    print(f"\n快照: {snapshot}")
    return 0


def cmd_collect(args) -> int:
    cfg = load_config()
    col = _collect(cfg, args)
    if args.out:
        out = Path(args.out).expanduser()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(col.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        out = _save_snapshot(cfg, col)
    print(f"JSON: {out}")
    print(
        f"{col.commit_count} commits，+{col.insertions} / -{col.deletions}，"
        f"{len(col.repos)} 个仓库有活动，未提交改动 {col.dirty_count} 个条目（含目录）"
    )
    for e in col.errors:
        print(f"警告: {e}", file=sys.stderr)
    return 0


def _collect_and_write(args, summary: str | None, col) -> Path:
    cfg = load_config(required=True)
    notes = [] if args.no_notes else _store(cfg).between(col.start_date, col.date)
    text = builder.render_report(col, notes, summary)
    target = builder.report_path(cfg.report.data_dir, col, cfg.reports_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and not args.force:
        raise SystemExit(f"报告已存在: {target}（加 --force 覆盖）")
    target.write_text(text, encoding="utf-8")
    if args.stdout:
        print(text)
    return target


def cmd_build(args) -> int:
    summary = None
    if args.summary:
        if args.summary == "-":
            summary = sys.stdin.read()
        else:
            path = Path(args.summary).expanduser()
            if not path.is_file():
                raise SystemExit(f"摘要文件不存在: {path}")
            summary = path.read_text(encoding="utf-8")

    cfg = load_config(required=True)
    if args.from_json:
        col = _load_snapshot(Path(args.from_json).expanduser())
    else:
        col = _collect(cfg, args)
        snapshot = _snapshot_path(cfg, col)
        if snapshot.is_file():
            try:
                old = _load_snapshot(snapshot)
            except (OSError, ValueError, KeyError):
                old = None
            if old is not None and _commit_keys(old) != _commit_keys(col):
                diff = len(_commit_keys(col) ^ _commit_keys(old))
                print(
                    f"提示: 重新采集与快照 {snapshot} 不一致（{diff} 条提交不同）；"
                    f"如需与摘要严格一致，请改用 --from {snapshot}",
                    file=sys.stderr,
                )

    target = _collect_and_write(args, summary, col)
    print(f"报告: {target}")
    return 0


def cmd_notes(args) -> int:
    cfg = load_config(required=True)
    store = _store(cfg)
    if args.notes_cmd == "add":
        text = " ".join(args.text).strip()
        note = store.add(text, _parse_date(args.date), args.type, args.tag)
        print(f"已添加 #{note.id} {note.date} {note.type}: {note.text}")
        return 0
    if args.notes_cmd == "list":
        day = _parse_date(args.date)
        if getattr(args, "days", None) is not None:
            _, _, start_date = gitcollect.days_window(day, args.days)
        else:
            _, _, start_date = gitcollect.period_window(day, args.period)
        notes = store.load() if args.all else store.between(start_date.isoformat(), day.isoformat())
        _print_notes(notes)
        return 0
    if args.notes_cmd == "done":
        note = store.set_done(args.id, not args.undone)
        print(f"#{note.id} -> {'done' if note.done else 'open'}: {note.text}")
        return 0
    raise SystemExit("未知 notes 子命令")


def _read_doc(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    doc = Path(path).expanduser()
    if not doc.is_file():
        raise SystemExit(f"文档不存在: {doc}")
    return doc.read_text(encoding="utf-8")


def _plan_store(cfg):
    return plan_mod.PlanStore(cfg.plans_dir)


def _load_plan(cfg, name: str):
    try:
        return _plan_store(cfg).load(name)
    except FileNotFoundError as exc:
        raise SystemExit(str(exc)) from exc


def _print_plan(plan) -> None:
    counts = plan.counts()
    print(f"# {plan.display_title}")
    print(f"清单: {plan.name}    需求 {len(plan.items)} 项：已完成 {counts['done']} · "
          f"进行中 {counts['doing']} · 受阻 {counts['blocked']} · 未开始 {counts['todo']} · "
          f"暂不排期 {counts['deferred']}")
    if plan.repos:
        print(f"默认仓库: {', '.join(plan.repos)}")
    print()
    print("| ID | 需求 | 状态 | 验收 | 证据路径 |")
    print("|---|---|---|---|---|")
    for item in plan.display_items():
        paths = "、".join(item.paths) if item.paths else "—"
        print(f"| {item.id} | {item.title} | {item.status_zh} | {item.acceptance or '—'} | {paths} |")
    for item in plan.display_items():
        if item.notes or item.blockers:
            print(f"\n{item.id} {item.title}")
            for note in item.notes:
                print(f"  · 进展：{note}")
            for blocker in item.blockers:
                print(f"  · 问题：{blocker}")


def cmd_plan(args) -> int:
    cfg = load_config(required=True)
    store = _plan_store(cfg)
    cmd = args.plan_cmd

    if cmd == "ls":
        names = store.names()
        if not names:
            print("（还没有清单：self-reporter plan new <名字> 或 plan import <名字> <需求文档>）")
            return 0
        for name in names:
            plan = store.load(name)
            c = plan.counts()
            print(f"{name:<18} {plan.display_title}    {len(plan.items)} 项"
                  f"（完成 {c['done']} / 进行 {c['doing']} / 受阻 {c['blocked']} / 未开始 {c['todo']}"
                  f" / 暂不排期 {c['deferred']}）")
        return 0

    if cmd == "new":
        if store.exists(args.plan):
            raise SystemExit(f"清单已存在: {store.path(args.plan)}")
        plan = store.create(args.plan, args.title or "", args.repos)
        if args.from_doc:
            plan, added = plan_mod.import_markdown(args.plan, _read_doc(args.from_doc), plan)
            store.save(plan)
            print(f"从需求文档导入 {len(added)} 条")
        print(f"清单: {store.path(args.plan)}")
        return 0

    if cmd == "import":
        text = _read_doc(args.doc)
        plan = store.load(args.plan) if store.exists(args.plan) else store.create(
            args.plan, args.title or "", args.repos
        )
        plan, added = plan_mod.import_markdown(args.plan, text, plan)
        store.save(plan)
        for item in added:
            print(f"+ {item.id} {item.title}（{item.status_zh}）")
        print(f"清单: {store.path(args.plan)}（共 {len(plan.items)} 项）")
        return 0

    plan = _load_plan(cfg, args.plan)

    if cmd == "show":
        _print_plan(plan)
        return 0

    if cmd == "add":
        item = plan_mod.Item(
            id="",
            title=args.title,
            status=args.status,
            acceptance=args.acceptance or "",
            paths=list(args.paths or []),
            repos=list(args.repos or []),
        )
        plan.insert(item, after=args.after)
        store.save(plan)
        print(f"+ {item.id} {item.title}（{item.status_zh}）")
        return 0

    if cmd == "set":
        item = plan.find(args.id)
        if args.status:
            item.status = args.status
            item.done_at = date.today().isoformat() if args.status == "done" else None
        if args.note:
            item.notes.append(f"{date.today().isoformat()} {args.note}")
        if args.blocker:
            item.blockers.append(args.blocker)
        if args.acceptance is not None:
            item.acceptance = args.acceptance
        if args.paths is not None:
            item.paths = list(args.paths)
        if args.repos is not None:
            item.repos = list(args.repos)
        store.save(plan)
        print(f"{item.id} → {item.status_zh}：{item.title}")
        return 0

    if cmd == "issue":
        item = plan.find(args.id)
        item.issues.append(args.text)
        store.save(plan)
        print(f"{item.id} 遗留：{args.text}")
        return 0

    if cmd == "dismiss":
        added = []
        for value in args.hashes:
            key = value.strip()
            if not key or key in plan.dismissed:
                continue
            plan.dismissed.append(key)
            added.append(key)
        store.save(plan)
        print(f"已标记无关：{', '.join(added) if added else '（无新增）'}（共 {len(plan.dismissed)} 条）")
        return 0

    if cmd == "rm":
        item = plan.find(args.id)
        plan.items.remove(item)
        plan.renumber()
        store.save(plan)
        print(f"- {item.id} {item.title}（其余条目已重编号）")
        return 0

    raise SystemExit("未知 plan 子命令")


def _gather_evidence(args):
    cfg = load_config(required=True)
    plan = _load_plan(cfg, args.plan)
    day = _parse_date(args.date)
    start, end_exclusive, start_date = gitcollect.days_window(day, args.days)
    col = gitcollect.collect_window(
        cfg, start, end_exclusive, day, f"{args.days}d", start_date,
        include_worktree=not getattr(args, "no_worktree", False),
    )
    return cfg, plan, col, evidence.gather(col, plan)


def cmd_status(args) -> int:
    cfg, plan, col, bundle = _gather_evidence(args)
    print(progress.status_digest(plan, bundle), end="")
    snapshot = _save_snapshot(cfg, col)
    print(f"\n快照: {snapshot}")
    for err in col.errors:
        print(f"警告: {err}", file=sys.stderr)
    return 0


def cmd_report(args) -> int:
    cfg = load_config(required=True)
    plan = _load_plan(cfg, args.plan)
    day = _parse_date(args.date)

    if args.from_json:
        col = _load_snapshot(Path(args.from_json).expanduser())
        try:
            day = date.fromisoformat(col.date)
        except ValueError:
            pass
    else:
        start, end_exclusive, start_date = gitcollect.days_window(day, args.days)
        col = gitcollect.collect_window(
            cfg, start, end_exclusive, day, f"{args.days}d", start_date,
            include_worktree=not args.no_worktree,
        )

    summary = None
    if args.summary:
        summary = sys.stdin.read() if args.summary == "-" else _read_doc(args.summary)

    text = progress.render_progress(plan, evidence.gather(col, plan), summary, day)
    target = progress.report_path(cfg.reports_dir, plan, day)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and not args.force:
        raise SystemExit(f"报告已存在: {target}（加 --force 覆盖）")
    target.write_text(text, encoding="utf-8")
    if args.stdout:
        print(text)
    print(f"报告: {target}")
    return 0


def cmd_brief(args) -> int:
    cfg = load_config(required=True)
    plan = _load_plan(cfg, args.plan)
    day = _parse_date(args.date)

    if args.from_json:
        col = _load_snapshot(Path(args.from_json).expanduser())
        try:
            day = date.fromisoformat(col.date)
        except ValueError:
            pass
    else:
        start, end_exclusive, start_date = gitcollect.days_window(day, args.days)
        col = gitcollect.collect_window(
            cfg, start, end_exclusive, day, f"{args.days}d", start_date,
            include_worktree=not args.no_worktree,
        )

    body = None
    if args.body:
        body = sys.stdin.read() if args.body == "-" else _read_doc(args.body)

    text = brief.render_brief(plan, evidence.gather(col, plan), body, day, args.days)
    target = brief.brief_path(cfg.reports_dir, plan, day)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and not args.force:
        raise SystemExit(f"简报已存在: {target}（加 --force 覆盖）")
    target.write_text(text, encoding="utf-8")
    if args.stdout:
        print(text)
    print(f"简报: {target}")
    if args.pdf:
        try:
            html_path, pdf_path = export.export_pdf(target)
        except export.ExportError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"PDF: {pdf_path}\nHTML: {html_path}")
    return 0


def cmd_export(args) -> int:
    path = Path(args.path).expanduser()
    try:
        if args.html_only:
            html_path = export.write_html(path)
            print(f"HTML: {html_path}")
            return 0
        html_path, pdf_path = export.export_pdf(
            path, Path(args.out).expanduser() if args.out else None
        )
    except export.ExportError as exc:
        raise SystemExit(str(exc)) from exc
    print(f"PDF: {pdf_path}\nHTML: {html_path}")
    return 0


def _skill_invoke() -> str:
    if getattr(sys, "frozen", False):
        path = Path(sys.executable).resolve().as_posix()
        return f'"{path}"' if " " in path else path
    exe = shutil.which("self-reporter")
    if exe:
        path = Path(exe).as_posix()
        return f'"{path}"' if " " in path else path
    root = Path(__file__).resolve().parent.parent
    return f"uv run --project {root.as_posix()} self-reporter"


def cmd_mcp(args) -> int:
    from . import mcp
    return mcp.serve()


def cmd_install_skill(args) -> int:
    src = resource_path("SKILL.md")
    if src is None:
        raise SystemExit("找不到 SKILL.md（安装包缺少 skill 资源）")
    skills_dir = Path(
        args.dir or os.environ.get("SELF_REPORTER_SKILLS_DIR") or (Path.home() / ".agents" / "skills")
    ).expanduser()
    target = skills_dir / "self-reporter" / "SKILL.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    text = src.read_text(encoding="utf-8").replace("{{SELF_REPORTER_INVOKE}}", _skill_invoke())
    target.write_text(text, encoding="utf-8")
    print(f"skill: {target}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="self-reporter",
        description="采集 git 提交与笔记，生成日报/周报（报告正文由 agent 撰写）",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_window(sp):
        sp.add_argument("--period", choices=["day", "week"], default="day", help="day=日报，week=本周至今")
        sp.add_argument("--date", help="YYYY-MM-DD，默认今天")

    sp = sub.add_parser("init", help="生成默认配置（首次使用可指定报告目录）")
    sp.add_argument("--path", help="配置写入路径")
    sp.add_argument("--reports-dir", help="后续报告输出目录（写入 [report].reports_dir）")
    sp.set_defaults(func=cmd_init)

    sp = sub.add_parser("config", help="显示生效配置")
    sp.set_defaults(func=cmd_config)

    sp = sub.add_parser("repos", help="列出发现的仓库及窗口内提交数")
    add_window(sp)
    sp.set_defaults(func=cmd_repos)

    sp = sub.add_parser("guide", help="打印摘要骨架（按受众/报告类型）")
    sp.add_argument("--audience", choices=sorted(SKELETONS), default="team", help="默认 team")
    sp.add_argument("--kind", choices=["activity", "progress", "brief"], default="activity",
                    help="activity=活动视图摘要，progress=需求进度摘要，brief=一页简报")
    sp.set_defaults(func=cmd_guide)

    sp = sub.add_parser("digest", help="输出采集摘要 markdown（给 agent 读）")
    add_window(sp)
    sp.add_argument("--limit", type=int, help="每个仓库最多列出多少条提交")
    sp.add_argument("--from", dest="from_json", help="从已有 JSON 快照渲染，不重新采集")
    sp.add_argument("--no-worktree", action="store_true", help="不采集未提交改动")
    sp.set_defaults(func=cmd_digest)

    sp = sub.add_parser("collect", help="采集并写出完整 JSON")
    add_window(sp)
    sp.add_argument("--out", help="JSON 输出路径")
    sp.add_argument("--no-worktree", action="store_true", help="不采集未提交改动")
    sp.set_defaults(func=cmd_collect)

    sp = sub.add_parser("build", help="生成报告 markdown 文件")
    add_window(sp)
    sp.add_argument("--summary", help="agent 撰写的摘要 markdown；- 表示 stdin")
    sp.add_argument("--from", dest="from_json", help="从 JSON 快照生成，保证与摘要看到的事实一致")
    sp.add_argument("--no-notes", action="store_true", help="不附带笔记")
    sp.add_argument("--no-worktree", action="store_true", help="不采集未提交改动")
    sp.add_argument("--force", action="store_true", help="覆盖已存在的报告")
    sp.add_argument("--stdout", action="store_true", help="同时打印到终端")
    sp.set_defaults(func=cmd_build)

    sp = sub.add_parser("notes", help="笔记与待办")
    nsub = sp.add_subparsers(dest="notes_cmd", required=True)
    n = nsub.add_parser("add", help="加一条笔记/待办")
    n.add_argument("text", nargs="+")
    n.add_argument("--date", help="YYYY-MM-DD，默认今天")
    n.add_argument("--type", choices=["note", "todo"], default="note")
    n.add_argument("--tag", action="append", default=[], help="可重复")
    n.set_defaults(func=cmd_notes)
    n = nsub.add_parser("list", help="列出窗口内笔记（含未完成待办）")
    add_window(n)
    n.add_argument("--days", type=int, help="最近 N 天（含 date 当天）；优先于 --period")
    n.add_argument("--all", action="store_true", help="列出全部历史笔记")
    n.set_defaults(func=cmd_notes)
    n = nsub.add_parser("done", help="标记待办完成/未完成")
    n.add_argument("id", type=int)
    n.add_argument("--undone", action="store_true", help="改回未完成")
    n.set_defaults(func=cmd_notes)

    sp = sub.add_parser("plan", help="需求清单：项目进度的基线")
    psub = sp.add_subparsers(dest="plan_cmd", required=True)

    p_new = psub.add_parser("ls", help="列出清单")
    p_new.set_defaults(func=cmd_plan)

    p_new = psub.add_parser("new", help="新建清单")
    p_new.add_argument("plan")
    p_new.add_argument("--title", default="")
    p_new.add_argument("--repos", nargs="*", default=[])
    p_new.add_argument("--from", dest="from_doc", help="同时从需求文档导入条目")
    p_new.set_defaults(func=cmd_plan)

    p_new = psub.add_parser("import", help="从需求文档导入条目")
    p_new.add_argument("plan")
    p_new.add_argument("doc", help="需求文档路径，- 表示 stdin")
    p_new.add_argument("--title", default="")
    p_new.add_argument("--repos", nargs="*", default=[])
    p_new.set_defaults(func=cmd_plan)

    p_new = psub.add_parser("show", help="打印清单")
    p_new.add_argument("plan")
    p_new.set_defaults(func=cmd_plan)

    p_new = psub.add_parser("add", help="手动加一条需求")
    p_new.add_argument("plan")
    p_new.add_argument("title")
    p_new.add_argument("--acceptance", default="")
    p_new.add_argument("--paths", nargs="*", default=[])
    p_new.add_argument("--repos", nargs="*", default=[])
    p_new.add_argument("--status", choices=list(plan_mod.STATUSES), default="todo")
    p_new.add_argument("--after", help="插到哪个 ID 之后（默认插到在排期块末尾），后续 ID 顺位 +1")
    p_new.set_defaults(func=cmd_plan)

    p_new = psub.add_parser("set", help="改状态/进展/问题/验收/路径")
    p_new.add_argument("plan")
    p_new.add_argument("id")
    p_new.add_argument("--status", choices=list(plan_mod.STATUSES))
    p_new.add_argument("--note")
    p_new.add_argument("--blocker")
    p_new.add_argument("--acceptance")
    p_new.add_argument("--paths", nargs="*")
    p_new.add_argument("--repos", nargs="*")
    p_new.set_defaults(func=cmd_plan)

    p_new = psub.add_parser("issue", help="给需求记一条暴露但未必阻塞的问题")
    p_new.add_argument("plan")
    p_new.add_argument("id")
    p_new.add_argument("text")
    p_new.set_defaults(func=cmd_plan)

    p_new = psub.add_parser("dismiss", help="把提交标记为与需求无关，不再列入未归类改动")
    p_new.add_argument("plan")
    p_new.add_argument("hashes", nargs="+", help="提交 hash（可只给前 7 位）")
    p_new.set_defaults(func=cmd_plan)

    p_new = psub.add_parser("rm", help="删除一条需求")
    p_new.add_argument("plan")
    p_new.add_argument("id")
    p_new.set_defaults(func=cmd_plan)

    sp = sub.add_parser("status", help="按需求项汇总 git 证据（给 agent 读）")
    sp.add_argument("plan")
    sp.add_argument("--days", type=int, default=14, help="证据窗口天数，默认 14")
    sp.add_argument("--date", help="YYYY-MM-DD，默认今天")
    sp.add_argument("--no-worktree", action="store_true", help="不采集未提交改动")
    sp.set_defaults(func=cmd_status)

    sp = sub.add_parser("report", help="生成需求进度报告并落盘")
    sp.add_argument("plan")
    sp.add_argument("--days", type=int, default=14)
    sp.add_argument("--date", help="YYYY-MM-DD，默认今天")
    sp.add_argument("--summary", help="agent 撰写的摘要；- 表示 stdin")
    sp.add_argument("--from", dest="from_json", help="复用 status 写出的证据快照")
    sp.add_argument("--force", action="store_true", help="覆盖已存在的报告")
    sp.add_argument("--stdout", action="store_true", help="同时打印到终端")
    sp.add_argument("--no-worktree", action="store_true", help="不采集未提交改动")
    sp.set_defaults(func=cmd_report)

    sp = sub.add_parser("brief", help="生成一页式进度简报（给老板/结果读者）")
    sp.add_argument("plan")
    sp.add_argument("--from", dest="from_json", help="复用 status 写出的证据快照")
    sp.add_argument("--days", type=int, default=14)
    sp.add_argument("--date", help="YYYY-MM-DD，默认今天")
    sp.add_argument("--body", help="简报正文 markdown；- 表示 stdin")
    sp.add_argument("--force", action="store_true", help="覆盖已存在的简报")
    sp.add_argument("--stdout", action="store_true", help="同时打印到终端")
    sp.add_argument("--pdf", action="store_true", help="同时导出 PDF（用本机 Edge 无头打印）")
    sp.add_argument("--no-worktree", action="store_true", help="不采集未提交改动")
    sp.set_defaults(func=cmd_brief)

    sp = sub.add_parser("export", help="把 Markdown 导出为 HTML / PDF")
    sp.add_argument("path", help="markdown 文件路径")
    sp.add_argument("--out", help="PDF 输出路径，默认同名 .pdf")
    sp.add_argument("--html-only", action="store_true", help="只生成 HTML，不打印 PDF")
    sp.set_defaults(func=cmd_export)

    sp = sub.add_parser("install-skill", help="把 SKILL.md 安装到 agent skills 目录")
    sp.add_argument("--dir", help="skills 目录，默认 ~/.agents/skills")
    sp.set_defaults(func=cmd_install_skill)

    sp = sub.add_parser("mcp", help="运行 stdio MCP 服务器（newline-delimited JSON-RPC 2.0）")
    sp.set_defaults(func=cmd_mcp)
    return p


def _force_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    try:
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (ConfigError, KeyError, ValueError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2
    except RuntimeError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
