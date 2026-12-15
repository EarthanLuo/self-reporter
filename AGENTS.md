# self-reporter

对照需求清单做项目进度汇报的工具：需求清单（`plan.yaml`）是主体，git 提交与未提交改动是挂在需求项上的证据。脚本负责采集、绑定与排版，agent 负责状态口径与叙述，最终落盘 Markdown 进度报告。

不调用任何 LLM API —— 模型能力来自运行它的 harness（pi / Claude Code / Codex 等），本仓库只提供 CLI 与操作契约。

## 安装与自检

```bash
cd <仓库目录>
uv sync                        # 依赖：pyyaml（uv 管理）
uv run self-reporter config     # 打印生效配置（全局唯一，与当前所在项目无关）
uv tool install --editable .    # 可选：把 self-reporter 装到 PATH（新增依赖后要 --force 重装）
uv run self-reporter install-skill   # 把 SKILL.md 装到 ~/.agents/skills/self-reporter/
```

自检闭环：

```bash
uv run self-reporter init --reports-dir <报告目录>   # 首次使用先定报告目录
uv run self-reporter plan new demo --title 演示 --repos <你的项目目录> --from <需求文档.md>
uv run self-reporter plan set demo R1 --status done --paths "src/**" --note "已打通"
uv run self-reporter status demo --days 14
uv run self-reporter report demo --from <status 输出的快照> --summary <摘要.md> --force
```

最后一条应打印 `报告: <data_dir>/reports/demo/<日期>-progress.md`，内容含状态总表与按状态分组的需求项。

## 结构

```
tests/                 unittest（标准库）：plan 导入与存储、路径绑定、证据匹配、进度渲染、CLI 全流程、git 采集边界
scripts/               独立可执行文件打包（build_binary.py）、MCP 冒烟测试（smoke_mcp.py）、入口（entrypoint.py）
config.toml            配置模板（init 复制到 ~/.self-reporter/config.toml；运行时不会被当前目录的同名文件覆盖）
SKILL.md               skill 契约：清单、五步汇报流程、写作约束、命令速查
AGENTS.md              本文件：项目级说明
pyproject.toml         uv 项目，入口 self-reporter
self_reporter/
  config.py            配置查找（SELF_REPORTER_CONFIG → ~/.self-reporter/config.toml，全局唯一）+ 数据目录
  plan.py              需求清单模型与存储：Item/Plan/PlanStore、markdown 需求导入
  evidence.py          需求项 ↔ 提交/未提交改动 的路径绑定（按段 glob）+ 未归类改动
  progress.py          进度报告与证据摘要渲染
  brief.py             一页式进度简报渲染（结论/进展/风险/下一步）
  export.py            Markdown → HTML → PDF（自写极简渲染 + Edge/Chrome 无头打印）
  gitcollect.py        仓库发现、git log/numstat、工作区状态、噪音过滤
  builder.py           纯 git 活动报告（digest 之外的辅助视图）
  notes.py             随手笔记与待办（JSONL）
  mcp.py               stdio MCP 服务器：把 CLI 子命令暴露为 MCP 工具（newline-delimited JSON-RPC 2.0）
  cli.py               子命令：init/config/repos/plan/status/report/guide/digest/collect/build/notes/install-skill/mcp
```

数据目录（默认 `~/.self-reporter`）与报告目录（默认 `~/self-reporter/reports`，可用 `reports_dir` 改）：

```
plans/<name>.yaml                 需求清单（可手改，建议用 plan 子命令改）
notes.jsonl                        随手笔记
work/collect-*.json                证据快照
<reports_dir>/<name>/<date>-progress.md  进度报告（主产物，按需求逐条摆证据）
<reports_dir>/<name>/<date>-brief.md    一页式简报（可导出同名 .html / .pdf）
<reports_dir>/<date>-{day,week}.md       纯活动报告（辅助）
```

## 关键约定

