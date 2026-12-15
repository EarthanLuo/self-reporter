---
name: self-reporter
description: 对照需求清单做项目进度汇报：维护一份 plan.yaml（需求项/验收标准/状态/证据路径），把 git 提交与未提交改动挂到对应需求项上作为证据，生成"哪些做完了、现在做到哪、卡在哪、下一步"的中文进度报告（Markdown）。当用户说"汇报进度/对照需求说一下做到哪了/这周推进了什么/哪些没做完"，或要基于需求清单回顾项目时使用。采集与渲染由本地 CLI 完成，报告正文由 agent 撰写；不调用 LLM API。
metadata:
  version: "1.2.0"
---

# self-reporter

**需求清单是主体，git 只是证据。**

- 清单（`plan.yaml`）记录：需求项、验收标准、状态（未开始/进行中/已完成/受阻/暂不排期）、路径绑定、进展与问题。
- 脚本负责：把每个需求项和它的提交/未提交改动对应起来、算统计、排版。
- agent 负责：判断状态口径、写"本轮推进/卡点/下一步"的叙述。

下面所有命令都写成 `self-reporter`。若命令不在 PATH，改用：

```bash
{{SELF_REPORTER_INVOKE}} <子命令>
```

> 若运行环境（harness）已经暴露 self-reporter 的 MCP 工具（由 `mcp` 服务器提供，如 `config` / `plan_new` / `plan_show` / `status` / `report` 等），直接调用这些工具即可，语义与下面的 CLI 命令相同，不必再走 shell；未提供 MCP 工具时使用下面的 CLI 命令。

## 核心概念

| 概念 | 含义 |
|---|---|
| 清单（plan） | 一份 `plan.yaml`，对应一个项目或一件事，存在 `~/.self-reporter/plans/` |
| 需求项（item） | `R1/R2…`，**ID 即顺位**（插入/删除后自动重编号），有标题、状态、验收标准、可选的 `paths` 路径 glob |
| 证据 | 窗口内匹配该需求项 `paths` 的提交与未提交文件；**证据只说明"有改动"，不代表"做完了"** |
| 状态 | `todo` 未开始 / `doing` 进行中 / `done` 已完成 / `blocked` 受阻 / `deferred` 暂不排期 |

状态以清单和用户口径为准；git 证据用来支撑"有没有在动"和补漏，不用来自动判定完成。

**暂不排期（`deferred`）的条目默认不汇报**：不进状态总表与分区、不计完成率，只在报告页脚注一句"另有 N 项暂不排期"。需求按编号自然序展示（R2 在 R10 之前，不按插入顺序）。

## 首次使用：先定报告目录

第一次使用（或 `self-reporter config` 显示报告目录为“默认，未指定”）时，先问用户：
“后续生成的进度报告放在哪个目录？”——给两个选项：默认 `~/.self-reporter/reports`，或用户指定的目录（如项目下的 `docs/reports`）。用户选定后写入配置：

```bash
self-reporter init --reports-dir <路径>
self-reporter config        # 确认报告目录已生效
```

用户没有偏好时保持默认，但必须先问过。配置写入后，后续 `report` / `brief` / `build` 都自动输出到该目录，不必再每次指定。

## 首次使用：建清单

用户给出一份需求文档（或口述需求）时：

```bash
self-reporter plan new <名字> --title "<项目名>" --repos <仓库路径...> --from <需求文档.md>
self-reporter plan show <名字>
```

- `--from` 会把文档里的 `- [ ]`/`- [x]`/编号列表抽成需求项，`（验收：…）` 会被拆到验收标准，`R1` 这类前缀会当作 ID。
- 导入后**逐条过一遍**：标题是否可交付、验收标准是否具体、是否该给 `paths` 绑定证据。缺的用：

```bash
self-reporter plan add <名字> "补一条需求" --acceptance "..." --paths "src/**"
self-reporter plan set <名字> R3 --acceptance "验收口径" --paths "tests/test_*.py"
```

- 仓库范围：`plan.repos` 给默认，单个需求项可用 `--repos` 覆盖；`paths` 为空 = 该项不自动关联证据（报告里标"未绑定路径"）。
- `paths` 是相对仓库根的 glob：`src/**`（递归）、`src/*.py`（一层）、`*.md`（任意目录的文件名）。

## 每次汇报：六步

1. **对齐状态**（最重要的一步）

   用户说"X 做完了 / Y 卡住了 / Z 还没开始"时，逐条落到清单：

   ```bash
   self-reporter plan set <名字> R1 --status done --note "双向导出打通"
   self-reporter plan set <名字> R2 --status doing --note "单测有了，缺模糊测试"
   self-reporter plan set <名字> R4 --status blocked --blocker "缺 10k 样本数据"
   ```

   用户没说清的项，直接问一句或沿用上次状态；**不要从提交数量推断"已完成"**。

2. **取证据**

   ```bash
   self-reporter status <名字> --days 14
   ```

   输出每项需求的：状态、验收、进展备注、问题、匹配到的提交/未提交文件，最后给出 `快照: <json 路径>`，以及匹配不上任何需求项的「未归类改动」。

3. **看证据做判断**：某项状态是"已完成"但证据窗口里没有任何改动 → 在摘要里注明依据是用户口径或此前工作；某项有大量改动但状态仍是"未开始" → 提出来让用户确认。未归类改动要判断是漏项还是无关改动。

4. **取摘要骨架**

   ```bash
   self-reporter guide --kind progress --audience team     # team（默认）| manager | self
   ```

   受众按用户口径选：给领导/老板 → `manager`；团队同步 → `team`；自己复盘 → `self`。括号里是提示文字，替换掉；没有内容的段落整段删。

