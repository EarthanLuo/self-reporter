from __future__ import annotations

import io
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path
from unittest import mock

from self_reporter import cli, evidence, gitcollect, progress
from self_reporter.config import AuthorCfg, Config, ReportCfg, ScanCfg
from self_reporter.plan import (
    Item,
    Plan,
    PlanStore,
    import_markdown,
    plan_from_dict,
    plan_to_dict,
)


def make_repo(root: Path) -> Path:
    repo = root / "repo"
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "me@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Me"], check=True)
    return repo


def write(repo: Path, name: str, content: str) -> Path:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def commit(repo: Path, message: str) -> None:
    env = dict(os.environ, GIT_AUTHOR_NAME="Me", GIT_AUTHOR_EMAIL="me@example.com",
               GIT_COMMITTER_NAME="Me", GIT_COMMITTER_EMAIL="me@example.com")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, env=env, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", message], check=True, env=env,
                   capture_output=True)


def fake_collection(repos: list[gitcollect.RepoStat], day: date | None = None) -> gitcollect.Collection:
    day = day or date.today()
    return gitcollect.Collection(
        period="14d",
        date=day.isoformat(),
        start=f"{day.isoformat()}T00:00:00",
        end=f"{day.isoformat()}T23:59:59",
        start_date=day.isoformat(),
        repos=repos,
        scanned_repos=len(repos),
    )


_HASHES = iter(range(1, 10_000))


def fake_commit(subject: str, files: list[str], ts: str = "2026-03-04T10:00:00+08:00") -> gitcollect.Commit:
    c = gitcollect.Commit(hash=f"{next(_HASHES):040x}", author="Me", email="me@example.com",
                          committed_at=ts, subject=subject)
    for path in files:
        c.files.append(gitcollect.FileChange(path=path, insertions=1, deletions=0))
        c.insertions += 1
    return c


class ImportMarkdownTest(unittest.TestCase):
    def test_extracts_checkboxes_bullets_and_numbered(self):
        doc = """# 需求
## 一期
- [x] R1 导出（验收：可加载）
- [ ] R2 校验
1. 脚本接入
2. 文档更新
"""
        plan, added = import_markdown("demo", doc)
        self.assertEqual([i.id for i in added], ["R1", "R2", "R3", "R4"])
        self.assertEqual(added[0].status, "done")
        self.assertEqual(added[0].acceptance, "可加载")
        self.assertEqual(added[1].status, "todo")
        self.assertEqual(plan.title, "需求")

    def test_skips_fenced_code_and_duplicates(self):
        doc = """- 条目
```
- 不算
```
- 条目
"""
        _, added = import_markdown("demo", doc)
        self.assertEqual(len(added), 1)

    def test_bracket_id_is_kept(self):
        _, added = import_markdown("demo", "- [R9] 收尾（验收：全绿）")
        self.assertEqual(added[0].id, "R9")
        self.assertEqual(added[0].acceptance, "全绿")


class PlanStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = PlanStore(Path(self.tmp.name) / "plans")

    def tearDown(self):
        self.tmp.cleanup()

    def test_roundtrip(self):
        plan = self.store.create("demo", "演示", ["D:/repo"])
        plan.items.append(Item(id="R1", title="导出", status="doing", acceptance="可加载",
                               paths=["src/**"], notes=["2026-03-04 起步"]))
        self.store.save(plan)
        loaded = self.store.load("demo")
        self.assertEqual(loaded.display_title, "演示")
        self.assertEqual(loaded.repos, ["D:/repo"])
        self.assertEqual(loaded.items[0].status, "doing")
        self.assertEqual(loaded.items[0].paths, ["src/**"])
        self.assertEqual(plan_to_dict(loaded)["items"][0]["title"], "导出")

    def test_illegal_names_rejected(self):
        for name in ["", "../x", "a/b", "a:b"]:
            with self.assertRaises(ValueError):
                self.store.path(name)

    def test_duplicate_ids_rejected(self):
        with self.assertRaises(ValueError):
            plan_from_dict(
                {"items": [{"id": "R1", "title": "a"}, {"id": "R1", "title": "b"}]}, "demo"
            )

    def test_save_persists_display_order(self):
        plan = self.store.create("demo")
        plan.items = [
            Item(id="R5", title="暂缓", status="deferred"),
            Item(id="R11", title="新增"),
            Item(id="R2", title="二"),
        ]
        self.store.save(plan)
        reloaded = self.store.load("demo")
        self.assertEqual([i.id for i in reloaded.items], ["R2", "R11", "R5"])

    def test_next_id_skips_used(self):
        plan = Plan(name="demo", items=[Item(id="R1", title="a"), Item(id="R3", title="c")])
        self.assertEqual(plan.next_id(), "R2")


