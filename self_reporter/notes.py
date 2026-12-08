from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path

NOTE_TYPES = ("note", "todo")


@dataclass
class Note:
    id: int
    date: str
    type: str
    text: str
    tags: list[str] = field(default_factory=list)
    done: bool = False
    created: str = ""


class NoteStore:
    def __init__(self, path: Path):
        self.path = path

    def load(self) -> list[Note]:
        if not self.path.is_file():
            return []
        notes: list[Note] = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError:
                continue
            notes.append(
                Note(
                    id=int(raw["id"]),
                    date=str(raw["date"]),
                    type=str(raw.get("type", "note")),
                    text=str(raw["text"]),
                    tags=[str(t) for t in raw.get("tags", [])],
                    done=bool(raw.get("done", False)),
                    created=str(raw.get("created", "")),
                )
            )
        return notes

    def _write(self, notes: list[Note]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".jsonl.tmp")
        tmp.write_text(
            "\n".join(json.dumps(asdict(n), ensure_ascii=False) for n in notes) + ("\n" if notes else ""),
            encoding="utf-8",
        )
        tmp.replace(self.path)

    def add(self, text: str, day: date, type_: str = "note", tags: list[str] | None = None) -> Note:
        if type_ not in NOTE_TYPES:
            raise ValueError(f"type 只能是 {'/'.join(NOTE_TYPES)}")
        if not text.strip():
            raise ValueError("笔记内容不能为空")
        notes = self.load()
        nxt = max((n.id for n in notes), default=0) + 1
        note = Note(
            id=nxt,
            date=day.isoformat(),
            type=type_,
            text=text.strip(),
            tags=tags or [],
            done=False,
            created=datetime.now().isoformat(timespec="seconds"),
        )
        notes.append(note)
        self._write(notes)
        return note

    def set_done(self, note_id: int, done: bool = True) -> Note:
        notes = self.load()
        for n in notes:
            if n.id == note_id:
                n.done = done
                self._write(notes)
                return n
        raise KeyError(f"没有 id={note_id} 的笔记")

    def between(self, start: str, end: str, include_open_todos: bool = True) -> list[Note]:
        """窗口内的笔记；include_open_todos 时也带出窗口之前未完成的待办。"""
        notes = self.load()
        picked = [n for n in notes if start <= n.date <= end]
        if include_open_todos:
            seen = {n.id for n in picked}
            picked.extend(
                n for n in notes if n.type == "todo" and not n.done and n.date < start and n.id not in seen
            )
        picked.sort(key=lambda n: (n.date, n.id))
        return picked
