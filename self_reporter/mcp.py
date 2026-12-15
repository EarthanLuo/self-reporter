from __future__ import annotations

import io
import json
import os
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, TextIO

from . import __version__, cli
from .notes import NOTE_TYPES
from .plan import STATUSES

DEFAULT_PROTOCOL_VERSION = "2025-03-26"
SUPPORTED_PROTOCOL_VERSIONS = ("2024-11-05", "2025-03-26")
SERVER_NAME = "self-reporter"


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    build_argv: Callable[[dict[str, Any]], list[str]]
    inline_text: tuple[str, ...] = ()

    @property
    def input_schema(self) -> dict[str, Any]:
        return self.parameters


def _obj(properties: dict[str, Any], required: tuple[str, ...] = ()) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(required),
        "additionalProperties": False,
    }


def _str(description: str = "", *, enum: list[str] | None = None, min_length: int | None = None) -> dict[str, Any]:
    spec: dict[str, Any] = {"type": "string"}
    if description:
        spec["description"] = description
    if enum is not None:
        spec["enum"] = enum
    if min_length is not None:
        spec["minLength"] = min_length
    return spec


def _str_list(description: str = "", *, min_items: int | None = None) -> dict[str, Any]:
    spec: dict[str, Any] = {"type": "array", "items": {"type": "string"}}
    if description:
        spec["description"] = description
    if min_items is not None:
        spec["minItems"] = min_items
    return spec


def _int(description: str = "", *, minimum: int | None = None) -> dict[str, Any]:
    spec: dict[str, Any] = {"type": "integer"}
    if description:
        spec["description"] = description
    if minimum is not None:
        spec["minimum"] = minimum
    return spec


def _bool(description: str = "") -> dict[str, Any]:
    spec: dict[str, Any] = {"type": "boolean"}
    if description:
        spec["description"] = description
    return spec


def _append_opt(argv: list[str], flag: str, args: dict[str, Any], key: str) -> None:
    value = args.get(key)
    if value is not None and value != "":
        argv.extend([flag, str(value)])


def _append_list(argv: list[str], flag: str, args: dict[str, Any], key: str) -> None:
    if key in args and args[key] is not None:
        argv.append(flag)
        argv.extend(str(v) for v in args[key])


def _argv_init(a: dict[str, Any]) -> list[str]:
    argv = ["init"]
    _append_opt(argv, "--reports-dir", a, "reports_dir")
    return argv


def _argv_config(a: dict[str, Any]) -> list[str]:
    return ["config"]


def _argv_plan_ls(a: dict[str, Any]) -> list[str]:
    return ["plan", "ls"]


def _argv_plan_new(a: dict[str, Any]) -> list[str]:
    argv = ["plan", "new", a["name"]]
    _append_opt(argv, "--title", a, "title")
    _append_list(argv, "--repos", a, "repos")
    _append_opt(argv, "--from", a, "from_doc")
    return argv


def _argv_plan_import(a: dict[str, Any]) -> list[str]:
    argv = ["plan", "import", a["name"], a["doc"]]
    _append_opt(argv, "--title", a, "title")
    _append_list(argv, "--repos", a, "repos")
    return argv


def _argv_plan_show(a: dict[str, Any]) -> list[str]:
    return ["plan", "show", a["name"]]


def _argv_plan_add(a: dict[str, Any]) -> list[str]:
    argv = ["plan", "add", a["name"], a["title"]]
    _append_opt(argv, "--acceptance", a, "acceptance")
    _append_list(argv, "--paths", a, "paths")
    _append_list(argv, "--repos", a, "repos")
    _append_opt(argv, "--status", a, "status")
    _append_opt(argv, "--after", a, "after")
    return argv