class PlanInsertTest(unittest.TestCase):
    def test_insert_after_shifts_later_ids(self):
        plan = Plan(name="demo", items=[
            Item(id="R1", title="一", status="done"),
            Item(id="R2", title="二"),
            Item(id="R3", title="三", status="deferred"),
        ])
        new = plan.insert(Item(id="", title="新增"), after="R1")
        self.assertEqual(new.id, "R2")
        self.assertEqual([(i.id, i.title) for i in plan.items],
                         [("R1", "一"), ("R2", "新增"), ("R3", "二"), ("R4", "三")])

    def test_insert_defaults_to_end_of_active_block(self):
        plan = Plan(name="demo", items=[
            Item(id="R1", title="一"),
            Item(id="R2", title="二", status="deferred"),
        ])
        new = plan.insert(Item(id="", title="新增"))
        self.assertEqual(new.id, "R2")
        self.assertEqual([i.title for i in plan.items], ["一", "新增", "二"])
        self.assertEqual(plan.items[-1].status, "deferred")


class MatchPathTest(unittest.TestCase):
    def test_globs(self):
        self.assertTrue(evidence.match_path("src/pkg/x.py", ["src/**"]))
        self.assertFalse(evidence.match_path("src/pkg/x.py", ["src/*.py"]))
        self.assertTrue(evidence.match_path("src/x.py", ["src/*.py"]))
        self.assertTrue(evidence.match_path("docs/a.md", ["*.md"]))
        self.assertTrue(evidence.match_path("tests/test_a.py", ["tests/test_*.py"]))
        self.assertTrue(evidence.match_path("src\\win\\a.py", ["src/win/**"]))
        self.assertFalse(evidence.match_path("other/a.py", ["src/**"]))

    def test_repo_scope(self):
        repo = gitcollect.RepoStat(name="research", path="/repos/research")
        self.assertTrue(evidence.repo_in_scope(repo, []))
        self.assertTrue(evidence.repo_in_scope(repo, ["/repos/research"]))
        self.assertTrue(evidence.repo_in_scope(repo, ["research"]))
        self.assertFalse(evidence.repo_in_scope(repo, ["other"]))


