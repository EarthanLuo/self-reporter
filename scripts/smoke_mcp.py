"""Smoke-test a built self-reporter executable over stdio MCP.

Usage:
    uv run python scripts/smoke_mcp.py [path/to/self-reporter]

Defaults to dist/self-reporter.exe on Windows, dist/self-reporter otherwise.
Uses the standard library only.
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def default_binary() -> Path:
    name = "self-reporter.exe" if platform.system() == "Windows" else "self-reporter"
    return REPO / "dist" / name


def _force_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdio()
    args = list(sys.argv[1:] if argv is None else argv)
    binary = Path(args[0]) if args else default_binary()
    if not binary.is_file():
        print(f"找不到可执行文件: {binary}", file=sys.stderr)
        return 1

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        config = root / "config.toml"
        config.write_text(
            "[author]\nnames = []\n\n[scan]\nroots = []\nrepos = []\nmax_depth = 1\n\n"
            f'[report]\ndata_dir = "{root.as_posix()}/data"\nmax_commits_per_repo = 30\n',
            encoding="utf-8",
        )
        messages = [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "smoke_mcp", "version": "1"},
                },
            },
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "config", "arguments": {}},
            },
        ]
        payload = "\n".join(json.dumps(m, ensure_ascii=False) for m in messages) + "\n"
        env = dict(os.environ, SELF_REPORTER_CONFIG=str(config))
        try:
            proc = subprocess.run(
                [str(binary), "mcp"],
                input=payload,
                text=True,
                encoding="utf-8",
                capture_output=True,
                env=env,
                timeout=120,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f"启动失败: {exc}", file=sys.stderr)
            return 1

        if proc.returncode != 0:
            print(f"进程退出码 {proc.returncode}", file=sys.stderr)
            if proc.stderr:
                print(proc.stderr, file=sys.stderr)
            return 1

        responses: dict[int, dict] = {}
        try:
            lines = [line for line in proc.stdout.splitlines() if line.strip()]
            for line in lines:
                message = json.loads(line)
                if message.get("jsonrpc") != "2.0":
                    raise ValueError(f"缺少 jsonrpc 2.0: {line}")
                if "error" in message:
                    raise ValueError(f"返回错误: {message['error']}")
                if "id" in message:
                    responses[message["id"]] = message
        except (json.JSONDecodeError, ValueError) as exc:
            print(f"响应解析失败: {exc}", file=sys.stderr)
            if proc.stdout:
                print("stdout:", proc.stdout, file=sys.stderr)
            if proc.stderr:
                print("stderr:", proc.stderr, file=sys.stderr)
            return 1

        expected_ids = [1, 2, 3]
        missing = [i for i in expected_ids if i not in responses]
        if missing:
            print(f"缺少响应 id: {missing}", file=sys.stderr)
            if proc.stdout:
                print("stdout:", proc.stdout, file=sys.stderr)
            if proc.stderr:
                print("stderr:", proc.stderr, file=sys.stderr)
            return 1

        init = responses[1].get("result", {})
        server_name = init.get("serverInfo", {}).get("name")
        if server_name != "self-reporter":
            print(f"serverInfo.name 异常: {server_name!r}", file=sys.stderr)
            return 1

        tools = responses[2].get("result", {}).get("tools", [])
        if not tools:
            print("tools/list 返回空工具列表", file=sys.stderr)
            return 1

        call_result = responses[3].get("result", {})
        if call_result.get("isError"):
            print(f"tools/call config 失败: {call_result}", file=sys.stderr)
            return 1

        print(
            f"OK: {binary.name} serverInfo={server_name} "
            f"tools={len(tools)} config_call=ok"
        )
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
