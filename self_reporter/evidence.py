from __future__ import annotations

from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import PurePath

from .gitcollect import Collection, Commit, DirtyFile, RepoStat, is_noise
from .plan import Item, Plan


def _match_segments(parts: list[str], pattern: list[str]) -> bool:
    if not pattern:
        return not parts
    head, rest = pattern[0], pattern[1:]
    if head == "**":
        if not rest:
            return True
        return any(_match_segments(parts[i:], rest) for i in range(len(parts) + 1))
    if not parts:
        return False
    if not fnmatchcase(parts[0], head):
        return False
    return _match_segments(parts[1:], rest)


def match_path(path: str, patterns: list[str]) -> bool:
    """路径绑定：按段匹配，`src/**` 递归、`src/*.py` 只匹配一层、`*.md` 匹配文件名。"""
    normalized = path.replace("\\", "/").strip("/")
    parts = [p for p in normalized.split("/") if p]
    for raw in patterns:
        pattern = raw.replace("\\", "/").strip().strip("/")
        if not pattern:
            continue
        pat_parts = [p for p in pattern.split("/") if p]
        if _match_segments(parts, pat_parts):
            return True
        if len(pat_parts) == 1 and parts and fnmatchcase(parts[-1], pat_parts[0]):
            return True
    return False


def repo_in_scope(repo: RepoStat, scope: list[str]) -> bool:
    if not scope:
        return True
    repo_path = repo.path.replace("\\", "/")
    for raw in scope:
        candidate = raw.replace("\\", "/").rstrip("/")
        if not candidate:
            continue
        if repo_path == candidate or repo.name == candidate:
            return True
        if repo_path.endswith("/" + candidate):
            return True
        if PurePath(repo_path).name == PurePath(candidate).name:
            return True
    return False


@dataclass
class ItemEvidence:
    item: Item
    commits: list[Commit] = field(default_factory=list)
    dirty: list[DirtyFile] = field(default_factory=list)
    last_date: str | None = None

    @property
    def files(self) -> list[str]:
        seen: dict[str, None] = {}
        for c in self.commits:
            for f in c.files:
                if is_noise(f.path):
                    continue
                if match_path(f.path, self.item.paths):
                    seen.setdefault(f.path, None)
        for f in self.dirty:
            seen.setdefault(f.path, None)
        return list(seen)

    def summary(self) -> str:
        if not self.item.bound:
            return "未绑定路径"
        parts = []
        if self.commits:
            parts.append(f"{len(self.commits)} commits")
        if self.dirty:
            parts.append(f"{len(self.dirty)} 个未提交文件")
        if not parts:
            return "无活动"
        files = self.files
        detail = ""
        if files:
            detail = f"，{files[0]}" + (f" 等 {len(files)} 个文件" if len(files) > 1 else "")
        return "，".join(parts) + detail


@dataclass
class Bundle:
    collection: Collection
    per_item: dict[str, ItemEvidence] = field(default_factory=dict)
    unclassified: list[tuple[str, Commit]] = field(default_factory=list)
    unclassified_dirty: list[tuple[str, DirtyFile]] = field(default_factory=list)
    dismissed: list[tuple[str, Commit]] = field(default_factory=list)
    classified: bool = True  # 是否至少有一个需求项配置了 paths

    def get(self, item: Item) -> ItemEvidence:
        return self.per_item[item.id]


def gather(col: Collection, plan: Plan) -> Bundle:
    bundle = Bundle(collection=col)
    matched: set[tuple[str, str]] = set()
    matched_dirty: set[tuple[str, str]] = set()
    any_bound = False

    for item in plan.items:
        scope = item.repos or plan.repos
        ev = ItemEvidence(item=item)
        if item.paths:
            any_bound = True
        for repo in col.repos:
            if not repo_in_scope(repo, scope):
                continue
            for commit in repo.commits:
                if not item.paths:
                    continue
                if any(
                    not is_noise(f.path) and match_path(f.path, item.paths) for f in commit.files
                ):
                    ev.commits.append(commit)
                    matched.add((repo.name, commit.hash))
            for dirty in repo.worktree:
                if item.paths and match_path(dirty.path, item.paths):
                    ev.dirty.append(dirty)
                    matched_dirty.add((repo.name, dirty.path))
        if ev.commits:
            ev.last_date = max(c.committed_at[:10] for c in ev.commits)
        elif ev.dirty:
            ev.last_date = col.date
        bundle.per_item[item.id] = ev

    for repo in col.repos:
        if not repo_in_scope(repo, plan.repos):
            continue
        for commit in repo.commits:
            if (repo.name, commit.hash) in matched:
                continue
            if plan.is_dismissed(commit.hash):
                bundle.dismissed.append((repo.name, commit))
                continue
            bundle.unclassified.append((repo.name, commit))
        for dirty in repo.worktree:
            if (repo.name, dirty.path) not in matched_dirty:
                bundle.unclassified_dirty.append((repo.name, dirty))

    bundle.classified = any_bound
    return bundle