class EvidenceTest(unittest.TestCase):
    def test_binds_commits_and_marks_unclassified(self):
        repo = gitcollect.RepoStat(
            name="repo",
            path="D:/repo",
            commits=[
                fake_commit("导出实现", ["src/exporter.py"]),
                fake_commit("无关改动", ["docs/readme.md"]),
            ],
            worktree=[gitcollect.DirtyFile(path="src/wip.py", status="M", insertions=2, deletions=0)],
        )
        plan = Plan(name="demo", repos=["D:/repo"], items=[
            Item(id="R1", title="导出", status="doing", paths=["src/**"]),
        ])
        bundle = evidence.gather(fake_collection([repo]), plan)
        ev = bundle.get(plan.items[0])
        self.assertEqual(len(ev.commits), 1)
        self.assertEqual(ev.commits[0].subject, "导出实现")
        self.assertEqual([d.path for d in ev.dirty], ["src/wip.py"])
        self.assertEqual(ev.last_date, "2026-03-04")  # 以提交时间为准
        self.assertEqual([c.subject for _, c in bundle.unclassified], ["无关改动"])

    def test_no_paths_marks_plan_unclassified(self):
        repo = gitcollect.RepoStat(
            name="repo", path="D:/repo",
            commits=[fake_commit("任意改动", ["src/a.py"])],
            worktree=[gitcollect.DirtyFile(path="src/wip.py", status="M", insertions=1)],
        )
        plan = Plan(name="demo", repos=["D:/repo"], items=[Item(id="R1", title="无路径")])
        bundle = evidence.gather(fake_collection([repo]), plan)
        self.assertFalse(bundle.classified)
        self.assertEqual([c.subject for _, c in bundle.unclassified], ["任意改动"])
        self.assertEqual([d.path for _, d in bundle.unclassified_dirty], ["src/wip.py"])
        text = progress.render_progress(plan, bundle, None, date(2026, 3, 4))
        self.assertIn("还没有需求项绑定", text)
        self.assertIn("任意改动", text)
        self.assertIn("未提交且未归入需求", text)

    def test_dismissed_commits_leave_unclassified(self):
        commit = fake_commit("无关文档", ["docs/x.md"])
        repo = gitcollect.RepoStat(name="repo", path="D:/repo", commits=[commit])
        plan = Plan(name="demo", repos=["D:/repo"],
                    items=[Item(id="R1", title="导出", paths=["src/**"])])
        plan.dismissed = [commit.hash[:7]]
        bundle = evidence.gather(fake_collection([repo]), plan)
        self.assertEqual(bundle.unclassified, [])
        self.assertEqual([c.hash for _, c in bundle.dismissed], [commit.hash])
        text = progress.render_progress(plan, bundle, None, date(2026, 3, 4))
        self.assertIn("已确认无关的提交", text)

    def test_unclassified_dirty_files_are_listed(self):
        repo = gitcollect.RepoStat(
            name="repo", path="D:/repo",
            worktree=[
                gitcollect.DirtyFile(path="src/a.py", status="M", insertions=1),
                gitcollect.DirtyFile(path="docs/notes.md", status="??"),
            ],
        )
        plan = Plan(name="demo", repos=["D:/repo"], items=[Item(id="R1", title="导出", paths=["src/**"])])
        bundle = evidence.gather(fake_collection([repo]), plan)
        self.assertTrue(bundle.classified)
        self.assertEqual([d.path for _, d in bundle.unclassified_dirty], ["docs/notes.md"])
        text = progress.render_progress(plan, bundle, None, date(2026, 3, 4))
        self.assertIn("docs/notes.md", text)

    def test_unbound_item_has_no_evidence_and_no_unclassified(self):
        repo = gitcollect.RepoStat(name="repo", path="D:/repo",
                                   commits=[fake_commit("任意", ["src/a.py"])])
        plan = Plan(name="demo", repos=["D:/repo"], items=[Item(id="R1", title="无路径")])
        bundle = evidence.gather(fake_collection([repo]), plan)
        self.assertEqual(bundle.get(plan.items[0]).summary(), "未绑定路径")
        # 未绑定不代表没有改动：提交会进未归类，并标记本次未做归类
        self.assertFalse(bundle.classified)
        self.assertEqual([c.subject for _, c in bundle.unclassified], ["任意"])

    def test_noise_files_do_not_bind(self):
        repo = gitcollect.RepoStat(name="repo", path="D:/repo",
                                   commits=[fake_commit("装依赖", ["node_modules/x/index.js"])])
        plan = Plan(name="demo", repos=["D:/repo"], items=[
            Item(id="R1", title="导出", paths=["**"]),
        ])
        bundle = evidence.gather(fake_collection([repo]), plan)
        self.assertEqual(bundle.get(plan.items[0]).commits, [])


