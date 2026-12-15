"""Build a standalone self-reporter executable with PyInstaller.

Usage:
    uv run --with pyinstaller python scripts/build_binary.py

PyInstaller is installed ephemerally by `uv run --with pyinstaller`; it is not
a project dependency. Output lands at dist/self-reporter.exe on Windows or
dist/self-reporter on other platforms.
"""

from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path


def _force_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def main() -> int:
    _force_utf8_stdio()
    if importlib.util.find_spec("PyInstaller") is None:
        print(
            "PyInstaller 未安装。请运行：uv run --with pyinstaller python scripts/build_binary.py",
            file=sys.stderr,
        )
        return 1

    repo = Path(__file__).resolve().parent.parent
    dist_dir = repo / "dist"
    build_dir = repo / "build" / "pyinstaller"
    if build_dir.exists():
        shutil.rmtree(build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)

    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onefile",
        "--name",
        "self-reporter",
        "--paths",
        str(repo),
        "--collect-data",
        "self_reporter",
        "--collect-submodules",
        "self_reporter",
        "--add-data",
        f"{repo / 'SKILL.md'}{os.pathsep}self_reporter",
        "--add-data",
        f"{repo / 'config.toml'}{os.pathsep}self_reporter",
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(build_dir),
        "--specpath",
        str(build_dir),
        str(repo / "scripts" / "entrypoint.py"),
    ]
    print("运行:", " ".join(command))
    completed = subprocess.run(command, cwd=repo)
    if completed.returncode != 0:
        return completed.returncode

    name = "self-reporter.exe" if platform.system() == "Windows" else "self-reporter"
    output = dist_dir / name
    if not output.is_file():
        print(f"构建完成但未找到产物: {output}", file=sys.stderr)
        return 1
    print(f"产物: {output.as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
