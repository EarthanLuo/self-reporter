from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime
from pathlib import Path
from unittest import mock

from self_reporter import builder, cli, config as config_mod, gitcollect
from self_reporter.config import AuthorCfg, Config, ReportCfg, ScanCfg
from self_reporter.notes import NoteStore


def _git(repo: Path, *args: str, author: str = "Me <me@example.com>") -> None:
    name, email = author.split(" <")
    env = dict(os.environ, GIT_AUTHOR_NAME=name, GIT_AUTHOR_EMAIL=email.strip(">"),
               GIT_COMMITTER_NAME=name, GIT_COMMITTER_EMAIL=email.strip(">"))
    subprocess.run(
        ["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True, env=env
    )
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "msg"], check=True,
        capture_output=True, text=True, env=env,
    )


def make_repo(root: Path) -> Path:
    repo = root / "repo"
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
    return repo


def write(repo: Path, name: str, content: str | bytes) -> Path:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")
    return path


class ConfigLookupTest(unittest.TestCase):
    def test_current_directory_config_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp) / "config.toml"
            local.write_text('[report]\ndata_dir = "D:/should-not-be-used"\n', encoding="utf-8")
            old = Path.cwd()
            os.chdir(tmp)
            try:
                with mock.patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("SELF_REPORTER_CONFIG", None)
                    cfg = config_mod.load_config()
                    candidates = config_mod.config_candidates()
            finally:
                os.chdir(old)
            self.assertNotEqual(cfg.report.data_dir, Path("D:/should-not-be-used"))
            self.assertNotIn(local, candidates)

    def test_reports_dir_defaults_to_home_self_reporter(self):
        cfg = config_mod.Config(
            source=None, author=AuthorCfg(), scan=ScanCfg(),
            report=ReportCfg(data_dir=Path("D:/data")),
        )
        self.assertEqual(cfg.reports_dir, Path.home() / "self-reporter" / "reports")

    def test_init_reports_dir_updates_existing_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_file = root / "config.toml"
            cfg_file.write_text(
                '# 保留注释\n[author]\nnames = ["Me"]\n\n[scan]\nroots = []\nrepos = []\n\n'
                '[report]\ndata_dir = "D:/data"\nmax_commits_per_repo = 30\n',
                encoding="utf-8",
            )
            out = io.StringIO()
            with mock.patch.dict(os.environ, {"SELF_REPORTER_CONFIG": str(cfg_file)}):
                with redirect_stdout(out):
                    code = cli.main(["init", "--path", str(cfg_file),
                                     "--reports-dir", str(root / "my-reports")])
                cfg = config_mod.load_config()
            self.assertEqual(code, 0)
            self.assertEqual(cfg.reports_dir, root / "my-reports")
            text = cfg_file.read_text(encoding="utf-8")
            self.assertIn("# 保留注释", text)
            self.assertIn('names = ["Me"]', text)
            self.assertIn("报告目录:", out.getvalue())
            self.assertIn("来自配置", out.getvalue())


class PeriodWindowTest(unittest.TestCase):
    def test_day_window_is_local_midnight_to_midnight(self):
        start, end, start_date = gitcollect.period_window(date(2026, 3, 4), "day")
        self.assertEqual(start, datetime(2026, 3, 4, 0, 0, 0))
        self.assertEqual(end, datetime(2026, 3, 5, 0, 0, 0))  # 开区间上界
        self.assertEqual(start_date, date(2026, 3, 4))

    def test_week_window_starts_monday(self):
        start, end, start_date = gitcollect.period_window(date(2026, 3, 4), "week")
        self.assertEqual(start_date, date(2026, 3, 2))  # 2026-03-02 是周一
        self.assertEqual(start, datetime(2026, 3, 2, 0, 0, 0))
        self.assertEqual(end, datetime(2026, 3, 5, 0, 0, 0))

    def test_unknown_period_rejected(self):
        with self.assertRaises(ValueError):
            gitcollect.period_window(date(2026, 3, 4), "month")


class CollectTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = make_repo(self.root)
        write(self.repo, "a.txt", "one\ntwo\n")
        _git(self.repo, author="Me <me@example.com>")
        write(self.repo, "b.txt", "x\ny\nz\n")
        _git(self.repo, author="Other <other@example.com>")

    def tearDown(self):
        self.tmp.cleanup()

    def _collect(self, names):
        start, end, _ = gitcollect.period_window(date.today(), "day")
        return gitcollect.collect_repo(self.repo, start, end, AuthorCfg(names=names))

    def test_author_filter_keeps_only_matching_commits(self):
        mine = self._collect(["Me"])
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0].insertions, 2)
        other = self._collect(["other@example.com"])
        self.assertEqual(len(other), 1)
        self.assertEqual(other[0].insertions, 3)
        everything = self._collect([])
        self.assertEqual(len(everything), 2)

    def test_wildcard_author_pattern(self):
        self.assertEqual(len(self._collect(["*@example.com"])), 2)

    def test_binary_file_numstat_does_not_crash(self):
        write(self.repo, "blob.bin", bytes(range(256)))
        _git(self.repo)
        commits = self._collect([])
        paths = {f.path: f for c in commits for f in c.files}
        self.assertIn("blob.bin", paths)
        self.assertTrue(paths["blob.bin"].binary)
        self.assertEqual(paths["blob.bin"].insertions, 0)

    def test_worktree_handles_chinese_space_paths_and_rename(self):
        write(self.repo, "报告 草稿.md", "hi\n")
        subprocess.run(["git", "-C", str(self.repo), "mv", "a.txt", "renamed a.txt"], check=True)
        dirty = {d.path: d for d in gitcollect.collect_worktree(self.repo)}
        self.assertIn("报告 草稿.md", dirty)
        self.assertEqual(dirty["报告 草稿.md"].status, "??")
        self.assertIn("renamed a.txt", dirty)
        self.assertEqual(dirty["renamed a.txt"].status, "R")

    def test_worktree_sums_staged_and_unstaged_changes(self):
        write(self.repo, "a.txt", "one\ntwo\nstaged\n")
        subprocess.run(["git", "-C", str(self.repo), "add", "a.txt"], check=True)
        write(self.repo, "a.txt", "one\ntwo\nstaged\nunstaged\n")
        dirty = {d.path: d for d in gitcollect.collect_worktree(self.repo)}
        self.assertEqual(dirty["a.txt"].status, "MM")
        self.assertEqual(dirty["a.txt"].insertions, 2)

    def test_untracked_directory_collapsed_and_noise_dropped(self):
        write(self.repo, "node_modules/pkg/index.js", "noise\n")
        write(self.repo, "assets/img/logo.png", bytes([0, 1, 2]))
        paths = {d.path for d in gitcollect.collect_worktree(self.repo)}
        self.assertIn("assets/", paths)          # 整目录折叠成一条
        self.assertNotIn("node_modules/", paths)

    def test_worktree_collects_changes_but_not_noise(self):
        write(self.repo, "a.txt", "one\ntwo\nthree\n")
        write(self.repo, "new.txt", "hello\n")
        write(self.repo, "node_modules/pkg/index.js", "noise\n")
        dirty = {d.path: d for d in gitcollect.collect_worktree(self.repo)}
        self.assertIn("a.txt", dirty)
        self.assertEqual(dirty["a.txt"].status, "M")
        self.assertEqual(dirty["a.txt"].insertions, 1)
        self.assertIn("new.txt", dirty)
        self.assertEqual(dirty["new.txt"].status, "??")
        self.assertNotIn("node_modules/pkg/index.js", dirty)

    def test_digest_reports_omitted_commits(self):
        commits = [
            gitcollect.Commit(
                hash=f"{i:040x}", author="Me", email="me@example.com",
                committed_at="2026-03-04T10:00:00+08:00", subject=f"c{i}",
                insertions=1, deletions=0,
            )
            for i in range(40)
        ]
        col = gitcollect.Collection(
            period="day", date="2026-03-04", start="2026-03-04T00:00:00",
            end="2026-03-04T23:59:59", start_date="2026-03-04",
            repos=[gitcollect.RepoStat(name="repo", path="/repo", commits=commits)],
        )
        text = gitcollect.digest_markdown(col, max_commits=30)
        self.assertIn("已省略较早的 10 条", text)
        self.assertIn(" c39（", text)
        self.assertNotIn(" c0（", text)

    def test_digest_mentions_uncommitted_work(self):
        write(self.repo, "new.txt", "hello\n")
        col = gitcollect.collect(
            Config(
                source=None,
                author=AuthorCfg(),
                scan=ScanCfg(roots=[self.root], repos=[], max_depth=2),
                report=ReportCfg(data_dir=self.root / "data"),
            ),
            date.today(),
            "day",
        )
        text = gitcollect.digest_markdown(col)
        self.assertIn("未提交改动", text)
        self.assertIn("new.txt", text)

    def test_snapshot_roundtrip(self):
        start, end, _ = gitcollect.period_window(date.today(), "day")
        col = gitcollect.Collection(
            period="day", date=date.today().isoformat(), start=start.isoformat(),
            end=end.isoformat(), start_date=date.today().isoformat(),
            repos=[gitcollect.RepoStat(name="repo", path=str(self.repo), commits=self._collect([]))],
            scanned_repos=1, errors=["warn"],
        )
        restored = gitcollect.collection_from_dict(
            json.loads(json.dumps(col.to_dict(), ensure_ascii=False))
        )
        self.assertEqual(restored.commit_count, col.commit_count)
        self.assertEqual(restored.errors, ["warn"])
        original = {f.path for c in col.repos[0].commits for f in c.files}
        restored_paths = {f.path for c in restored.repos[0].commits for f in c.files}
        self.assertEqual(restored_paths, original)


