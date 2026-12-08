from __future__ import annotations

import fnmatch
import re
import subprocess
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time as dt_time, timedelta
from pathlib import Path

from .config import AuthorCfg, Config

WEEKDAY_ZH = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

# 依赖、构建产物、IDE 元数据和锁文件不进热点榜与摘要明细。
NOISE_PATTERNS = [
    re.compile(r"(^|/)node_modules(/|$)", re.I),
    re.compile(r"(^|/)\.pnpm-store(/|$)", re.I),
    re.compile(r"(^|/)\.(idea|vscode)(/|$)", re.I),
    re.compile(r"(^|/)(dist|build|out|target|coverage|__pycache__|\.venv|venv|\.next|\.nuxt)(/|$)", re.I),
    re.compile(r"(^|/)\.DS_Store$", re.I),
    re.compile(r"(^|/)Thumbs\.db$", re.I),
    re.compile(r"\.iml$", re.I),
    re.compile(
        r"(^|/)(package-lock\.json|pnpm-lock\.yaml|yarn\.lock|poetry\.lock|uv\.lock|Cargo\.lock|go\.sum)$",
        re.I,
    ),
    re.compile(r"\.(min\.js|min\.css|map)$", re.I),
    # AOCI 台账：索引与基线文件，属开发习惯产物，不计入改动统计
    re.compile(r"(^|/)\.aoci(/|$)", re.I),
    re.compile(r"(^|/)aoci(\.[\w-]+)*\.txt$", re.I),
]


def is_noise(path: str) -> bool:
    normalized = path.replace("\\", "/")
    return any(p.search(normalized) for p in NOISE_PATTERNS)


@dataclass
class FileChange:
    path: str
    insertions: int
    deletions: int
    binary: bool = False


@dataclass
class Commit:
    hash: str
    author: str
    email: str
    committed_at: str
    subject: str
    insertions: int = 0
    deletions: int = 0
    files: list[FileChange] = field(default_factory=list)

    @property
    def short(self) -> str:
        return self.hash[:7]

    @property
    def local_time(self) -> str:
        try:
            return datetime.fromisoformat(self.committed_at).strftime("%m-%d %H:%M")
        except ValueError:
            return self.committed_at


@dataclass
class DirtyFile:
    path: str
    status: str
    insertions: int = 0
    deletions: int = 0


@dataclass
class RepoStat:
    name: str
    path: str
    commits: list[Commit] = field(default_factory=list)
    worktree: list[DirtyFile] = field(default_factory=list)

    @property
    def insertions(self) -> int:
        return sum(c.insertions for c in self.commits)

    @property
    def deletions(self) -> int:
        return sum(c.deletions for c in self.commits)

    def files(self) -> dict[str, dict[str, int]]:
        """按文件聚合提交改动，已剔除依赖/构建/IDE 噪音。"""
        agg: dict[str, dict[str, int]] = {}
        for c in self.commits:
            for f in c.files:
                if is_noise(f.path):
                    continue
                slot = agg.setdefault(f.path, {"count": 0, "insertions": 0, "deletions": 0})
                slot["count"] += 1
                slot["insertions"] += f.insertions
                slot["deletions"] += f.deletions
        return agg

    def worktree_totals(self) -> tuple[int, int]:
        return (
            sum(f.insertions for f in self.worktree),
            sum(f.deletions for f in self.worktree),
        )

    def worktree_summary(self) -> str:
        """只有存在已跟踪改动时才给增删行；纯未跟踪时行数无意义。"""
        has_tracked = any("?" not in f.status for f in self.worktree)
        if not has_tracked:
            return "行数未统计"
        ins, dels = self.worktree_totals()
        return f"+{ins} / -{dels}"