def _argv_plan_set(a: dict[str, Any]) -> list[str]:
    argv = ["plan", "set", a["name"], a["id"]]
    _append_opt(argv, "--status", a, "status")
    _append_opt(argv, "--note", a, "note")
    _append_opt(argv, "--blocker", a, "blocker")
    if "acceptance" in a and a["acceptance"] is not None:
        argv.extend(["--acceptance", str(a["acceptance"])])
    _append_list(argv, "--paths", a, "paths")
    _append_list(argv, "--repos", a, "repos")
    return argv


def _argv_plan_issue(a: dict[str, Any]) -> list[str]:
    return ["plan", "issue", "--", a["name"], a["id"], a["text"]]


def _argv_plan_dismiss(a: dict[str, Any]) -> list[str]:
    return ["plan", "dismiss", a["name"], *a["hashes"]]


def _argv_plan_rm(a: dict[str, Any]) -> list[str]:
    return ["plan", "rm", a["name"], a["id"]]


def _argv_status(a: dict[str, Any]) -> list[str]:
    argv = ["status", a["plan"]]
    if a.get("days") is not None:
        argv.extend(["--days", str(a["days"])])
    _append_opt(argv, "--date", a, "date")
    if a.get("no_worktree"):
        argv.append("--no-worktree")
    return argv


def _argv_report(a: dict[str, Any]) -> list[str]:
    argv = ["report", a["plan"]]
    if a.get("days") is not None:
        argv.extend(["--days", str(a["days"])])
    _append_opt(argv, "--date", a, "date")
    _append_opt(argv, "--summary", a, "summary")
    _append_opt(argv, "--from", a, "from_json")
    if a.get("force"):
        argv.append("--force")
    if a.get("no_worktree"):
        argv.append("--no-worktree")
    return argv


def _argv_brief(a: dict[str, Any]) -> list[str]:
    argv = ["brief", a["plan"]]
    if a.get("days") is not None:
        argv.extend(["--days", str(a["days"])])
    _append_opt(argv, "--date", a, "date")
    _append_opt(argv, "--body", a, "body")
    _append_opt(argv, "--from", a, "from_json")
    if a.get("force"):
        argv.append("--force")
    if a.get("pdf"):
        argv.append("--pdf")
    if a.get("no_worktree"):
        argv.append("--no-worktree")
    return argv


def _argv_notes_add(a: dict[str, Any]) -> list[str]:
    argv = ["notes", "add"]
    _append_opt(argv, "--date", a, "date")
    _append_opt(argv, "--type", a, "type")
    for tag in a.get("tag") or []:
        argv.extend(["--tag", tag])
    argv.extend(["--", a["text"]])
    return argv


def _argv_notes_list(a: dict[str, Any]) -> list[str]:
    argv = ["notes", "list"]
    if a.get("days") is not None:
        argv.extend(["--days", str(a["days"])])
    _append_opt(argv, "--period", a, "period")
    _append_opt(argv, "--date", a, "date")
    if a.get("all"):
        argv.append("--all")
    return argv


def _argv_notes_done(a: dict[str, Any]) -> list[str]:
    argv = ["notes", "done", str(a["id"])]
    if a.get("undone"):
        argv.append("--undone")
    return argv


def _argv_guide(a: dict[str, Any]) -> list[str]:
    argv = ["guide"]
    _append_opt(argv, "--kind", a, "kind")
    _append_opt(argv, "--audience", a, "audience")
    return argv


_COMMON_STATUS = _str(
    "需求状态", enum=list(STATUSES)
)