class IgnoreCommitsTest(unittest.TestCase):
    def test_aoci_and_noise_only_commits_are_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = make_repo(root)
            write(repo, "src/app.py", "x = 1\n")
            _git(repo, author="Me <me@example.com>")                      # 正常提交
            write(repo, "README.md", "docs\n")
            _git(repo, author="Me <me@example.com>")                      # 需要把标题改成 AOCI
            subprocess.run(["git", "-C", str(repo), "commit", "--amend", "-m",
                            "AOCI 收尾：README 条目同步"], check=True, capture_output=True,
                           env=dict(os.environ, GIT_AUTHOR_NAME="Me",
                                    GIT_AUTHOR_EMAIL="me@example.com",
                                    GIT_COMMITTER_NAME="Me",
                                    GIT_COMMITTER_EMAIL="me@example.com"))
            write(repo, "package-lock.json", "{}\n")
            _git(repo, author="Me <me@example.com>")                      # 只动锁文件
            start, end, _ = gitcollect.period_window(date.today(), "day")
            import re as _re
            commits = gitcollect.collect_repo(
                repo, start, end, AuthorCfg([]), [_re.compile(r"^AOCI\b", _re.I)]
            )
            subjects = [c.subject for c in commits]
            self.assertEqual(len(subjects), 1, subjects)
            self.assertNotIn("AOCI", subjects[0])

    def test_aoci_paths_are_noise(self):
        for path in ["aoci.txt", "aoci.code.txt", ".aoci/baseline.json", "docs/aoci.meta.txt"]:
            self.assertTrue(gitcollect.is_noise(path), path)


