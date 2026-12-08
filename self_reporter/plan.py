from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import yaml

STATUSES = ("todo", "doing", "done", "blocked", "deferred")
STATUS_ZH = {
    "todo": "未开始",
    "doing": "进行中",
    "done": "已完成",
    "blocked": "受阻",
    "deferred": "暂不排期",
}
STATUS_ORDER = ("done", "doing", "blocked", "todo")

HEADER = (
    "# self-reporter 需求清单（一份清单 = 一个项目/一件事）。\n"
    "# 改状态建议用 CLI：self-reporter plan set <plan> <id> --status doing --note \"...\"\n"
)

CHECKBOX = re.compile(r"^\s*[-*+]\s+\[([ xX])\]\s+(.+?)\s*$")
BULLET = re.compile(r"^\s*[-*+]\s+(.+?)\s*$")
NUMBERED = re.compile(r"^\s*\d+[.)、]\s*(.+?)\s*$")
HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*$")
BRACKET_ID = re.compile(r"^\[([A-Za-z0-9_-]{1,10})\]\s*(.+)$")
PREFIX_ID = re.compile(r"^(R\d{1,3})[:：.\s]\s*(.+)$")
ACCEPTANCE = re.compile(r"[（(]验收[:：]\s*(.+?)[)）]\s*$")


def _id_number(item_id: str) -> tuple[int, str]:
    match = re.match(r"^[A-Za-z]*?(\d+)$", item_id)
    return (int(match.group(1)), item_id) if match else (10**6, item_id)


@dataclass
class Item:
    id: str
    title: str
    status: str = "todo"
    acceptance: str = ""
    paths: list[str] = field(default_factory=list)
    repos: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)   # 完成过程中暴露、但不一定阻塞的问题
    done_at: str | None = None

    @property
    def status_zh(self) -> str:
        return STATUS_ZH.get(self.status, self.status)

    @property
    def bound(self) -> bool:
        return bool(self.paths)


@dataclass
class Plan:
    name: str
    title: str = ""
    updated: str = ""
    repos: list[str] = field(default_factory=list)
    items: list[Item] = field(default_factory=list)
    dismissed: list[str] = field(default_factory=list)  # 已人工确认与需求无关的提交

    def is_dismissed(self, commit_hash: str) -> bool:
        return any(commit_hash.startswith(d) for d in self.dismissed)

    @property
    def display_title(self) -> str:
        return self.title or self.name

    def find(self, item_id: str) -> Item:
        for item in self.items:
            if item.id == item_id:
                return item
        raise KeyError(f"{self.name} 没有需求 {item_id}")

    def next_id(self) -> str:
        used = {i.id for i in self.items}
        n = 1
        while f"R{n}" in used:
            n += 1
        return f"R{n}"

    def renumber(self) -> None:
        """ID 即顺位：插入/删除后统一重编号，保证 R1..Rn 连续。"""
        for index, item in enumerate(self.items, start=1):
            item.id = f"R{index}"

    def _active_end(self) -> int:
        end = 0
        for index, item in enumerate(self.items):
            if item.status != "deferred":
                end = index + 1
        return end

    def insert(self, item: Item, after: str | None = None) -> Item:
        """在指定条目之后插入并重编号；默认插到在排期块的末尾。"""
        position = self._active_end()
        if after:
            position = next(i for i, it in enumerate(self.items) if it.id == after) + 1
            if item.status != "deferred":
                position = min(position, self._active_end())
        self.items.insert(position, item)
        self.renumber()
        return item

    def display_items(self) -> list[Item]:
        """按编号自然排序（R2 在 R10 前），暂不排期的排到末位。"""
        return sorted(self.items, key=lambda i: (i.status == "deferred", _id_number(i.id)))

    def active_items(self) -> list[Item]:
        """参与汇报与完成率统计的条目：暂不排期默认忽略。"""
        return [i for i in self.display_items() if i.status != "deferred"]

    def counts(self) -> dict[str, int]:
        result = {s: 0 for s in STATUSES}
        for item in self.items:
            result[item.status] = result.get(item.status, 0) + 1
        return result


def _item_from_dict(raw: dict) -> Item:
    status = str(raw.get("status", "todo"))
    if status not in STATUSES:
        status = "todo"
    return Item(
        id=str(raw["id"]),
        title=str(raw.get("title", "")).strip(),
        status=status,
        acceptance=str(raw.get("acceptance", "") or ""),
        paths=[str(p) for p in raw.get("paths", []) or []],
        repos=[str(r) for r in raw.get("repos", []) or []],
        notes=[str(n) for n in raw.get("notes", []) or []],
        blockers=[str(b) for b in raw.get("blockers", []) or []],
        issues=[str(i) for i in raw.get("issues", []) or []],
        done_at=str(raw["done_at"]) if raw.get("done_at") else None,
    )