5. **生成报告**

   ```bash
   self-reporter report <名字> --from <快照路径> --summary <摘要文件>
   ```

   `--from` 只复用证据快照，状态永远取当前清单（快照之后再改状态也会生效）。

   报告落到 `~/.self-reporter/reports/<名字>/<日期>-progress.md`，结构是：概览（摘要）→ 状态总表 → 已完成 → 进行中 → 受阻 → 未开始 → 未归类改动 → 证据窗口说明。同一天重复生成加 `--force`。

6. **需要给老板/非技术读者时，出一页简报**

   ```bash
   self-reporter guide --kind brief > /tmp/brief-body.md     # 取骨架
   self-reporter brief <名字> --from <快照路径> --body /tmp/brief-body.md --pdf
   ```

   简报只有四段：结论 / 关键进展 / 风险与卡点 / 下一步，加一张「进度一览」表（事项 / 进度 / 备注，进度用"待交付 / 推进中 / 待启动 / 受阻"（交付由需求方评估，所以"做完了"只写"待交付"）），**不出现提交号、文件路径、模块名与逐条证据**（这些留在进度报告里）。`--pdf` 会用本机 Edge 无头打印成 PDF，同时留下同名 `.html`。

7. **交付**：给报告绝对路径 + 一句话结论（完成几项、卡在哪、下一步）。用户没要求时不要贴全文。

## 写作约束

- 按**需求项**组织叙述，不要按仓库或提交流水账组织。
- 只写清单、证据、用户口述支持的内容；不编造完成度、工期、指标。
- 引证要具体到需求 ID；说"R2 已验收"必须能指出验收标准与证据。
- 不能仅凭未提交改动推断"已完成"；状态以用户口径为准，未提交改动只用来支撑"进行中"。
- 依赖/构建产物/锁文件/AOCI 台账文件已被过滤；标题以 `AOCI` 开头的台账提交、以及只改噪音文件的提交在采集阶段就被忽略。不要拿这些当改动量证据，也不要把它们写进"未归类改动"的疑问里。
- 证据缺失（未绑定路径、窗口内无改动、仓库无 git 身份）要写明，不要用推测填空。
- 完成项只写"代码已完成"，**不写测试完成度**（交付与验收由需求方评估）；完成过程中暴露的问题用 `plan issue` 记下，简报会以"代码已完成；<问题>"的形式带出来，详细报告里显示为「遗留」。
- 简报是**另一种读者**的产物：只写结论、影响、风险与下一步，不复述需求清单、不带技术细节；同一份简报不要塞进进度报告的所有段落。
- 「未归类改动」要区分"还没归类"和"已确认无关"：用户确认过无关的提交用 `plan dismiss <hash>` 记下来，之后不再重复打扰。

## 命令速查

| 命令 | 用途 |
|---|---|
| `plan ls` / `plan show <名字>` | 看清单列表 / 看清单详情 |
| `plan new <名字> [--title] [--repos ...] [--from 文档]` | 建清单（可同时导入需求） |
| `plan import <名字> <文档>` | 追加导入需求条目（跳过重复） |
| `plan add <名字> "标题" [--after ID] [--acceptance] [--paths ...] [--status]` | 加一条需求；ID 按顺位分配，插入点之后的条目顺位 +1（默认插到在排期块末尾） |
| `plan set <名字> <ID> [--status] [--note] [--blocker] [--acceptance] [--paths ...]` | 改状态/进展/问题/验收/路径 |
| `plan issue <名字> <ID> "说明"` | 记一条"完成过程中暴露、但未必阻塞"的问题 |
| `plan dismiss <名字> <hash...>` | 把提交标记为与需求无关，不再列入「未归类改动」 |
| `plan rm <名字> <ID>` | 删除需求 |
| `status <名字> [--days N] [--no-worktree]` | 按需求项汇总证据（agent 读这个） |
| `report <名字> [--from JSON] [--days N] [--summary 文件\|-] [--force] [--stdout]` | 生成进度报告 |
| `guide --kind progress --audience team\|manager\|self` | 进度报告摘要骨架 |
| `guide --kind brief` | 一页简报正文骨架 |
| `brief <名字> [--from JSON] [--body 文件\|-] [--pdf] [--force]` | 一页式进度简报（可同时导出 PDF） |
| `export <markdown> [--out PDF] [--html-only]` | 任意 md → HTML / PDF（Edge 无头打印） |
| `init [--reports-dir <路径>]` | 初始化配置；首次使用用它指定报告存放目录 |
| `repos` / `config` | 检查仓库发现、报告目录与配置 |
| `install-skill` | 把本 SKILL.md 安装到 `~/.agents/skills/self-reporter/` |
| `mcp` | 运行 stdio MCP 服务器（newline-delimited JSON-RPC 2.0），供 harness 直接调用工具 |

辅助（不用于需求汇报）：`digest` / `collect` / `build` 是纯 git 活动视图，按天/周看提交与增删行，适合"今天写了什么代码"这类问题。

## 排错

- **某项证据一直是"未绑定路径"**：给它加 `--paths`，路径用仓库内相对路径 glob。
- **某项证据特别多**：`paths` 绑得太宽（例如 `docs/**` 命中所有文档提交），收窄到具体目录/文件名前缀。
- **未归类改动一大堆**：清单缺条目，或需求的 `paths` 没覆盖到这些模块；如果报告里写"还没有需求项绑定 `paths`"，说明整个清单都没配证据路径，先补 `--paths`。
- **某个仓库没被扫到**：在配置 `[scan].repos` 里显式加路径，或调大 `max_depth`。
- **作者口径**：`[author].names` 有值时只用它过滤；留空时回退到各仓库的有效 git 身份；都没有才收全部作者并给警告。
- **未提交改动只对今天有效**：历史日期的报告里不含工作区状态。