TOOLS: dict[str, Tool] = {
    "init": Tool(
        "init",
        "初始化 self-reporter 配置，可用 reports_dir 指定后续报告输出目录。",
        _obj({"reports_dir": _str("后续报告输出目录（写入 [report].reports_dir）")}),
        _argv_init,
    ),
    "config": Tool(
        "config",
        "显示当前生效的配置（配置文件、数据目录、报告目录、作者过滤与扫描范围）。",
        _obj({}),
        _argv_config,
    ),
    "plan_ls": Tool(
        "plan_ls",
        "列出所有需求清单及其条目/状态计数。",
        _obj({}),
        _argv_plan_ls,
    ),
    "plan_new": Tool(
        "plan_new",
        "新建需求清单；可用 from_doc 同时从需求文档导入条目。",
        _obj(
            {
                "name": _str("清单名", min_length=1),
                "title": _str("清单标题"),
                "repos": _str_list("默认仓库路径列表"),
                "from_doc": _str("要导入的需求文档路径"),
            },
            ("name",),
        ),
        _argv_plan_new,
    ),
    "plan_import": Tool(
        "plan_import",
        "从需求文档追加导入条目到清单（跳过重复标题）。",
        _obj(
            {
                "name": _str("清单名", min_length=1),
                "doc": _str("需求文档路径", min_length=1),
                "title": _str("清单不存在时的标题"),
                "repos": _str_list("默认仓库路径列表"),
            },
            ("name", "doc"),
        ),
        _argv_plan_import,
    ),
    "plan_show": Tool(
        "plan_show",
        "打印需求清单详情（需求项、状态、验收标准、证据路径与进展/问题）。",
        _obj({"name": _str("清单名", min_length=1)}, ("name",)),
        _argv_plan_show,
    ),
    "plan_add": Tool(
        "plan_add",
        "给清单加一条需求；ID 按顺位分配，插入点之后的条目顺位 +1。",
        _obj(
            {
                "name": _str("清单名", min_length=1),
                "title": _str("需求标题", min_length=1),
                "acceptance": _str("验收标准"),
                "paths": _str_list("相对仓库根的 glob 证据路径列表"),
                "repos": _str_list("覆盖清单默认仓库的范围"),
                "status": _COMMON_STATUS,
                "after": _str("插到哪个 ID 之后（默认插到在排期块末尾）"),
            },
            ("name", "title"),
        ),
        _argv_plan_add,
    ),
    "plan_set": Tool(
        "plan_set",
        "修改需求项的状态/进展/问题/验收/路径/仓库范围。",
        _obj(
            {
                "name": _str("清单名", min_length=1),
                "id": _str("需求 ID，如 R1", min_length=1),
                "status": _COMMON_STATUS,
                "note": _str("追加一条进展备注"),
                "blocker": _str("追加一条问题/阻塞"),
                "acceptance": _str("新的验收标准（传空字符串可清空）"),
                "paths": _str_list("新的证据路径列表（传空列表可清空）"),
                "repos": _str_list("新的仓库范围列表（传空列表可清空）"),
            },
            ("name", "id"),
        ),
        _argv_plan_set,
    ),
    "plan_issue": Tool(
        "plan_issue",
        "给需求记一条完成过程中暴露、但未必阻塞的问题。",
        _obj(
            {
                "name": _str("清单名", min_length=1),
                "id": _str("需求 ID，如 R1", min_length=1),
                "text": _str("问题说明", min_length=1),
            },
            ("name", "id", "text"),
        ),
        _argv_plan_issue,
    ),
    "plan_dismiss": Tool(
        "plan_dismiss",
        "把提交标记为与需求无关，不再列入「未归类改动」。",
        _obj(
            {
                "name": _str("清单名", min_length=1),
                "hashes": _str_list("提交 hash 列表（可只给前 7 位）", min_items=1),
            },
            ("name", "hashes"),
        ),
        _argv_plan_dismiss,
    ),
    "plan_rm": Tool(
        "plan_rm",
        "删除一条需求，其余条目自动重编号。",
        _obj(
            {
                "name": _str("清单名", min_length=1),
                "id": _str("需求 ID，如 R1", min_length=1),
            },
            ("name", "id"),
        ),
        _argv_plan_rm,
    ),
    "status": Tool(
        "status",
        "按需求项汇总 git 证据并写出快照（agent 读这个做判断）。",
        _obj(
            {
                "plan": _str("清单名", min_length=1),
                "days": _int("证据窗口天数，默认 14", minimum=1),
                "date": _str("报告日期 YYYY-MM-DD，默认今天"),
                "no_worktree": _bool("不采集未提交改动"),
            },
            ("plan",),
        ),
        _argv_status,
    ),
    "report": Tool(
        "report",
        "生成需求进度报告并落盘；summary 为内联 Markdown 文本。",
        _obj(
            {
                "plan": _str("清单名", min_length=1),
                "days": _int("证据窗口天数，默认 14", minimum=1),
                "date": _str("报告日期 YYYY-MM-DD，默认今天"),
                "summary": _str("agent 撰写的摘要 Markdown 正文（内联文本，落盘前写临时文件）"),
                "from_json": _str("复用 status 写出的证据快照路径"),
                "force": _bool("覆盖已存在的报告"),
                "no_worktree": _bool("不采集未提交改动"),
            },
            ("plan",),
        ),
        _argv_report,
        inline_text=("summary",),
    ),
    "brief": Tool(
        "brief",
        "生成一页式进度简报并落盘；body 为内联 Markdown 文本，可选导出 PDF。",
        _obj(
            {
                "plan": _str("清单名", min_length=1),
                "days": _int("证据窗口天数，默认 14", minimum=1),
                "date": _str("报告日期 YYYY-MM-DD，默认今天"),
                "body": _str("简报正文 Markdown（内联文本，落盘前写临时文件）"),
                "from_json": _str("复用 status 写出的证据快照路径"),
                "force": _bool("覆盖已存在的简报"),
                "pdf": _bool("同时导出 PDF（本机 Edge/Chrome 无头打印）"),
                "no_worktree": _bool("不采集未提交改动"),
            },
            ("plan",),
        ),
        _argv_brief,
        inline_text=("body",),
    ),
    "notes_add": Tool(
        "notes_add",
        "添加一条随手笔记或待办。",
        _obj(
            {
                "text": _str("笔记/待办内容", min_length=1),
                "date": _str("日期 YYYY-MM-DD，默认今天"),
                "type": _str("note=笔记，todo=待办", enum=list(NOTE_TYPES)),
                "tag": _str_list("标签列表"),
            },
            ("text",),
        ),
        _argv_notes_add,
    ),
    "notes_list": Tool(
        "notes_list",
        "列出窗口内的笔记与待办（默认含窗口之前未完成的待办）。",
        _obj(
            {
                "days": _int("最近 N 天（含 date 当天）", minimum=1),
                "period": _str("day=日报，week=本周至今", enum=["day", "week"]),
                "date": _str("日期 YYYY-MM-DD，默认今天"),
                "all": _bool("列出全部历史笔记"),
            }
        ),
        _argv_notes_list,
    ),
    "notes_done": Tool(
        "notes_done",
        "标记待办完成或改回未完成。",
        _obj(
            {
                "id": _int("笔记 ID", minimum=1),
                "undone": _bool("改回未完成"),
            },
            ("id",),
        ),
        _argv_notes_done,
    ),
    "guide": Tool(
        "guide",
        "打印摘要骨架（按报告类型与受众）。",
        _obj(
            {
                "kind": _str("报告类型", enum=["activity", "progress", "brief"]),
                "audience": _str("受众", enum=["team", "manager", "self"]),
            }
        ),
        _argv_guide,
    ),
}