@dataclass
class Collection:
    period: str
    date: str
    start: str
    end: str
    start_date: str
    repos: list[RepoStat] = field(default_factory=list)
    scanned_repos: int = 0
    errors: list[str] = field(default_factory=list)
    duration_ms: float = 0.0

    @property
    def commit_count(self) -> int:
        return sum(len(r.commits) for r in self.repos)

    @property
    def insertions(self) -> int:
        return sum(r.insertions for r in self.repos)

    @property
    def deletions(self) -> int:
        return sum(r.deletions for r in self.repos)

    @property
    def dirty_count(self) -> int:
        """工作区条目数（含被折叠的未跟踪目录），不是文件数。"""
        return sum(len(r.worktree) for r in self.repos)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["totals"] = {
            "commits": self.commit_count,
            "insertions": self.insertions,
            "deletions": self.deletions,
            "dirty_files": self.dirty_count,
        }
        return data


def period_window(day: date, period: str) -> tuple[datetime, datetime, date]:
    """返回半开窗口 [start, end)（本地时间，end 为开区间上界）以及窗口首日。"""
    if period == "day":
        start_date = day
    elif period == "week":
        start_date = day - timedelta(days=day.weekday())
    else:
        raise ValueError(f"未知 period: {period}（只支持 day / week）")

    start = datetime.combine(start_date, dt_time.min)
    end_exclusive = datetime.combine(day + timedelta(days=1), dt_time.min)
    now = datetime.now().replace(microsecond=0) + timedelta(seconds=1)
    if end_exclusive > now:
        end_exclusive = now
    if end_exclusive <= start:
        end_exclusive = start + timedelta(seconds=1)
    return start, end_exclusive, start_date


def days_window(day: date, days: int) -> tuple[datetime, datetime, date]:
    """最近 N 天（含 day 当天）的半开窗口。"""
    if days < 1:
        raise ValueError("days 必须 >= 1")
    start_date = day - timedelta(days=days - 1)
    start = datetime.combine(start_date, dt_time.min)
    end_exclusive = datetime.combine(day + timedelta(days=1), dt_time.min)
    now = datetime.now().replace(microsecond=0) + timedelta(seconds=1)
    if end_exclusive > now:
        end_exclusive = now
    if end_exclusive <= start:
        end_exclusive = start + timedelta(seconds=1)
    return start, end_exclusive, start_date


def _local_naive(iso: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), "-c", "core.quotepath=false", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout).strip()[:500] or "git 调用失败")
    return proc.stdout