- **首次使用先定报告目录**：`SKILL.md` 要求 agent 在首次使用（或 `config` 显示报告目录“默认，未指定”）时先问用户报告放哪，再 `init --reports-dir <路径>` 写入 `[report].reports_dir`；留空则落 `~/self-reporter/reports`（Windows 与 Linux 都可用）。`report`/`brief`/`build` 都读该目录。
- **简报与报告是两种读者**：`brief` 输出结论/关键进展/风险/下一步 + 「进度一览」表（事项 / 进度 / 备注，状态用待交付 / 推进中 / 待启动 / 受阻（交付由需求方评估，"做完了"只写"待交付"）；完成项备注固定为"代码已完成；<暴露的问题>"，不写测试完成度），代码层保证不串入提交号与文件路径；`report` 保留完整证据。PDF 依赖本机 Edge/Chrome 的 `--print-to-pdf`，找不到浏览器时会保留 HTML 并给出提示。
- **`report --from` 只复用证据快照**，状态、验收、备注永远取当前清单；改完状态不必重新采集。
- **清单是主体，证据是辅证**。报告章节顺序固定为：概览 → 状态总表 → 已完成 → 进行中 → 受阻 → 未开始 → 未归类改动。不要退化成按仓库的提交流水账。
- **`deferred`（暂不排期）默认不汇报**：不进展表与分区、不计入完成率，只在页脚注明数量；清单视图里排到末位。参与统计的条目由 `Plan.active_items()` 给出。
- **ID 即顺位**：`Plan.insert()` / `Plan.renumber()` 让 ID 始终是从 R1 起的连续顺位；`plan add --after <ID>` 插入后，其后条目的 ID 一律 +1。`save()` 按展示顺序（在排期在前、暂不排期沉底）落盘。
- **状态由人定调**，agent 用 `plan set` 落地；不从提交数量推断"已完成"。`done` 才写 `done_at`。
- **路径绑定**：`item.paths` 是相对仓库根的 glob，按段匹配（`src/**` 递归、`src/*.py` 一层、`*.md` 文件名）；`item.repos` 覆盖 `plan.repos`，都为空则匹配所有发现的仓库。
- **证据窗口**：`status/report --days N`（默认 14），半开区间 `[start, end)`；未提交改动只在报告日期是今天时采集。
- **未归类改动**：窗口内没有任何需求项 `paths` 命中的提交与未提交文件都会被列出，用来发现漏项，不进"已完成"；如果清单里一项 `paths` 都没有，报告明确写"未做归类"而不是"没有遗漏"。
- **已确认无关**：`plan.dismissed` 记录用户裁决过的提交 hash（前缀匹配），这些提交不再进「未归类改动」，只在页脚报数量；用 `plan dismiss <清单> <hash...>` 写入。
- **噪音过滤**（`gitcollect.NOISE_PATTERNS`）：依赖、构建产物、IDE 元数据、锁文件、AOCI 台账（`aoci*.txt`、`.aoci/**`）不参与绑定与统计。
- **台账提交默认忽略**：标题匹配 `[filters].ignore_commits`（默认 `^AOCI\b`）的提交、以及只改动了噪音文件的提交，在采集阶段就被丢弃，不进证据也不进"未归类改动"；需要改口径就在 `~/.self-reporter/config.toml` 的 `[filters]` 里覆盖。
- **身份过滤**：`[author].names` 支持 `*` 通配；留空时回退到该仓库的有效 git 身份（本地优先于全局），仓库也没有身份才收全部作者并留警告。
- 采集只读：`git log`、`git status --porcelain -z`、`git diff --numstat`；不写仓库、不切分支、不 stash、不改 git 配置。
- 报告是普通 Markdown，可 git 管理；`report` 默认拒绝覆盖，需要 `--force`。

## 扩展点

- **新增数据源**（任务系统、工单、耗时）：在 `self_reporter/` 加 collector，产出可被 `progress.render_progress` 消费的结构，并让 `evidence.gather` 能把记录挂到需求项；CLI 挂子命令；SKILL.md 增加一步。
- **改报告版式**：只动 `progress.py`；`status_digest` 是给 agent 读的视图，与版式解耦。
- **改绑定语义**：`evidence.match_path`（按段匹配）与 `evidence.repo_in_scope`；改完补 `tests/test_plan.py` 的正反例。
- **换交付渠道**（剪贴板、IM webhook）：在 `report` 之后加 `deliver` 子命令，不要改渲染逻辑。

## 修改后的验证

```bash
uv run python -m unittest discover -s tests -t .   # 76 个用例；不要接 | tail，管道会吞掉失败退出码
uv run self-reporter plan show demo                 # 清单可读，条目与状态正确
uv run self-reporter status demo --days 14          # 有证据、有快照路径、无 traceback
set -o pipefail; uv run self-reporter report demo --force --stdout | head -40
uv run self-reporter brief demo --pdf --force   # 一页简报 + PDF，产物同目录 .html/.pdf
```

三项都通过才算改完；报告口径是否合理由人（或 agent 对照 `status`）复核。测试覆盖不到的语义改动，在提交说明里写清楚。