class _RpcError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _validate_value(path: str, value: Any, spec: dict[str, Any]) -> str | None:
    typ = spec.get("type")
    if typ == "string":
        if not isinstance(value, str):
            return f"参数 {path} 必须是字符串"
        min_length = spec.get("minLength")
        if min_length is not None and len(value) < min_length:
            return f"参数 {path} 不能为空"
    elif typ == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            return f"参数 {path} 必须是整数"
        minimum = spec.get("minimum")
        if minimum is not None and value < minimum:
            return f"参数 {path} 必须 >= {minimum}"
    elif typ == "boolean":
        if not isinstance(value, bool):
            return f"参数 {path} 必须是布尔值"
    elif typ == "array":
        if not isinstance(value, list):
            return f"参数 {path} 必须是数组"
        min_items = spec.get("minItems")
        if min_items is not None and len(value) < min_items:
            return f"参数 {path} 至少需要 {min_items} 项"
        item_spec = spec.get("items")
        if item_spec:
            for index, item in enumerate(value):
                err = _validate_value(f"{path}[{index}]", item, item_spec)
                if err:
                    return err
    if "enum" in spec and value not in spec["enum"]:
        choices = "/".join(str(v) for v in spec["enum"])
        return f"参数 {path} 只能是 {choices}"
    return None


