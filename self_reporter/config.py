from __future__ import annotations

import os
import re
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_NAME = "config.toml"

# 个人开发习惯产生的台账类提交，默认不计入扫描（可按需在配置里覆盖）
DEFAULT_IGNORE_COMMITS = [r"^AOCI\b"]


class ConfigError(RuntimeError):
    pass


@dataclass
class AuthorCfg:
    names: list[str] = field(default_factory=list)
    all_authors: bool = False


@dataclass
class ScanCfg:
    roots: list[Path] = field(default_factory=list)
    repos: list[Path] = field(default_factory=list)
    max_depth: int = 2


@dataclass
class ReportCfg:
    data_dir: Path = field(default_factory=lambda: Path.home() / ".self-reporter")
    reports_dir: Path | None = None
    max_commits_per_repo: int = 30


@dataclass
class FiltersCfg:
    ignore_commits: list[str] = field(default_factory=lambda: list(DEFAULT_IGNORE_COMMITS))


@dataclass
class Config:
    source: Path | None
    author: AuthorCfg
    scan: ScanCfg
    report: ReportCfg
    filters: FiltersCfg = field(default_factory=FiltersCfg)

    @property
    def notes_file(self) -> Path:
        return self.report.data_dir / "notes.jsonl"

    @property
    def reports_dir(self) -> Path:
        return self.report.reports_dir or (Path.home() / "self-reporter" / "reports")

    @property
    def work_dir(self) -> Path:
        return self.report.data_dir / "work"

    @property
    def plans_dir(self) -> Path:
        return self.report.data_dir / "plans"

    def ensure_dirs(self) -> None:
        for d in (self.report.data_dir, self.reports_dir, self.work_dir, self.plans_dir):
            d.mkdir(parents=True, exist_ok=True)


def _expand(p: str | Path) -> Path:
    return Path(os.path.expandvars(str(p))).expanduser()


def config_candidates() -> list[Path]:
    """全局唯一配置：环境变量优先，否则 ~/.self-reporter/config.toml。

    刻意不读当前目录的 config.toml —— 否则任意项目根目录的同名文件会被误当作本工具配置，
    导致作者与扫描根悄悄变空、报告输出到别处。
    """
    out: list[Path] = []
    env = os.environ.get("SELF_REPORTER_CONFIG")
    if env:
        out.append(_expand(env))
    out.append(Path.home() / ".self-reporter" / CONFIG_NAME)
    return out


def load_config(required: bool = False) -> Config:
    path = next((p for p in config_candidates() if p.is_file()), None)
    if path is None:
        if required:
            raise ConfigError(
                "未找到配置。运行 `self-reporter init` 生成 ~/.self-reporter/config.toml，"
                "或用 SELF_REPORTER_CONFIG 指定另一份配置。"
            )
        return Config(source=None, author=AuthorCfg(), scan=ScanCfg(), report=ReportCfg())

    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"配置读取失败 {path}: {exc}") from exc

    author_raw = raw.get("author", {})
    scan_raw = raw.get("scan", {})
    report_raw = raw.get("report", {})
    filters_raw = raw.get("filters", {})

    cfg = Config(
        source=path,
        author=AuthorCfg(
            names=[str(n) for n in author_raw.get("names", [])],
            all_authors=bool(author_raw.get("all_authors", False)),
        ),
        scan=ScanCfg(
            roots=[_expand(r) for r in scan_raw.get("roots", [])],
            repos=[_expand(r) for r in scan_raw.get("repos", [])],
            max_depth=int(scan_raw.get("max_depth", 2)),
        ),
        report=ReportCfg(
            data_dir=_expand(report_raw.get("data_dir", "~/.self-reporter")),
            reports_dir=(
                _expand(report_raw["reports_dir"])
                if str(report_raw.get("reports_dir", "")).strip()
                else None
            ),
            max_commits_per_repo=int(report_raw.get("max_commits_per_repo", 30)),
        ),
        filters=FiltersCfg(
            ignore_commits=[str(p) for p in filters_raw.get("ignore_commits", DEFAULT_IGNORE_COMMITS)],
        ),
    )
    cfg.ensure_dirs()
    return cfg


def resource_path(name: str) -> Path | None:
    """Locate a bundled file: frozen exe, wheel install (package dir) or source checkout (repo root)."""
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
        for candidate in (base / "self_reporter" / name, base / name):
            if candidate.is_file():
                return candidate
        return None
    pkg = Path(__file__).resolve().parent / name
    if pkg.is_file():
        return pkg
    repo = Path(__file__).resolve().parent.parent / name
    if repo.is_file():
        return repo
    return None


def write_default_config(path: Path | None = None) -> Path:
    target = path or (Path.home() / ".self-reporter" / CONFIG_NAME)
    target.parent.mkdir(parents=True, exist_ok=True)
    template = resource_path(CONFIG_NAME)
    if target.exists():
        return target
    if template is not None:
        target.write_text(template.read_text(encoding="utf-8"), encoding="utf-8")
    else:
        target.write_text(
            '[author]\nnames = []\n\n[scan]\nroots = []\nrepos = []\nmax_depth = 2\n\n'
            '[report]\ndata_dir = "~/.self-reporter"\nmax_commits_per_repo = 30\n',
            encoding="utf-8",
        )
    return target


def set_reports_dir(value: str, path: Path | None = None) -> Path:
    """Write [report].reports_dir into config, preserving existing comments/settings."""
    target = write_default_config(path)
    text = target.read_text(encoding="utf-8")
    line = f"reports_dir = {_toml_string(value)}"
    body_m = re.search(r"(?ms)^\[report\][^\S\n]*\n(.*?)(?=^\[|\Z)", text)
    if not body_m:
        text = text.rstrip("\n") + f"\n\n[report]\n{line}\n"
    else:
        body = body_m.group(1)
        if re.search(r"(?m)^reports_dir[^\S\n]*=.*$", body):
            body = re.sub(r"(?m)^reports_dir[^\S\n]*=.*$", line, body, count=1)
        else:
            body = body.rstrip("\n") + f"\n{line}\n"
        text = text[: body_m.start(1)] + body + text[body_m.end(1) :]
    target.write_text(text, encoding="utf-8")
    return target


def _toml_string(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