def _git_try(repo: Path, *args: str) -> str | None:
    proc = subprocess.run(
        ["git", "-C", str(repo), "-c", "core.quotepath=false", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.stdout.rstrip("\r\n") if proc.returncode == 0 else None


def _unquote(path: str) -> str:
    if len(path) > 1 and path.startswith('"') and path.endswith('"'):
        try:
            return path[1:-1].encode("latin-1", "backslashreplace").decode("unicode_escape")
        except Exception:
            return path.strip('"')
    return path


def repo_identity(repo: Path) -> str | None:
    """仓库级 git 身份，用于没有显式作者配置时排除他人提交。"""
    for key in ("user.email", "user.name"):
        value = _git_try(repo, "config", "--get", key)
        if value and value.strip():
            return value.strip()
    return None


def discover_repos(cfg: Config) -> tuple[list[Path], list[str]]:
    found: dict[Path, None] = {}
    errors: list[str] = []

    def is_repo(p: Path) -> bool:
        return (p / ".git").exists()

    for repo in cfg.scan.repos:
        if is_repo(repo):
            found[repo.resolve()] = None
        else:
            errors.append(f"不是 git 仓库，已跳过: {repo}")

    skip_dirs = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".next"}

    def walk(root: Path, depth: int) -> None:
        if depth > cfg.scan.max_depth:
            return
        try:
            children = sorted(p for p in root.iterdir() if p.is_dir() and not p.is_symlink())
        except OSError:
            return
        if is_repo(root):
            found[root.resolve()] = None
            return  # 嵌套仓库不重复计入
        for child in children:
            if child.name in skip_dirs:
                continue
            walk(child, depth + 1)

    for root in cfg.scan.roots:
        if not root.is_dir():
            errors.append(f"扫描根目录不存在: {root}")
            continue
        walk(root, 0)

    return list(found), errors


def _repo_label(repo: Path, cfg: Config) -> str:
    for root in cfg.scan.roots:
        try:
            rel = repo.relative_to(root)
        except ValueError:
            continue
        return str(rel) if str(rel) != "." else repo.name
    return repo.name


def _ignorable(commit: Commit, ignore_subjects: list[re.Pattern[str]]) -> bool:
    """台账类提交（如 AOCI）或只动了噪音文件的提交，扫描时直接忽略。"""
    if any(p.search(commit.subject) for p in ignore_subjects):
        return True
    return bool(commit.files) and all(is_noise(f.path) for f in commit.files)


def _match_author(author: str, email: str, allow: AuthorCfg) -> bool:
    if allow.all_authors or not allow.names:
        return True
    who = {author.lower(), email.lower()}
    for pattern in allow.names:
        p = pattern.lower()
        if any(ch in p for ch in "*?["):
            if any(fnmatch.fnmatchcase(w, p) for w in who):
                return True
        elif p in who:
            return True
    return False


def collect_repo(
    repo: Path,
    start: datetime,
    end_exclusive: datetime,
    allow: AuthorCfg,
    ignore_subjects: list[re.Pattern[str]] | None = None,
) -> list[Commit]:
    if _git_try(repo, "rev-parse", "--verify", "HEAD") is None:
        return []
    fmt = "%x01%H%x02%an%x02%ae%x02%aI%x02%s"
    out = _git(
        repo,
        "log",
        "--no-merges",
        f"--since={start:%Y-%m-%d %H:%M:%S}",
        f"--until={end_exclusive:%Y-%m-%d %H:%M:%S}",
        "--date=iso-strict",
        "--numstat",
        f"--pretty=format:{fmt}",
    )
    commits: list[Commit] = []
    for chunk in out.split("\x01")[1:]:
        header, _, body = chunk.partition("\n")
        parts = header.split("\x02")
        if len(parts) < 5:
            continue
        h, author, email, when, subject = parts[:5]
        stamp = _local_naive(when)
        if stamp is not None and not (start <= stamp < end_exclusive):
            continue
        if not _match_author(author, email, allow):
            continue
        commit = Commit(hash=h, author=author, email=email, committed_at=when, subject=subject)
        for line in body.splitlines():
            if not line.strip():
                continue
            bits = line.split("\t")
            if len(bits) < 3:
                continue
            add_s, del_s, path = bits[0], bits[1], _unquote("\t".join(bits[2:]))
            binary = add_s == "-" and del_s == "-"
            ins = 0 if binary else int(add_s)
            dels = 0 if binary else int(del_s)
            commit.files.append(FileChange(path=path, insertions=ins, deletions=dels, binary=binary))
            commit.insertions += ins
            commit.deletions += dels
        commits.append(commit)
    if ignore_subjects:
        commits = [c for c in commits if not _ignorable(c, ignore_subjects)]
    commits.sort(key=lambda c: c.committed_at)
    return commits


def _numstat(repo: Path, *args: str) -> dict[str, tuple[int, int]]:
    out = _git_try(repo, *args)
    result: dict[str, tuple[int, int]] = {}
    if not out:
        return result
    for line in out.splitlines():
        bits = line.split("\t")
        if len(bits) < 3:
            continue
        add_s, del_s, path = bits[0], bits[1], _unquote("\t".join(bits[2:]))
        ins = 0 if add_s == "-" else int(add_s)
        dels = 0 if del_s == "-" else int(del_s)
        prev = result.get(path, (0, 0))
        result[path] = (prev[0] + ins, prev[1] + dels)
    return result


def collect_worktree(repo: Path) -> list[DirtyFile]:
    """未提交改动（含未跟踪文件），只读，不修改仓库。"""
    # -z 避免引号转义破坏中文/空格路径；normal 模式把整目录折叠成一行，避免上万条噪声
    out = _git_try(repo, "status", "--porcelain", "-z", "--untracked-files=normal")
    if not out:
        return []
    counts = _numstat(repo, "diff", "--numstat")
    for path, (ins, dels) in _numstat(repo, "diff", "--cached", "--numstat").items():
        prev = counts.get(path, (0, 0))
        counts[path] = (prev[0] + ins, prev[1] + dels)

    files: list[DirtyFile] = []
    fields = out.split("\0")
    index = 0
    while index < len(fields):
        entry = fields[index]
        index += 1
        if len(entry) < 4:
            continue
        xy = entry[:2]
        code = xy.strip() or "??"
        path = entry[3:]
        if "R" in xy or "C" in xy:
            index += 1  # 重命名/复制：跳过被替换的原路径
        if is_noise(path):
            continue
        ins, dels = counts.get(path, (0, 0))
        files.append(DirtyFile(path=path, status=code, insertions=ins, deletions=dels))
    files.sort(key=lambda f: (-(f.insertions + f.deletions), f.path))
    return files


def collect(cfg: Config, day: date, period: str, include_worktree: bool = True) -> Collection:
    start, end_exclusive, start_date = period_window(day, period)
    return collect_window(cfg, start, end_exclusive, day, period, start_date, include_worktree)


def collect_window(
    cfg: Config,
    start: datetime,
    end_exclusive: datetime,
    day: date,
    period: str,
    start_date: date,
    include_worktree: bool = True,
) -> Collection:
    started = time.monotonic()
    ignore_subjects = [re.compile(p, re.IGNORECASE) for p in cfg.filters.ignore_commits if p.strip()]
    repos, errors = discover_repos(cfg)
    result = Collection(
        period=period,
        date=day.isoformat(),
        start=start.isoformat(timespec="seconds"),
        end=(end_exclusive - timedelta(seconds=1)).isoformat(timespec="seconds"),
        start_date=start_date.isoformat(),
        scanned_repos=len(repos),
        errors=list(errors),
    )
    # 未提交改动的状态只代表"现在"，历史日期不展示。
    want_worktree = include_worktree and day == date.today()
    for repo in repos:
        allow = cfg.author
        if not allow.all_authors and not allow.names:
            identity = repo_identity(repo)
            if identity:
                allow = AuthorCfg(names=[identity])
            else:
                errors.append(f"{repo.name}: 未找到 git 身份，按全部作者采集")
        try:
            commits = collect_repo(repo, start, end_exclusive, allow, ignore_subjects)
        except RuntimeError as exc:
            result.errors.append(f"{repo.name}: {exc}")
            continue
        worktree = collect_worktree(repo) if want_worktree else []
        if commits or worktree:
            result.repos.append(
                RepoStat(
                    name=_repo_label(repo, cfg),
                    path=str(repo),
                    commits=commits,
                    worktree=worktree,
                )
            )
    result.repos.sort(key=lambda r: (-len(r.commits), -len(r.worktree), r.name))
    result.duration_ms = round((time.monotonic() - started) * 1000, 1)
    return result


def collection_from_dict(data: dict) -> Collection:
    col = Collection(
        period=data["period"],
        date=data["date"],
        start=data["start"],
        end=data["end"],
        start_date=data.get("start_date", data["date"]),
        scanned_repos=int(data.get("scanned_repos", 0)),
        errors=[str(e) for e in data.get("errors", [])],
        duration_ms=float(data.get("duration_ms", 0.0)),
    )
    for r in data.get("repos", []):
        repo = RepoStat(name=r["name"], path=r.get("path", ""))
        for c in r.get("commits", []):
            commit = Commit(
                hash=c["hash"],
                author=c.get("author", ""),
                email=c.get("email", ""),
                committed_at=c.get("committed_at", ""),
                subject=c.get("subject", ""),
                insertions=int(c.get("insertions", 0)),
                deletions=int(c.get("deletions", 0)),
                files=[
                    FileChange(
                        path=f["path"],
                        insertions=int(f.get("insertions", 0)),
                        deletions=int(f.get("deletions", 0)),
                        binary=bool(f.get("binary", False)),
                    )
                    for f in c.get("files", [])
                ],
            )
            repo.commits.append(commit)
        repo.worktree = [
            DirtyFile(
                path=f["path"],
                status=f.get("status", "??"),
                insertions=int(f.get("insertions", 0)),
                deletions=int(f.get("deletions", 0)),
            )
            for f in r.get("worktree", [])
        ]
        col.repos.append(repo)
    return col


def digest_markdown(col: Collection, max_commits: int = 30) -> str:
    day = date.fromisoformat(col.date)
    label = f"{col.date} {WEEKDAY_ZH[day.weekday()]}"
    span = col.date if col.period == "day" else f"{col.start_date} ~ {col.date}"
    lines = [
        f"# 采集摘要 · {label}（{col.period}）",
        "",
        f"- 窗口：{col.start} → {col.end}",
        f"- 范围：{span}",
        f"- 仓库：{len(col.repos)} 个有活动 / 扫描 {col.scanned_repos} 个，耗时 {col.duration_ms / 1000:.1f}s",
        f"- 合计：{col.commit_count} commits，+{col.insertions} / -{col.deletions}；"
        f"未提交改动 {col.dirty_count} 个条目（含目录）",
    ]
    if col.errors:
        lines.append(f"- 警告：{len(col.errors)} 条（`self-reporter collect` 可看详情）")

    for repo in col.repos:
        lines.extend(["", f"## {repo.name}", ""])
        if not repo.commits:
            lines.append("（窗口内无提交）")
        if repo.commits:
            lines.append(f"{len(repo.commits)} commits，+{repo.insertions} / -{repo.deletions}")
            shown = repo.commits[-max_commits:] if len(repo.commits) > max_commits else repo.commits
            if len(repo.commits) > max_commits:
                omitted = len(repo.commits) - max_commits
                lines.append(
                    f"（共 {len(repo.commits)} 条，此处只列最近 {max_commits} 条，已省略较早的 {omitted} 条；"
                    "完整数据用 `self-reporter collect` 或本次摘要提到的 JSON 快照查看）"
                )
            lines.append("")
            for c in shown:
                lines.append(
                    f"- `{c.local_time}` `{c.short}` {c.subject}（+{c.insertions}/-{c.deletions}，{len(c.files)} files）"
                )
            agg = repo.files()
            top = sorted(agg.items(), key=lambda kv: (-(kv[1]["count"]), -(kv[1]["insertions"] + kv[1]["deletions"])))[:5]
            if top:
                lines.extend(["", "热点文件："])
                for path, s in top:
                    lines.append(f"- `{path}`（{s['count']} 次，+{s['insertions']}/-{s['deletions']}）")
        if repo.worktree:
            lines.extend(
                ["", f"未提交改动：{len(repo.worktree)} 个条目（含目录），{repo.worktree_summary()}"]
            )
            for f in repo.worktree[:10]:
                untracked = "?" in f.status
                detail = "行数未统计" if untracked else f"+{f.insertions}/-{f.deletions}"
                lines.append(f"- `{f.path}`（{f.status}，{detail}）")
            if len(repo.worktree) > 10:
                lines.append(f"- 另有 {len(repo.worktree) - 10} 个条目未列出")

    if not col.repos:
        lines.extend(["", "该窗口内匹配作者没有提交记录，工作区也没有未提交改动。"])
    return "\n".join(lines).rstrip() + "\n"