def _validate_arguments(tool: Tool, arguments: Any) -> str | None:
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        return "arguments 必须是对象"
    schema = tool.parameters
    properties = schema.get("properties", {})
    unknown = [key for key in arguments if key not in properties]
    if unknown:
        return f"未知参数: {', '.join(unknown)}"
    for key in schema.get("required", []):
        if key not in arguments or arguments[key] is None:
            return f"缺少必填参数: {key}"
    for key, value in arguments.items():
        if value is None:
            continue
        err = _validate_value(key, value, properties[key])
        if err:
            return err
    return None


def _materialize_inline(tool: Tool, arguments: dict[str, Any]) -> tuple[dict[str, Any], list[Path]]:
    prepared = dict(arguments)
    temp_paths: list[Path] = []
    for key in tool.inline_text:
        value = prepared.get(key)
        if not isinstance(value, str) or value == "":
            continue
        fd, path = tempfile.mkstemp(prefix=f"self-reporter-{key}-", suffix=".md")
        os.close(fd)
        temp = Path(path)
        temp.write_text(value, encoding="utf-8")
        temp_paths.append(temp)
        prepared[key] = path
    return prepared, temp_paths


def _exit_detail(exc: SystemExit, captured_err: str) -> str:
    code = exc.code
    if code == 0:
        return ""
    if isinstance(code, str) and code.strip():
        message = code.strip()
        return f"{captured_err}\n{message}".strip() if captured_err else message
    if captured_err.strip():
        return captured_err.strip()
    if code is not None:
        return f"命令退出码: {code}"
    return "命令异常退出"


def _error_text(stdout: str, detail: str) -> str:
    stdout = stdout.strip()
    detail = detail.strip()
    if stdout and detail:
        return f"{stdout}\n{detail}"
    return stdout or detail or "命令失败"


def _run_cli(argv: list[str]) -> tuple[str, bool]:
    out = io.StringIO()
    err = io.StringIO()
    # A tool call must neither read the MCP protocol stream from stdin nor let
    # cli.main's UTF-8 stdio reconfiguration touch the live JSON-RPC stream.
    saved_stdin = sys.stdin
    sys.stdin = io.StringIO("")
    try:
        try:
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(list(argv))
        except SystemExit as exc:
            if exc.code == 0:
                return out.getvalue(), False
            return _error_text(out.getvalue(), _exit_detail(exc, err.getvalue())), True
        except Exception as exc:  # tool calls must never raise out of the server
            detail = str(exc).strip() or type(exc).__name__
            return _error_text(out.getvalue(), f"{type(exc).__name__}: {detail}"), True
    finally:
        sys.stdin = saved_stdin
    if code != 0:
        detail = err.getvalue().strip() or f"命令退出码: {code}"
        return _error_text(out.getvalue(), detail), True
    return out.getvalue(), False


def invoke_tool(tool: Tool, arguments: Any) -> tuple[str, bool]:
    err = _validate_arguments(tool, arguments)
    if err:
        return err, True
    prepared, temp_paths = _materialize_inline(tool, arguments)
    try:
        argv = tool.build_argv(prepared)
        return _run_cli(argv)
    except Exception as exc:  # includes SystemExit/validation issues in builders
        return f"{type(exc).__name__}: {exc}", True
    finally:
        for path in temp_paths:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