class ProgressRenderTest(unittest.TestCase):
    def _bundle(self):
        repo = gitcollect.RepoStat(
            name="repo", path="D:/repo",
            commits=[fake_commit("导出实现", ["src/exporter.py"])],
            worktree=[gitcollect.DirtyFile(path="src/wip.py", status="M", insertions=1)],
        )
        plan = Plan(name="demo", title="演示项目", repos=["D:/repo"], items=[
            Item(id="R1", title="导出", status="done", acceptance="可加载", paths=["src/**"]),
            Item(id="R2", title="校验", status="doing", paths=["tests/**"],
                 notes=["2026-03-04 起步"]),
            Item(id="R3", title="性能", status="blocked", blockers=["缺数据"]),
            Item(id="R4", title="收尾", status="todo"),
        ])
        return plan, evidence.gather(fake_collection([repo]), plan)

    def test_sections_and_counts(self):
        plan, bundle = self._bundle()
        text = progress.render_progress(plan, bundle, "## 概览\n整体过半。", date(2026, 3, 4))
        for needle in ["# 项目进展 · 演示项目", "已完成 1", "进行中 1", "受阻 1", "未开始 1",
                       "完成率 25%", "## 状态总表", "## 已完成", "## 进行中", "## 受阻",
                       "## 未开始", "整体过半", "- 问题：缺数据", "未绑定路径"]:
            self.assertIn(needle, text)
        self.assertLess(text.index("## 已完成"), text.index("## 进行中"))
        self.assertLess(text.index("## 进行中"), text.index("## 受阻"))
        self.assertLess(text.index("## 受阻"), text.index("## 未开始"))

    def test_deferred_items_are_ignored(self):
        plan = Plan(name="demo", items=[
            Item(id="R1", title="暂缓项", status="deferred", paths=["src/**"], notes=["原文划线"]),
            Item(id="R2", title="在做", status="doing"),
        ])
        text = progress.render_progress(plan, evidence.gather(fake_collection([]), plan), None,
                                        date(2026, 3, 4))
        self.assertIn("需求 1 项", text)          # 只统计非排期项
        self.assertNotIn("暂缓项", text)           # 正文不出现
        self.assertNotIn("## 暂不排期", text)
        self.assertIn("另有 1 项暂不排期", text)    # 只在页脚注明数量
        digest = progress.status_digest(plan, evidence.gather(fake_collection([]), plan))
        self.assertNotIn("暂缓项", digest)
        self.assertIn("已忽略", digest)

    def test_items_follow_numeric_id_order(self):
        plan = Plan(name="demo", items=[
            Item(id="R11", title="十一"),
            Item(id="R10", title="十"),
            Item(id="R2", title="二"),
            Item(id="R1", title="一"),
            Item(id="R3", title="三deferred", status="deferred"),
        ])
        order = [i.id for i in plan.display_items()]
        self.assertEqual(order, ["R1", "R2", "R10", "R11", "R3"])  # 编号自然序，暂不排期末位
        self.assertEqual([i.id for i in plan.active_items()], ["R1", "R2", "R10", "R11"])

    def test_unclassified_section_lists_leftover_commits(self):
        repo = gitcollect.RepoStat(name="repo", path="D:/repo",
                                   commits=[fake_commit("顺手改", ["docs/x.md"])])
        plan = Plan(name="demo", repos=["D:/repo"], items=[Item(id="R1", title="导出", paths=["src/**"])])
        text = progress.render_progress(plan, evidence.gather(fake_collection([repo]), plan), None,
                                        date(2026, 3, 4))
        self.assertIn("## 未归类改动", text)
        self.assertIn("顺手改", text)


class PlanCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = make_repo(self.root)
        write(self.repo, "src/exporter.py", "x = 1\n")
        commit(self.repo, "feat: 导出实现")
        self.data = self.root / "data"
        self.config = self.root / "config.toml"
        self.config.write_text(
            "[author]\nnames = []\n\n[scan]\n"
            f'roots = ["{self.root.as_posix()}"]\nrepos = []\nmax_depth = 2\n\n'
            f'[report]\ndata_dir = "{self.data.as_posix()}"\n'
            f'reports_dir = "{(self.data / "reports").as_posix()}"\nmax_commits_per_repo = 30\n',
            encoding="utf-8",
        )
        self.req = self.root / "req.md"
        self.req.write_text("- [ ] R1 导出（验收：可加载）\n- [ ] R2 校验\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"SELF_REPORTER_CONFIG": str(self.config)}):
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_full_plan_flow(self):
        code, out, _ = self._run("plan", "new", "demo", "--title", "演示",
                                 "--repos", str(self.repo), "--from", str(self.req))
        self.assertEqual(code, 0)
        self.assertIn("导入 2 条", out)

        self._run("plan", "set", "demo", "R1", "--status", "done",
                  "--paths", "src/**", "--note", "导出完成")
        code, out, _ = self._run("plan", "show", "demo")
        self.assertIn("已完成", out)
        self.assertIn("src/**", out)

        code, out, _ = self._run("status", "demo", "--days", "7")
        self.assertEqual(code, 0)
        self.assertIn("需求证据", out)
        self.assertIn("feat: 导出实现", out)
        self.assertIn("快照:", out)

        snap = next((self.data / "work").glob("collect-7d-*.json"))
        summary = self.root / "sum.md"
        summary.write_text("## 概览\n完成一半。\n", encoding="utf-8")
        code, out, _ = self._run("report", "demo", "--from", str(snap),
                                 "--summary", str(summary))
        self.assertEqual(code, 0)
        report = Path(out.strip().split("报告:", 1)[1].strip())
        text = report.read_text(encoding="utf-8")
        self.assertIn("# 项目进展 · 演示", text)
        self.assertIn("完成一半", text)
        self.assertIn("feat: 导出实现", text)

        with self.assertRaises(SystemExit):
            self._run("report", "demo", "--from", str(snap), "--summary", str(summary))

    def test_plan_import_is_idempotent_for_duplicates(self):
        self._run("plan", "new", "demo", "--from", str(self.req))
        code, out, _ = self._run("plan", "import", "demo", str(self.req))
        self.assertEqual(code, 0)
        self.assertNotIn("+ R", out)  # 没有新增


if __name__ == "__main__":
    unittest.main()