class NoiseTest(unittest.TestCase):
    def test_noise_paths(self):
        for path in [
            "node_modules/react/index.js",
            "dist/app.js",
            "build/out.bin",
            ".idea/workspace.xml",
            "package-lock.json",
            "src/app.min.js",
            "app/__pycache__/x.pyc",
        ]:
            self.assertTrue(gitcollect.is_noise(path), path)

    def test_real_source_paths_kept(self):
        for path in ["src/app.py", "docs/guide.md", "tests/test_x.py", "scripts/build.sh"]:
            self.assertFalse(gitcollect.is_noise(path), path)


class IdentityFallbackTest(unittest.TestCase):
    def test_repo_identity_filters_other_authors(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = make_repo(root)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "me@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "Me"], check=True)
            write(repo, "a.txt", "x\n")
            _git(repo, author="Me <me@example.com>")
            write(repo, "b.txt", "y\n")
            _git(repo, author="Other <other@example.com>")
            cfg = Config(
                source=None,
                author=AuthorCfg(),  # 未配置作者 -> 回退到仓库身份
                scan=ScanCfg(roots=[root], repos=[], max_depth=2),
                report=ReportCfg(data_dir=root / "data"),
            )
            col = gitcollect.collect(cfg, date.today(), "day")
            self.assertEqual(col.commit_count, 1)
            self.assertEqual(col.errors, [])


class NotesTest(unittest.TestCase):
    def test_open_todo_from_earlier_period_is_included(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = NoteStore(Path(tmp) / "notes.jsonl")
            old_open = store.add("old open", date(2026, 3, 1), "todo")
            old_done = store.add("old done", date(2026, 3, 1), "todo")
            store.set_done(old_done.id)
            today = store.add("today note", date(2026, 3, 4))
            picked = store.between("2026-03-02", "2026-03-04")
            ids = {n.id for n in picked}
            self.assertIn(old_open.id, ids)
            self.assertNotIn(old_done.id, ids)
            self.assertIn(today.id, ids)

    def test_rejects_empty_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = NoteStore(Path(tmp) / "notes.jsonl")
            with self.assertRaises(ValueError):
                store.add("   ", date(2026, 3, 4))


class RenderTest(unittest.TestCase):
    def test_report_contains_all_sections(self):
        commit = gitcollect.Commit(
            hash="a" * 40, author="Me", email="me@example.com",
            committed_at="2026-03-04T10:00:00+08:00", subject="feat: x",
            insertions=2, deletions=1,
            files=[gitcollect.FileChange(path="a.py", insertions=2, deletions=1)],
        )
        col = gitcollect.Collection(
            period="day", date="2026-03-04", start="2026-03-04T00:00:00",
            end="2026-03-04T23:59:59", start_date="2026-03-04",
            repos=[gitcollect.RepoStat(name="repo", path="/repo", commits=[commit])],
            scanned_repos=1,
        )
        text = builder.render_report(col, [], "## 概览\n完成 X。")
        for needle in ("# 日报", "## 概览", "## 提交明细", "## 代码统计", "feat: x", "+2/-1"):
            self.assertIn(needle, text)
        self.assertNotIn("## 进行中（未提交）", text)

    def test_report_separates_uncommitted_work(self):
        col = gitcollect.Collection(
            period="day", date="2026-03-04", start="2026-03-04T00:00:00",
            end="2026-03-04T23:59:59", start_date="2026-03-04",
            repos=[
                gitcollect.RepoStat(
                    name="repo", path="/repo",
                    commits=[],
                    worktree=[gitcollect.DirtyFile(path="src/wip.py", status="M", insertions=3, deletions=1)],
                )
            ],
            scanned_repos=1,
        )
        text = builder.render_report(col, [], None)
        self.assertIn("## 进行中（未提交）", text)
        self.assertIn("src/wip.py", text)
        self.assertIn("修改", text)


class GuideCliTest(unittest.TestCase):
    def test_guide_prints_audience_skeleton(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(["guide", "--audience", "manager"])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("## 概览", text)
        self.assertIn("风险与需要的支持", text)
        self.assertNotIn("## 进行中", text)


class BuildCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = make_repo(self.root)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "me@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "Me"], check=True)
        write(self.repo, "a.txt", "one\n")
        _git(self.repo)
        self.data = self.root / "data"
        self.config = self.root / "config.toml"
        self.config.write_text(
            "[author]\nnames = []\n\n[scan]\n"
            f'roots = ["{self.root.as_posix()}"]\nrepos = []\nmax_depth = 2\n\n'
            f'[report]\ndata_dir = "{self.data.as_posix()}"\n'
            f'reports_dir = "{(self.data / "reports").as_posix()}"\nmax_commits_per_repo = 30\n',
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

    def test_build_refuses_overwrite_without_force(self):
        code, out, _ = self._run("build", "--period", "day")
        self.assertEqual(code, 0)
        self.assertIn("报告:", out)
        with self.assertRaises(SystemExit):
            self._run("build", "--period", "day")

    def test_build_from_snapshot_ignores_new_commits(self):
        code, out, _ = self._run("digest", "--period", "day")
        self.assertEqual(code, 0)
        snapshot = next((self.data / "work").glob("collect-day-*.json"))
        self.assertIn("快照:", out)

        write(self.repo, "b.txt", "second\n")
        _git(self.repo)

        code, out, _ = self._run("build", "--period", "day", "--from", str(snapshot), "--force")
        self.assertEqual(code, 0)
        report = Path(out.strip().split("报告:", 1)[1].strip())
        text = report.read_text(encoding="utf-8")
        self.assertIn("1 commits", text)  # 快照里只有一条提交
        self.assertNotIn("b.txt", text)

    def test_install_skill_renders_self_contained_skill(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with redirect_stdout(out):
                code = cli.main(["install-skill", "--dir", tmp])
            self.assertEqual(code, 0)
            target = Path(tmp) / "self-reporter" / "SKILL.md"
            text = target.read_text(encoding="utf-8")
            self.assertNotIn("{{SELF_REPORTER", text)
            self.assertIn("self-reporter", text)

    def test_skill_invoke_frozen_quotes_path_with_spaces(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "dir with space" / "self-reporter.exe"
            exe.parent.mkdir(parents=True)
            exe.write_text("", encoding="utf-8")
            with mock.patch.object(sys, "frozen", True, create=True), \
                 mock.patch.object(sys, "executable", str(exe)), \
                 mock.patch.object(cli.shutil, "which", return_value="/should/not/use"):
                got = cli._skill_invoke()
            self.assertEqual(got, f'"{exe.resolve().as_posix()}"')

    def test_skill_invoke_frozen_without_spaces_uses_executable_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "self-reporter"
            exe.write_text("", encoding="utf-8")
            with mock.patch.object(sys, "frozen", True, create=True), \
                 mock.patch.object(sys, "executable", str(exe)), \
                 mock.patch.object(cli.shutil, "which", return_value=None):
                got = cli._skill_invoke()
            self.assertEqual(got, exe.resolve().as_posix())

    def test_resource_path_frozen_uses_meipass(self):
        with tempfile.TemporaryDirectory() as tmp:
            meipass = Path(tmp)
            target = meipass / "self_reporter" / "SKILL.md"
            target.parent.mkdir(parents=True)
            target.write_text("skill", encoding="utf-8")
            with mock.patch.object(sys, "frozen", True, create=True), \
                 mock.patch.object(sys, "_MEIPASS", str(meipass), create=True):
                self.assertEqual(config_mod.resource_path("SKILL.md"), target)

    def test_stale_snapshot_produces_warning(self):
        self._run("digest", "--period", "day")
        write(self.repo, "b.txt", "second\n")
        _git(self.repo)
        code, _, err = self._run("build", "--period", "day", "--force")
        self.assertEqual(code, 0)
        self.assertIn("不一致", err)


if __name__ == "__main__":
    unittest.main()
