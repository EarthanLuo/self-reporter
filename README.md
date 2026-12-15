# self-reporter

对照需求清单做项目进度汇报：清单是主体，git 提交只是证据。脚本负责采集、绑定与排版，agent 负责写叙述，最终产出 Markdown 进度报告、一页式简报（可导出 PDF）与纯 git 活动视图。

不调用任何 LLM API —— 模型能力来自运行它的 harness（pi / Claude Code / Codex 等），本仓库只提供 CLI 与操作契约。

## 它解决什么

- 不是"提交流水账"，而是"对照需求说清楚：哪些做完了、现在做到哪、卡在哪、下一步做什么"。
- 需求项与 git 证据通过路径 glob 绑定，报告里的每个判断都能追溯到具体改动。
- 两份产物面向两类读者：`report` 按需求逐条摆证据；`brief` 只留结论、关键进展、风险与下一步，可一键导出 A4 一页 PDF。

## 安装

### 推荐：让 agent 自动安装

把下面这段直接复制粘贴给支持本机命令执行的 agent（pi、Claude Code、Codex 等），它会自动完成下载、配置、安装 skill 和验证：

```text
帮我在这台机器上安装并配置 self-reporter，尽量一次做完，不需要我手动操作。

1. 判断当前系统是 Windows 还是 Linux。
2. 从 https://api.github.com/repos/EarthanLuo/self-reporter/releases/latest 获取最新版本，下载对应产物：
   - Windows：self-reporter.exe
   - Linux：self-reporter
   下载后放到固定目录（确保目录存在）：
   - Windows：%USERPROFILE%\self-reporter\self-reporter.exe
   - Linux：~/.local/bin/self-reporter，并 chmod +x
   如果 GitHub 下载失败，改用 `uv tool install git+https://github.com/EarthanLuo/self-reporter.git`。
3. 用安装后的完整路径运行 `init` 生成默认配置，保留默认报告目录 ~/self-reporter/reports。
4. 用完整路径运行 `install-skill`，把 SKILL.md 安装到 ~/.agents/skills/self-reporter/。
5. 用完整路径运行 `config` 确认配置生效，并确认 ~/.agents/skills/self-reporter/SKILL.md 存在。
6. 最后告诉我可执行文件路径、报告目录路径，以及是否安装成功；然后读取已安装的 SKILL.md 并按其中的流程工作。

注意：不要 clone 源码仓库，不要使用 sudo 或管理员权限，不要修改我的项目仓库或 git 配置。
```

### 手动安装

需要 Python ≥ 3.11、git。PDF 导出使用本机 Edge/Chrome 的无头打印，**没有额外依赖**。

```bash
uv tool install self-reporter        # 装到 PATH（或 pipx install self-reporter）
self-reporter init --reports-dir ~/reports/self-reporter   # 首次使用：指定后续报告目录
self-reporter config                 # 检查报告目录、作者过滤与扫描范围
self-reporter install-skill          # 把 SKILL.md 装到 ~/.agents/skills/self-reporter/
```

从源码安装：

```bash
git clone <this repo> && cd self-reporter
uv sync
uv run self-reporter init --reports-dir <报告目录>
uv run self-reporter install-skill
uv tool install --editable .         # 可选：把 self-reporter 装到 PATH
```

`SKILL.md` 与 `config.toml` 模板随 wheel 打包，`install-skill` 不依赖源码目录；安装后的 skill 使用本机 `self-reporter` 可执行文件路径，不写死仓库位置。

### 预编译可执行文件（Windows / Linux）

不想装 Python 时，从 GitHub Releases 下载对应平台的单文件可执行程序：Windows 取 `self-reporter.exe`，Linux 取 `self-reporter`。Linux 下载后先加执行权限：

```bash
chmod +x self-reporter
```

首次使用先生成配置并指定报告目录（配置写在 `~/.self-reporter/config.toml`；`~` 在 Windows 表示 `C:\Users\你的用户名`，在 Linux 表示 `/home/你的用户名`，默认报告目录 `~/self-reporter/reports` 两个平台都可用）：

```powershell
.\self-reporter.exe init --reports-dir ~/self-reporter/reports
.\self-reporter.exe install-skill
```

```bash
chmod +x self-reporter
./self-reporter init --reports-dir ~/self-reporter/reports
./self-reporter install-skill
```

MCP 配置里 `command` 指向可执行文件的绝对路径。装在 PATH 里时两个平台都写 `self-reporter`；直接下载可执行文件时，Windows 填 `C:/Users/你的用户名/self-reporter/self-reporter.exe`，Linux 填 `/home/你的用户名/self-reporter/self-reporter`：

```json
{
  "mcpServers": {
    "self-reporter": {
      "command": "self-reporter",
      "args": ["mcp"]
    }
  }
}
```

从源码构建可执行文件（PyInstaller 通过 `uv --with` 临时安装，不进入项目依赖）：

```bash
uv run --with pyinstaller python scripts/build_binary.py
```

产物在 `dist/self-reporter.exe`（Windows）或 `dist/self-reporter`（Linux）。

## 快速开始

```bash
# 1) 建清单：从需求文档抽条目（- [ ] 列表 / 编号列表 / "（验收：…）" 都会被识别）
self-reporter plan new demo --title "演示项目" --repos /path/to/repo --from 需求.md
self-reporter plan show demo

