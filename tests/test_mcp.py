from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from self_reporter import __version__, cli, mcp


def _rpc(request_id, method, params=None):
    message = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        message["params"] = params
    return message


def _call(request_id, name, arguments=None):
    params = {"name": name}
    if arguments is not None:
        params["arguments"] = arguments
    return _rpc(request_id, "tools/call", params)


class McpServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data = self.root / "data"
        self.config = self.root / "config.toml"
        self.config.write_text(
            "[author]\nnames = []\n\n[scan]\n"
            "roots = []\nrepos = []\nmax_depth = 1\n\n"
            f'[report]\ndata_dir = "{self.data.as_posix()}"\n'
            f'reports_dir = "{(self.data / "reports").as_posix()}"\nmax_commits_per_repo = 30\n',
            encoding="utf-8",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def _serve(self, messages):
        lines = [
            message if isinstance(message, str) else json.dumps(message, ensure_ascii=False)
            for message in messages
        ]
        out = io.StringIO()
        err = io.StringIO()
        with mock.patch.dict(os.environ, {"SELF_REPORTER_CONFIG": str(self.config)}):
            code = mcp.serve(io.StringIO("\n".join(lines) + "\n"), out, err)
        raw = out.getvalue()
        parsed = [json.loads(line) for line in raw.splitlines() if line.strip()]
        return code, parsed, raw, err.getvalue()

    def test_initialize_notification_and_tools_list(self):
        code, responses, _, _ = self._serve([
            _rpc(1, "initialize", {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "test-client", "version": "1"},
            }),
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            _rpc(2, "tools/list"),
        ])
        self.assertEqual(code, 0)
        self.assertEqual([r["id"] for r in responses], [1, 2])

        init = responses[0]["result"]
        self.assertEqual(
            init["serverInfo"], {"name": "self-reporter", "version": __version__}
        )
        self.assertEqual(init["capabilities"], {"tools": {"listChanged": False}})
        self.assertEqual(init["protocolVersion"], "2025-03-26")

        tools = responses[1]["result"]["tools"]
        names = {tool["name"] for tool in tools}
        self.assertTrue({
            "init", "config", "plan_ls", "plan_new", "plan_show", "plan_add",
            "plan_set", "plan_issue", "plan_dismiss", "plan_rm", "status",
            "report", "brief", "notes_add", "notes_list", "notes_done", "guide",
        } <= names)
        plan_new = next(tool for tool in tools if tool["name"] == "plan_new")
        self.assertEqual(plan_new["inputSchema"]["required"], ["name"])
        self.assertIn("name", plan_new["inputSchema"]["properties"])

    def test_initialize_falls_back_to_supported_protocol_version(self):
        code, responses, _, _ = self._serve([
            _rpc(1, "initialize", {"protocolVersion": "1999-01-01"}),
        ])
        self.assertEqual(code, 0)
        self.assertEqual(responses[0]["result"]["protocolVersion"], "2025-03-26")

    def test_config_and_plan_roundtrip_uses_temp_config_and_data_dir(self):
        code, responses, _, _ = self._serve([
            _call(1, "config", {}),
            _call(2, "plan_new", {"name": "demo", "title": "演示"}),
            _call(3, "plan_add", {"name": "demo", "title": "接口", "paths": ["src/**"]}),
            _call(4, "plan_show", {"name": "demo"}),
            _call(5, "report", {"plan": "demo", "summary": "## 概览\n完成一半。"}),
        ])
        self.assertEqual(code, 0)
        self.assertEqual([r["id"] for r in responses], [1, 2, 3, 4, 5])
        results = {r["id"]: r["result"] for r in responses}
        for request_id, result in results.items():
            self.assertFalse(result["isError"], result)

        config_text = results[1]["content"][0]["text"]
        self.assertIn(str(self.config), config_text)
        self.assertIn(str(self.data), config_text)
        self.assertIn("来自配置", config_text)

        self.assertIn("demo.yaml", results[2]["content"][0]["text"])
        self.assertTrue((self.data / "plans" / "demo.yaml").is_file())

        show_text = results[4]["content"][0]["text"]
        self.assertIn("# 演示", show_text)
        self.assertIn("接口", show_text)
        self.assertIn("src/**", show_text)

        report_text = results[5]["content"][0]["text"]
        self.assertIn("报告:", report_text)
        reports = list((self.data / "reports" / "demo").glob("*-progress.md"))
        self.assertEqual(len(reports), 1)
        self.assertIn("完成一半", reports[0].read_text(encoding="utf-8"))

    def test_invalid_arguments_unknown_tool_and_unknown_method(self):
        code, responses, _, _ = self._serve([
            _call(1, "plan_show", {}),
            _call(2, "plan_show", {"name": "demo", "extra": 1}),
            _call(3, "status", {"plan": "demo", "days": 0}),
            _call(4, "notes_done", {"id": "not-an-int"}),
            _call(5, "no_such_tool", {}),
            _rpc(6, "no/such/method"),
        ])
        self.assertEqual(code, 0)
        self.assertEqual([r["id"] for r in responses], [1, 2, 3, 4, 5, 6])

        for index in range(4):
            result = responses[index]["result"]
            self.assertTrue(result["isError"], result)
            self.assertEqual(sorted(result.keys()), ["content", "isError"])

        self.assertIn("缺少必填参数: name", responses[0]["result"]["content"][0]["text"])
        self.assertIn("未知参数: extra", responses[1]["result"]["content"][0]["text"])
        self.assertIn("必须 >= 1", responses[2]["result"]["content"][0]["text"])
        self.assertIn("必须是整数", responses[3]["result"]["content"][0]["text"])

        unknown_tool = responses[4]["result"]
        self.assertTrue(unknown_tool["isError"])
        self.assertIn("未知工具: no_such_tool", unknown_tool["content"][0]["text"])

        unknown_method = responses[5]
        self.assertNotIn("result", unknown_method)
        self.assertEqual(unknown_method["error"]["code"], -32601)
        self.assertIn("no/such/method", unknown_method["error"]["message"])

    def test_cli_error_keeps_stdout_valid_jsonrpc_only(self):
        code, responses, raw, stderr = self._serve([
            _call(1, "plan_new", {"name": "demo", "title": "演示"}),
            _call(2, "plan_show", {"name": "missing"}),
            _call(3, "config", {}),
        ])
        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")

        lines = raw.splitlines()
        self.assertEqual(len(lines), 3)
        for line in lines:
            payload = json.loads(line)
            self.assertEqual(payload["jsonrpc"], "2.0")
            self.assertIn("id", payload)
            self.assertTrue("result" in payload or "error" in payload)

        self.assertFalse(responses[0]["result"]["isError"])
        failed = responses[1]["result"]
        self.assertTrue(failed["isError"])
        self.assertIn("清单不存在", failed["content"][0]["text"])
        self.assertFalse(responses[2]["result"]["isError"])

    def test_notifications_never_get_a_response(self):
        code, responses, raw, _ = self._serve([
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "method": "notifications/unknown"},
            {"jsonrpc": "2.0", "method": "tools/call",
             "params": {"name": "config", "arguments": {}}},
            {"jsonrpc": "2.0", "method": "tools/call",
             "params": {"name": "plan_show", "arguments": {}}},
            _rpc(99, "ping"),
        ])
        self.assertEqual(code, 0)
        self.assertEqual(len(responses), 1)
        self.assertEqual(len(raw.splitlines()), 1)
        self.assertEqual(responses[0]["id"], 99)
        self.assertEqual(responses[0]["result"], {})


class NotesListDaysCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data = self.root / "data"
        self.config = self.root / "config.toml"
        self.config.write_text(
            "[author]\nnames = []\n\n[scan]\n"
            "roots = []\nrepos = []\nmax_depth = 1\n\n"
            f'[report]\ndata_dir = "{self.data.as_posix()}"\n'
            f'reports_dir = "{(self.data / "reports").as_posix()}"\n',
            encoding="utf-8",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"SELF_REPORTER_CONFIG": str(self.config)}):
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_notes_list_days_window_and_period_precedence(self):
        code, _, _ = self._run(
            "notes", "add", "--date", "2026-03-01", "--type", "note", "--", "旧笔记"
        )
        self.assertEqual(code, 0)
        code, _, _ = self._run(
            "notes", "add", "--date", "2026-03-04", "--type", "note", "--", "今天笔记"
        )
        self.assertEqual(code, 0)

        code, out, _ = self._run("notes", "list", "--date", "2026-03-04", "--days", "3")
        self.assertEqual(code, 0)
        self.assertIn("今天笔记", out)
        self.assertNotIn("旧笔记", out)

        code, out, _ = self._run("notes", "list", "--date", "2026-03-04", "--days", "7")
        self.assertEqual(code, 0)
        self.assertIn("旧笔记", out)
        self.assertIn("今天笔记", out)

        code, out, _ = self._run("notes", "list", "--date", "2026-03-04", "--period", "day")
        self.assertEqual(code, 0)
        self.assertIn("今天笔记", out)
        self.assertNotIn("旧笔记", out)

        code, out, _ = self._run(
            "notes", "list", "--date", "2026-03-04", "--days", "7", "--period", "day"
        )
        self.assertEqual(code, 0)
        self.assertIn("旧笔记", out)


if __name__ == "__main__":
    unittest.main()