def plan_from_dict(data: dict, name: str) -> Plan:
    if not isinstance(data, dict):
        raise ValueError("清单格式不对：顶层必须是映射")
    raw_items = data.get("items") or []
    if not isinstance(raw_items, list):
        raise ValueError("清单格式不对：items 必须是列表")
    plan = Plan(
        name=str(data.get("name") or name),
        title=str(data.get("title", "") or ""),
        updated=str(data.get("updated", "") or ""),
        repos=[str(r) for r in data.get("repos", []) or []],
        items=[_item_from_dict(i) for i in raw_items],
        dismissed=[str(d) for d in data.get("dismissed", []) or []],
    )
    seen: set[str] = set()
    for item in plan.items:
        if item.id in seen:
            raise ValueError(f"需求 id 重复: {item.id}")
        seen.add(item.id)
    return plan


def plan_to_dict(plan: Plan) -> dict:
    return {
        "name": plan.name,
        "title": plan.title,
        "updated": plan.updated,
        "repos": list(plan.repos),
        "dismissed": list(plan.dismissed),
        "items": [
            {
                "id": i.id,
                "title": i.title,
                "status": i.status,
                "acceptance": i.acceptance,
                "paths": list(i.paths),
                "repos": list(i.repos),
                "notes": list(i.notes),
                "blockers": list(i.blockers),
                "issues": list(i.issues),
                "done_at": i.done_at,
            }
            for i in plan.items
        ],
    }


class PlanStore:
    def __init__(self, root: Path):
        self.root = root

    def path(self, name: str) -> Path:
        clean = name.strip()
        if not clean or any(ch in clean for ch in '\\/:*?"<>|') or clean.startswith("."):
            raise ValueError(f"清单名不合法: {name!r}（不能含路径分隔符或特殊字符）")
        return self.root / f"{clean}.yaml"

    def exists(self, name: str) -> bool:
        return self.path(name).is_file()

    def names(self) -> list[str]:
        if not self.root.is_dir():
            return []
        return sorted(p.stem for p in self.root.glob("*.yaml"))

    def create(self, name: str, title: str = "", repos: list[str] | None = None) -> Plan:
        path = self.path(name)
        if path.exists():
            raise ValueError(f"清单已存在: {path}")
        plan = Plan(name=name, title=title, repos=list(repos or []), updated=_now())
        self.save(plan)
        return plan

    def load(self, name: str) -> Plan:
        path = self.path(name)
        if not path.is_file():
            raise FileNotFoundError(f"清单不存在: {path}（先用 `self-reporter plan new {name}` 创建）")
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return plan_from_dict(data, name)

    def save(self, plan: Plan) -> Path:
        # 落盘顺序与展示顺序一致：在排期的按编号靠前，暂不排期的排到末位。
        plan.items = plan.display_items()
        plan.updated = _now()
        path = self.path(plan.name)
        path.parent.mkdir(parents=True, exist_ok=True)
        body = yaml.safe_dump(
            plan_to_dict(plan), allow_unicode=True, sort_keys=False, default_flow_style=False
        )
        path.write_text(HEADER + body, encoding="utf-8")
        return path


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def import_markdown(name: str, text: str, plan: Plan | None = None) -> tuple[Plan, list[Item]]:
    """把需求文档里的列表项抽成需求条目；fenced code 会跳过。"""
    plan = plan or Plan(name=name)
    added: list[Item] = []
    in_fence = False
    seen = {i.title.strip().lower() for i in plan.items}

    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence or not line.strip():
            continue
        if plan.title == "" and not plan.items:
            heading = HEADING.match(line)
            if heading:
                plan.title = heading.group(1).strip()
                continue
        if HEADING.match(line):
            continue

        status = "todo"
        box = CHECKBOX.match(line)
        if box:
            status = "done" if box.group(1).lower() == "x" else "todo"
            body = box.group(2)
        else:
            match = BULLET.match(line) or NUMBERED.match(line)
            if not match:
                continue
            body = match.group(1)

        title = body.strip()
        acceptance = ""
        acc = ACCEPTANCE.search(title)
        if acc:
            acceptance = acc.group(1).strip()
            title = ACCEPTANCE.sub("", title).strip()

        explicit_id = None
        bracket = BRACKET_ID.match(title)
        prefix = PREFIX_ID.match(title)
        if bracket:
            explicit_id = bracket.group(1)
            title = bracket.group(2).strip()
        elif prefix:
            explicit_id = prefix.group(1)
            title = prefix.group(2).strip()
        if not title or title.lower() in seen:
            continue
        seen.add(title.lower())

        used = {i.id for i in plan.items} | {i.id for i in added}
        item_id = explicit_id if explicit_id and explicit_id not in used else None
        if item_id is None:
            n = 1
            while f"R{n}" in used:
                n += 1
            item_id = f"R{n}"
        added.append(Item(id=item_id, title=title, status=status, acceptance=acceptance))

    plan.items.extend(added)
    return plan, added