# 2) 给需求绑证据路径（相对仓库根的 glob：src/**、src/*.py、*.md）
self-reporter plan set demo R1 --paths "src/**" --status doing --note "接口已通"

# 3) 取证据：每个需求项匹配到的提交与未提交改动
self-reporter status demo --days 14

# 4) 出详细报告（--from 复用上面的证据快照，状态永远取当前清单）
self-reporter report demo --from <快照路径> --summary 摘要.md

# 5) 出一页简报 + PDF
self-reporter guide --kind brief > body.md
self-reporter brief demo --body body.md --pdf
```

清单、笔记、快照默认落在 `~/.self-reporter/`，报告默认落在 `~/self-reporter/reports/`（Windows 和 Linux 都能用）：

```
plans/<清单>.yaml                   需求清单（ID 即顺位，插入自动重编号）
work/collect-*.json                 证据快照
~/self-reporter/reports/<清单>/<日期>-progress.md    详细报告
~/self-reporter/reports/<清单>/<日期>-brief.md      一页简报（同名 .html / .pdf）
```

## 数据与隐私

- 清单、报告、笔记、快照全部只写在本机 `~/.self-reporter/`（可用 `[report] data_dir` 改）；报告输出目录可用 `[report] reports_dir` 单独指定（留空 = `~/self-reporter/reports`）。**不回传任何数据**，也不联网。
- 采集只读 git：`git log`、`git status`、`git diff --numstat`。不写仓库、不切分支、不 stash、不改 git 配置。
- 默认忽略依赖/构建产物/IDE 元数据/锁文件/AOCI 台账文件，以及标题匹配 `[filters].ignore_commits` 的台账提交。
- 导出 PDF 只调用本机浏览器把本地 HTML 打印成文件。
- 仓库里的 `config.toml` 是模板，不含任何个人身份或本机路径；真实配置在 `~/.self-reporter/config.toml`。

## 命令一览

`plan`（需求清单）、`status`（证据）、`report`（详细报告）、`brief`（一页简报）、`export`（md → PDF）、`guide`（摘要骨架）、`digest` / `collect` / `build`（纯 git 活动视图）、`notes`（随手笔记）、`repos` / `config` / `init` / `install-skill`、`mcp`（stdio MCP 服务器）。

细节与写作口径见 [SKILL.md](SKILL.md) 与 [AGENTS.md](AGENTS.md)。

## MCP 服务器

`self-reporter mcp` 以 stdio 传输 newline-delimited JSON-RPC 2.0，把 CLI 子命令暴露成 MCP 工具（`config`、`plan_*`、`status`、`report`、`brief`、`notes_*`、`guide` 等），不引入额外依赖。harness 支持 MCP 时可直接配置：

```json
{
  "mcpServers": {
    "self-reporter": {
      "command": "self-reporter",
      "args": ["mcp"]
    }
  }
}
```

从源码运行时把 `command` 换成 `uv`、`args` 换成 `["run", "self-reporter", "mcp"]` 即可。用 `uv tool install` / pipx 等方式打包安装后的 `self-reporter` 可执行文件同样支持 `self-reporter mcp` 子命令，不需要额外启动 Python 脚本。

## 结构

```
self_reporter/
  plan.py       需求清单模型、导入、顺位编号
  evidence.py   需求项 ↔ 提交/未提交改动的路径绑定
  progress.py   详细报告与证据摘要
  brief.py      一页简报
  export.py     Markdown → HTML → PDF（本机浏览器无头打印）
  gitcollect.py 仓库发现、git 采集、噪音与台账过滤
  builder.py    纯 git 活动报告
  notes.py      随手笔记
  mcp.py        stdio MCP 服务器（复用 CLI）
  cli.py        命令行入口
tests/          73 个 unittest（标准库）
```

## 许可

[MIT](LICENSE)