def _tool_result(text: str, is_error: bool) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": text}],
        "isError": bool(is_error),
    }


def _list_tools() -> dict[str, Any]:
    return {
        "tools": [
            {
                "name": tool.name,
                "description": tool.description,
                "inputSchema": tool.input_schema,
            }
            for tool in TOOLS.values()
        ]
    }


def _initialize(params: Any) -> dict[str, Any]:
    requested = None
    if isinstance(params, dict) and isinstance(params.get("protocolVersion"), str):
        requested = params["protocolVersion"]
    version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else DEFAULT_PROTOCOL_VERSION
    return {
        "protocolVersion": version,
        "capabilities": {"tools": {"listChanged": False}},
        "serverInfo": {"name": SERVER_NAME, "version": __version__},
    }


def _call_tool(params: Any) -> dict[str, Any]:
    if not isinstance(params, dict):
        raise _RpcError(-32602, "tools/call 缺少 params 对象")
    name = params.get("name")
    if not isinstance(name, str) or not name:
        raise _RpcError(-32602, "tools/call 缺少工具名 name")
    tool = TOOLS.get(name)
    if tool is None:
        return _tool_result(f"未知工具: {name}", True)
    arguments = params.get("arguments", {})
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise _RpcError(-32602, "tools/call 的 arguments 必须是对象")
    text, is_error = invoke_tool(tool, arguments)
    return _tool_result(text, is_error)


def _dispatch(message: Any) -> dict[str, Any] | None:
    if not isinstance(message, dict):
        return _rpc_error(None, -32600, "Invalid Request")
    if "id" in message:
        request_id = message.get("id")
        is_notification = False
    else:
        request_id = None
        is_notification = True
    method = message.get("method")
    if method == "notifications/initialized":
        if is_notification:
            return None
        return {"jsonrpc": "2.0", "id": request_id, "result": {}}
    if not isinstance(method, str):
        if is_notification:
            return None
        return _rpc_error(request_id, -32600, "Invalid Request: method 必须是字符串")
    if message.get("jsonrpc") not in (None, "2.0"):
        if is_notification:
            return None
        return _rpc_error(request_id, -32600, "Invalid Request: jsonrpc 必须是 2.0")

    try:
        if method == "initialize":
            result = _initialize(message.get("params"))
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = _list_tools()
        elif method == "tools/call":
            result = _call_tool(message.get("params"))
        else:
            if is_notification:
                return None
            return _rpc_error(request_id, -32601, f"Method not found: {method}")
    except _RpcError as exc:
        if is_notification:
            return None
        return _rpc_error(request_id, exc.code, exc.message)

    if is_notification:
        return None
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _rpc_error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": code, "message": message},
    }


def _write(out_stream: TextIO, payload: dict[str, Any]) -> None:
    out_stream.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
    out_stream.flush()


def serve(
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Run newline-delimited JSON-RPC 2.0 MCP server over stdio."""
    in_stream = stdin if stdin is not None else sys.stdin
    out_stream = stdout if stdout is not None else sys.stdout
    err_stream = stderr if stderr is not None else sys.stderr

    for raw_line in in_stream:
        if isinstance(raw_line, bytes):
            line = raw_line.decode("utf-8", errors="replace").strip()
        else:
            line = raw_line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            _write(out_stream, _rpc_error(None, -32700, f"Parse error: {exc.msg}"))
            continue
        try:
            response = _dispatch(message)
        except Exception as exc:
            print(f"[self-reporter mcp] 未处理异常: {exc}", file=err_stream)
            if isinstance(message, dict) and "id" not in message:
                response = None
            else:
                request_id = message.get("id") if isinstance(message, dict) else None
                response = _rpc_error(request_id, -32603, f"Internal error: {exc}")
        if response is not None:
            _write(out_stream, response)
    return 0


if __name__ == "__main__":
    raise SystemExit(serve())
