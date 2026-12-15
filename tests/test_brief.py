from __future__ import annotations

import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path
from unittest import mock

from self_reporter import brief, cli, evidence, export, gitcollect
from self_reporter.plan import Item, Plan


def fake_bundle(plan: Plan) -> evidence.Bundle:
    col = gitcollect.Collection(
        period="14d", date="2026-03-04", start="2026-03-04T00:00:00",
        end="2026-03-04T23:59:59", start_date="2026-03-04",
        repos=[gitcollect.RepoStat(name="repo", path="D:/repo")],
        scanned_repos=1,
    )
    return evidence.gather(col, plan)


class BriefRenderTest(unittest.TestCase):
    def _plan(self):
        return Plan(name="demo", title="GIM 双向", items=[
            Item(id="R1", title="解析", status="done"),
            Item(id="R2", title="建库", status="todo"),
            Item(id="R3", title="读库", status="blocked", blockers=["缺库"]),
            Item(id="R4", title="旧项", status="deferred"),
        ])

    def test_header_counts_exclude_deferred(self):
        plan = self._plan()
        text = brief.render_brief(plan, fake_bundle(plan), None, date(2026, 3, 4), 14)
        self.assertIn("# GIM 双向 · 进度简报", text)
        self.assertIn("需求 3 项", text)
        self.assertIn("待交付 1", text)
        self.assertIn("完成率 33%", text)
        self.assertNotIn("旧项", text)

    def test_body_is_used_and_technical_detail_absent(self):
        plan = self._plan()
        body = "## 结论\n主链路已通。\n\n## 下一步\n- 定编码口径\n"
        text = brief.render_brief(plan, fake_bundle(plan), body, date(2026, 3, 4), 14)
        self.assertIn("主链路已通", text)
        self.assertIn("定编码口径", text)
        for leaked in ("`", "src/", "D:/"):
            self.assertNotIn(leaked, text)

    def test_overview_table_uses_plain_wording(self):
        plan = self._plan()
        text = brief.render_brief(plan, fake_bundle(plan), "## 结论\n已过半。", date(2026, 3, 4), 14)
        self.assertIn("## 进度一览", text)
        self.assertIn("| 事项 | 进度 | 备注 |", text)
        self.assertIn("| 解析 | 待交付 | 代码已完成 |", text)
        self.assertIn("| 建库 | 待启动 | — |", text)
        self.assertIn("| 读库 | 受阻 | 缺库 |", text)
        table = text.split("## 进度一览")[1]
        self.assertNotIn("| 已完成 |", table)   # 状态列不用台账词
        self.assertNotIn("已交付", table)

    def test_done_note_reports_code_done_and_issues(self):
        plan = Plan(name="demo", title="演示", items=[
            Item(id="R1", title="解析", status="done", issues=["属性键跨厂商不一致", "部分字段单位缺失"]),
        ])
        text = brief.render_brief(plan, fake_bundle(plan), None, date(2026, 3, 4), 14)
        self.assertIn("代码已完成；属性键跨厂商不一致；部分字段单位缺失", text)
        self.assertNotIn("测试", text.split("进度一览")[1])

    def test_auto_body_when_missing(self):
        plan = self._plan()
        text = brief.render_brief(plan, fake_bundle(plan), None, date(2026, 3, 4), 14)
        self.assertIn("## 结论", text)
        self.assertIn("## 下一步", text)
        self.assertIn("建库", text)


class MarkdownToHtmlTest(unittest.TestCase):
    def test_headings_lists_tables_inline(self):
        md = """# 标题

> 需求 3 项 · 完成率 33%

## 小节

- 一条 **重点**
- 带 `code` 的一条

| ID | 需求 |
|---|---|
| R1 | 解析 |

---

结尾段落
"""
        body = export.markdown_to_html(md)
        self.assertIn("<h1>标题</h1>", body)
        self.assertIn("<blockquote>", body)
        self.assertIn("<h2>小节</h2>", body)
        self.assertIn("<li>一条 <strong>重点</strong></li>", body)
        self.assertIn("<code>code</code>", body)
        self.assertIn("<th>ID</th>", body)
        self.assertIn("<td>解析</td>", body)
        self.assertIn("<hr />", body)
        self.assertIn("<p>结尾段落</p>", body)

    def test_html_is_escaped(self):
        body = export.markdown_to_html("- <script>alert(1)</script>")
        self.assertNotIn("<script>", body)
        self.assertIn("&lt;script&gt;", body)

    def test_page_has_print_css(self):
        page = export.html_page("<p>x</p>", "标题 <x>")
        self.assertIn("@page { size: A4", page)
        self.assertIn("<title>标题 &lt;x&gt;</title>", page)


class ExportTest(unittest.TestCase):
    def test_write_html_next_to_markdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            md = Path(tmp) / "a.md"
            md.write_text("# 标题\n\n正文\n", encoding="utf-8")
            html_path = export.write_html(md)
            self.assertEqual(html_path.name, "a.html")
            self.assertIn("<h1>标题</h1>", html_path.read_text(encoding="utf-8"))

    def test_missing_browser_keeps_html_and_explains(self):
        with tempfile.TemporaryDirectory() as tmp:
            md = Path(tmp) / "a.md"
            md.write_text("# 标题\n", encoding="utf-8")
            with mock.patch.object(export, "find_browser", return_value=None):
                with self.assertRaises(export.ExportError) as ctx:
                    export.export_pdf(md)
            self.assertTrue((Path(tmp) / "a.html").is_file())
            self.assertIn("已生成 HTML", str(ctx.exception))


class BriefCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data = self.root / "data"
        self.config = self.root / "config.toml"
        self.config.write_text(
            "[author]\nnames = []\n\n[scan]\nroots = [\"" + self.root.as_posix() + "\"]\n"
            "repos = []\nmax_depth = 1\n\n[report]\ndata_dir = \"" + self.data.as_posix()
            + "\"\nreports_dir = \"" + (self.data / "reports").as_posix() + "\"\n",
            encoding="utf-8",
        )
        plans = self.data / "plans"
        plans.mkdir(parents=True)
        (plans / "demo.yaml").write_text(
            "name: demo\ntitle: 演示\nrepos: []\nitems:\n"
            "  - {id: R1, title: 解析, status: done}\n"
            "  - {id: R2, title: 建库, status: doing}\n",
            encoding="utf-8",
        )
        self.body = self.root / "body.md"
        self.body.write_text("## 结论\n已过半。\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"SELF_REPORTER_CONFIG": str(self.config)}):
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_brief_writes_one_page_and_refuses_overwrite(self):
        code, out, _ = self._run("brief", "demo", "--body", str(self.body))
        self.assertEqual(code, 0)
        target = Path(out.strip().split("简报:", 1)[1].strip())
        text = target.read_text(encoding="utf-8")
        self.assertIn("进度简报", text)
        self.assertIn("已过半", text)
        with self.assertRaises(SystemExit):
            self._run("brief", "demo", "--body", str(self.body))

    def test_brief_pdf_reports_paths(self):
        fake = (Path("x.html"), Path("x.pdf"))
        with mock.patch.object(cli.export, "export_pdf", return_value=fake) as mocked:
            code, out, _ = self._run("brief", "demo", "--body", str(self.body), "--pdf")
        self.assertEqual(code, 0)
        self.assertIn("PDF:", out)
        self.assertTrue(mocked.called)


if __name__ == "__main__":
    unittest.main()
