# agent-governance — 个人多设备 AI 开发约束

个人跨设备共享的全局 AI 开发约束仓库。macOS、Linux 和 Windows 原生的新机入口见 [一键部署](onboarding.md#新设备一键部署)。已经拉取本仓的设备可执行 `bash scripts/gov install`，安装全局 AI 约束和常用 Skills。

项目级约束、架构、Spec、Contract、测试和发布说明由各项目仓库自己维护。本仓库不收集项目代码，也不替项目维护项目级 AI 约束。

## 结构

```text
AGENTS.md                              # 指针文件 → global/AGENTS.md（本仓自身的工作区级入口）
global/
└── AGENTS.md                          # 个人全局通用约束（唯一正文）
onboarding.md                          # 多设备初始化和更新
docs/guides/                           # 跨项目 AI 上下文工程建设方案与存量接入参考指南
templates/project/AI-GOVERNANCE.md     # 项目仓库携带的公共治理快照模板
templates/project/kit/                 # 语言无关的轻量自包含项目治理脚手架模板
skills/                                # 全局 Skills 清单与仓内本机版本
scripts/gov                            # 统一 CLI 入口（install / claude / distribute / skills / check / project / verify / test）
scripts/bootstrap.sh                   # macOS / Linux 新设备远程一键部署入口
scripts/bootstrap.ps1                  # Windows 原生 PowerShell 新设备远程一键部署入口
scripts/check-commit-attribution.sh    # 独立单文件 commit 归属检查器（分发到 ~/.codex/ 与下游项目）
scripts/internal/                      # gov 内部实现模块（分发、Skills、建项、快照同步、verify.py 与门禁）
tests/run-all.sh                       # 全部测试的唯一入口（也可通过 bash scripts/gov test 运行）
VERSION                                # 基线版本号
```

根目录的 `AGENTS.md` 是指向 `global/AGENTS.md` 的**轻量指针文件**（不是软链，也不是第二份正文）。改为指针可避免支持项目级 `AGENTS.md` 的工具把同一份规则按工作区路径和用户级路径重复注入多遍；任何工具在本仓干活时都能通过指针找到真源与校验命令，`tests/distribute.sh` 会守住这个不变量。

## 分发目标

`~/.codex/AGENTS.md` 是全局规则的真源副本。下表标为软链的入口在 macOS/Linux 指向真源，在 Windows 上由分发器写入普通副本。

| 工具 | 本机路径 | 方式 |
|---|---|---|
| Codex | `~/.codex/AGENTS.md` | 内容副本（真源） |
| Codex | `~/.codex/check-commit-attribution.sh` | 内容副本，可复制进项目仓库 |
| Codex | `~/.codex/gov-verify.py` | 内容副本（来自 `scripts/internal/verify.py`，独立可移植验证队列 CLI，新机一键部署后开箱即用） |
| Claude Code | `~/.claude/CLAUDE.md` | 软链 |
| pi | `~/.pi/agent/AGENTS.md` | 软链 |
| opencode | `~/.config/opencode/AGENTS.md` | 软链 |
| DeepSeek Harness | `$DSH_HOME/AGENTS.md`（默认 `~/.dsh/AGENTS.md`） | 软链 |
| commandcode | `~/.commandcode/AGENTS.md` | 软链 |
| omp | `~/.omp/agent/AGENTS.md` | 软链 |
| Zed | `~/.config/zed/AGENTS.md` | 软链 |
| Amp | `~/.config/amp/AGENTS.md` | 软链 |
| Antigravity | `~/.gemini/AGENTS.md` | 软链 |
| GitHub Copilot CLI | `~/.copilot/copilot-instructions.md` | 内容副本（只认这个文件名） |
| WorkBuddy | `~/.workbuddy-ai/rules/agent-governance.md` | 生成文件（带 frontmatter） |
| 虚拟机共享目录入口（可选） | `$AGENT_GOVERNANCE_SHARED_WORK_DIR/CLAUDE.md` | 内容副本，默认不装：仅当 VM 只挂载了宿主机某个工作目录、读不到 `~/.claude` 时设该变量开启；宿主机上它会与 `~/.claude/CLAUDE.md` 重复加载 |

WorkBuddy 需要单独处理：它的用户级规则是 `<configDir>/rules/*.md`，必须带 `alwaysApply` frontmatter 才会全量注入，且正文上限 40000 字符（超限会被静默丢弃，因此分发前先校验长度）。它的工作区级入口是项目根目录的 `AGENTS.md` / `CODEBUDDY.md` / `.codebuddy/CODEBUDDY.md` 以及 `.codebuddy/rules/*.md`。本仓不分发项目级文件，只在**自己**根目录放一个轻量 `AGENTS.md` 指针文件（见上）。

`CLAUDE_CONFIG_DIR`、`PI_CODING_AGENT_DIR`、`XDG_CONFIG_HOME`、`OPENCODE_CONFIG_DIR`、`DSH_HOME` 与 `WORKBUDDY_CONFIG_DIR` 只在指向 `$HOME` 之下时才被采用，避免误写到真实用户目录之外；确需安装到外部目录时设 `AGENT_GOVERNANCE_ALLOW_EXTERNAL_TARGETS=1`。

> 本仓分发个人全局规则和全局 Skills。项目设置、项目 hook、权限、token 和个人 memory 由各项目或本机工具维护。
> `~/.claude/settings.json`、`settings.local.json`、`~/.workbuddy-ai/` 下的 SOUL、IDENTITY、USER、MEMORY 个人文件、`~/.gemini/GEMINI.md`、`~/.gemini/config/rules/*.md` 与 `~/.gemini/config/plugins/*` 和其他本机配置由个人自行维护，分发脚本不碰。Antigravity 通过 `~/.gemini/AGENTS.md` 覆盖 App / CLI / IDE 扩展（无需 frontmatter）；若曾通过迁移插件生成过静态规则副本，需手动清理以避免重复注入。

### 能力边界：这是上下文约束，不是强制门禁

本仓分发的全部是 Markdown 规则、提交归属检查脚本与独立验证队列 CLI。Markdown 进入模型上下文后**不构成无条件阻断**——Claude Code 官方明确说 CLAUDE.md 是上下文而非强制配置，要阻断某个动作得用 `PreToolUse` hook 或 `permissions.deny`。

本仓不接管 `settings.json`，理由是可验证的：

- 回滚按受管路径做**整文件**快照恢复，部分受管会覆盖你分发后手改的内容；
- JSON 里追加带标记的 `permissions` 块会产生重复键，解析器静默保留后者，你原有的 `permissions` 规则会被无声丢弃；
- 本机 `settings.json` 的 `env` 含凭据键，纳入快照意味着把凭据复制进备份目录。

需要硬门禁时请自行在工具配置里接入（Claude Code 的 `PreToolUse` hook、Codex 的 `approval_policy` + `sandbox_mode`、Copilot 的 content exclusion）。本仓提供的是流程与边界约定，不是沙箱。

## Claude 官方最佳实践与历史授权

[Claude 官方最佳实践](https://claude.dev/blog/rethinking-claude-code-best-practices/)建议复查历史宽泛授权。运行 `bash scripts/gov claude` 可只读预览，增加 `--cleanup` 后逐项确认移除。交互式 `install` 完成后也会询问是否检查，默认跳过。清理范围由本仓定义，个人设置不进入分发或回滚快照。项目本地设置、恢复方式与权限隔离见[Claude Code 安全配置指南](docs/guides/claude-code.md)。

## Git 归属的执行点

项目在自身 `commit-msg` 的最后一步接入归属检查器，由 CI 对新增提交再次校验。这样 Git 继续按原有配置选择项目钩子，项目可以在检查前完成提交消息的改写。

- 本仓不修改全局 `core.hooksPath`，也不再分发旧版全局 `git-hooks/`。项目请直接复制 `~/.codex/check-commit-attribution.sh`（或使用脚手架 `bash scripts/gov project init`）接入本地 `commit-msg` 与 CI。
- `--check` 校验本机受管副本与当前工作树的一致性。项目的钩子执行链与 CI 须分别验证。

治理仓在本地把 `core.hooksPath` 指向 `.githooks`，用 `--governance` 模式描述本政策。

## 修改全局约束

1. 修改 `global/`、分发脚本、检查脚本或测试。
2. **bump `VERSION`**（严格递增的 SemVer）。
3. 运行 `bash scripts/gov test`（即 `bash tests/run-all.sh`）验证全量测试（本地无副作用隔离夹具，单窗口可直接执行）；CI 还会核对当前提交的版本与规则树。
4. 提交并推送；其他设备执行 `git pull` 和 `bash scripts/gov install`（或仅规则分发 `bash scripts/gov distribute`）。

## 分发到设备

```bash
bash scripts/gov distribute
bash scripts/gov distribute --check          # 比对当前工作树与已安装副本
bash scripts/gov distribute --list-targets   # 只看目标清单，不安装
```

分发门禁失败时中止，受管副本保持原状：

1. 规则路径无未提交改动；
2. `VERSION` 格式合法并递增，其提交包含规则修改，最终规则树与该提交一致；
3. 本地检查：脚本语法 + 非递归测试套件（`tests/distribute.sh` 自身不参与，避免递归）；
4. 配置了 origin 时，必须能 fetch 并找到跟踪分支或远端默认分支，且本地仓不落后该分支。

安装规则：

- 安装、回滚和校验均预检目标类型、父目录及重复或嵌套路径。受管普通文件拒绝软链，约定为软链的工具入口可以保留链接。若显式允许外部目标，仍须使用无跳转且父目录为普通目录的绝对路径。
- 安装前对全部受管路径 + `.gov-version` 做一次**整组快照**，存于 `~/.codex/.gov-backup/` 下的时间戳目录，默认保留最近 10 份（可用 `AGENT_GOVERNANCE_BACKUP_KEEP` 调整）。
- 内容一致时跳过，不产生冗余快照；不一致时先快照当前状态再覆盖。
- 软链目标若原是普通文件，同样随整组快照保存后再替换为软链。
- `--check` 校验受管副本与 `.gov-version` 是否与当前工作树一致；`--rollback` 要求快照清单与当前全部受管目标完整匹配。

回滚到最近一次分发前的整组状态。若分发中断，确认操作已经退出后再处理遗留锁目录：

```bash
bash scripts/gov distribute --rollback
```

## 全局 Skills

统一安装先分发规则，再以 `bash scripts/gov skills sync --adopt-all` 同步 [Skills 清单](skills/manifest.json)（自动覆盖同名旧 Skill 并保留事务快照以支持回退）。安装条件、同步目标、冲突接管和回退见 [全局 Skills 使用说明](skills/README.md)。如果规则已分发而 Skills 同步失败，解决同步错误后可单独重跑 `bash scripts/gov skills sync --adopt-all`。

### 详细流程作为 Skill，不再单独分发文件

L2 变更、非显然 Bug、需求变更门禁和独立方案复核的完整流程是 `ai-change-flow` Skill，正文在其 `references/full-flow.md`。它随 Skills 清单同步到各工具的 skills 目录，按渐进加载生效：只有任务命中触发条件时才读入，不占用每个会话的常驻上下文。

过去的做法是把 1449 行的流程文件分发到 `~/.codex/`，再在 `AGENTS.md` 里写一句「按需读取」。那依赖模型自觉，既不是机制，也让规则体积失控。改成 Skill 后：

| 情形 | 加载 |
|---|---|
| L2 变更、根因不明的 Bug、需求变更 | `ai-change-flow` Skill |
| 不清楚应该实现什么 | `grilling` Skill |
| 从零建项或重建项目骨架；明确要求设备或存量接入、老项目整理、跨仓治理 | [`ys-project-governance` Skill](skills/local/ys-project-governance/SKILL.md) |
| 定期文档巡检、Spec 保鲜、过期 Todo 归档、豁免热点审计与规则做减法 | [`ys-doc-gardening` Skill](skills/local/ys-doc-gardening/SKILL.md) |
| 生成/改写页面文案把关、组件描述槽位自查或清理存量页面冗余说明 | [`ys-ui-copy-discipline` Skill](skills/local/ys-ui-copy-discipline/SKILL.md) |
| 并发审计项目代码质量，排查行为缺陷与可精简实现，给出分批整改计划 | [`ys-code-audit` Skill](skills/local/ys-code-audit/SKILL.md) |
| L0 / 普通 L1 | 只读 `global/AGENTS.md` |

### 规则长度与路径门禁

工具对用户级规则文件普遍有正文上限，且超限时**静默丢弃**而不是报错——规则看起来装好了、实际不生效。分发前会拦住超限内容（单文件 ≤ 24000 字节且 WorkBuddy 规则 ≤ 40000 字符，见 `bash scripts/gov distribute --list-targets` 末尾输出的当前上限）。`bash scripts/gov check paths` 默认静态校验规则和文档内引用的仓内路径（CI 可直接运行），`--installed` 模式另行检查本机已分发入口是否可达。

## 项目级 AI 约束

每个项目仓库维护自己的项目级 AI 约束，通常放在项目根目录的 `AGENTS.md` 或 `CLAUDE.md`，并与项目自己的 Spec、架构文档和测试说明一起演进。

项目级文件负责项目专属内容，例如技术栈、目录、构建命令、模块边界、业务规则和发布流程；不要把这些内容写进本仓的全局规则。

### 轻量初始化团队级自包含项目治理骨架（语言无关）

新项目需要让不同成员、不同 AI 工具（Antigravity / WorkBuddy / ZCode / Codex / Cursor / Claude Code / Copilot）在**不安装本仓**的前提下遵守同一套规范与 Spec 防遗忘门禁时，运行轻量建项脚手架（不覆盖已有文件）：

```bash
# 1. 初始化单端新项目（支持 --dry-run 预览）
bash scripts/gov project init --target /path/to/new-project --project-name MyProject

# 1b. 初始化多端 Monorepo（顶层共有 docs/overview.md + docs/contracts/ + docs/specs/，各端独立 AGENTS.md / tech-stack / Spec 索引，根 AGENTS.md 自动带多端路由表）
bash scripts/gov project init --target /path/to/test-project --project-name test-project \
  --apps test-project-backend,test-project-client-ios,test-project-admin,test-project-frontend
# 后续给已初始化的多端项目新增子端：
bash scripts/gov project init --target /path/to/test-project --add-app test-project-client-android

# 2. 确认 <project> 是 Git 工作树根目录，再启用本地 commit-msg 钩子（Spec 同步 + Commit 归属）
bash <project>/scripts/governance/install-hooks.sh
```

新项目根和各端的 `CLAUDE.md` 用 `@AGENTS.md` 导入同目录规则。模板的 **Project V1** 在每个 PR 和 push 运行 `bash <project>/scripts/governance/verify.sh check-v1 --repo <project>`。先为所有 V1 配置真实命令、依赖与适合的运行器。缺少 V1、未配置或执行失败都会阻止这项检查通过，`doctor` 只诊断配置与环境。将该作业设为远端必过检查，并通过受控失败验证合并限制。存量项目的入口与 CI 由项目单独接入，快照同步不会覆盖。

追加子端时，同名验证 profile 只有在工作目录和验证层级都匹配时才会沿用。若冲突，命令会在创建文件前停止并指出对应的 profile。

项目门禁按首父历史应用 `specSync` 配置，从配置变更后的下一提交起生效。同一 PR 可以在后续提交补齐 Spec。合并后的推送检查按提交关联已合入目标分支的 PR，正文豁免只覆盖该 PR 引入的改动。

- **高信号极简落盘**：只放全工具通用的 `<project>/AGENTS.md`（+ `<project>/CLAUDE.md` 与 `<project>/.github/copilot-instructions.md` 薄指针）、`<project>/AI-GOVERNANCE.md`、`<project>/governance.verify.json`（验证分层与异步重构建 profile 配置）、`<project>/docs/` 精简骨架（`overview.md`、`contracts/`、`architecture/tech-stack.md`、`specs/` 含源码/测试锚点与验收反例、`todos/` 完结归档至 `archive/`、`adr/`，按需可选 `generated/` 与 `references/`）、`<project>/.github/CODEOWNERS`（保护治理门禁与依赖清单）、`<project>/.github/PULL_REQUEST_TEMPLATE.md`、`<project>/.github/workflows/ai-governance.yml`，以及轻量门禁与验证脚本（`check-spec-sync.py` 支持可选 `moduleMappings` 与 `--audit-exempt`、`check-doc-links.py` 校验文档链接与 Spec 锚点、本仓同源的 `check-commit-attribution.sh` 与自包含 `verify.sh` / `verify.py`）。
- **零自研语言解析器**：Design Token 防硬编码、组件二次封装防绕过由各端成熟原生 Linter（ESLint / Stylelint / Checkstyle / SwiftLint / Detekt 等）承接；`<project>/AI-GOVERNANCE.md` 后续升级统一继续使用下方的 `bash scripts/gov project sync`。从零建项按 `ys-project-governance` 的[六阶段建项流程](skills/local/ys-project-governance/references/new-project-stages.md)执行。

### 同步单文件公共治理快照（既有项目向后兼容）

项目仓库的 `AI-GOVERNANCE.md` 是本仓 `templates/project/AI-GOVERNANCE.md` 的生成物，不是第二份可手改真源。公共规则合入治理仓并发布相应版本后，更新消费项目的快照。向 Git 项目写入前，治理仓 HEAD 必须与本次查询的 origin 默认分支一致，并检查目标快照的 Git 状态。缺少 origin、查询失败或只有本地跟踪引用时拒绝写入，`--check` 可离线运行；非 Git 项目没有版本兜底，只覆盖自洽的脚本产物，手写或改过的快照拒绝覆盖。

```bash
# 1. 在治理仓发布已通过检查的新版本
# 2. 从模板重新生成目标项目快照（可用 --root 或环境变量 PROJECT_GOVERNANCE_ROOT）
bash scripts/gov project sync --root /path/to/workspace
# 3. 只校验不写入
bash scripts/gov project sync --check --root /path/to/workspace
```

通过 `--root` 或 `PROJECT_GOVERNANCE_ROOT` 指定目标项目根目录；未传 `--repos`（或 `PROJECT_GOVERNANCE_REPOS`）时，自动发现根目录下含 `.git`、`AI-GOVERNANCE.md`、`AGENTS.md` 或 `CLAUDE.md` 的子目录。生成器不会触碰各仓 `AGENTS.md`、specs、业务代码或 Git 历史。

项目交付物和 Git/协作记录不得披露 AI 参与、模型、供应商、Agent、Bot、生成归属或类似自动化身份信息；历史提交不重写。治理仓规则源可以使用必要的治理术语来定义这条约束。

要让项目仓库获得同等的 commit 归属检查，把检查器复制进项目，接上 `commit-msg` hook 与 CI；本仓不替项目安装 hook：

```bash
cp ~/.codex/check-commit-attribution.sh <project>/scripts/
# 项目 commit-msg 的最后一步，在项目改写消息后执行
exec bash "$repo_root/scripts/check-commit-attribution.sh" --message "$1"
```

治理仓自身描述这条政策的提交用 `--governance` 模式（只查 trailer 与身份，跳过 message 披露短语）。

## 可移植异步验证（`gov verify`）

为解决 AI 编码轮次被分钟级重构建/全量集成阻塞，同时不破坏本机增量缓存、不强迫自动提交、不装开机常驻代理，本仓提供跨平台零外部依赖的统一验证入口（源文件 `scripts/internal/verify.py`，随 `bootstrap.sh` / `bootstrap.ps1` 分发至 `~/.codex/gov-verify.py`，并在项目脚手架中内置自包含副本）：

```bash
# 治理仓入口
bash scripts/gov verify <submit|check-v1|status|logs|cancel|wait|list|doctor> [选项]

# 任意已部署设备全局入口（macOS / Linux / Windows 通用）
python3 ~/.codex/gov-verify.py <submit|check-v1|status|logs|cancel|wait|list|doctor> [选项]

# 项目自包含入口（团队成员无需安装本仓）
bash <project>/scripts/governance/verify.sh <submit|check-v1|status|logs|cancel|wait|list|doctor> [选项]
```

在项目根目录的 `governance.verify.json` 写入实际验证命令，将对应 profile 设为 `configured: true`。`tier: V1` 仅支持同步执行且最多 60 秒。非即时 V2–V3 可异步提交，拿到 `job_id` 后即可结束本轮。修复编译错误、依赖构建产物或用户要求即时验证时，同步运行对应检查。

### 给既有项目接入或更新验证器

从治理仓运行，预览后执行实际接入。已有配置、启动器和工作流由项目保留。

```bash
bash scripts/gov project verify --target /path/to/project --dry-run
bash scripts/gov project verify --target /path/to/project
```

已有 `verify.py` 与本仓不同且确需更新时，加 `--replace-verifier`。接入后执行 `bash <project>/scripts/governance/verify.sh doctor --repo <project>` 校验配置。

### 选择异步后端

- **`local-slot`** 为本机异步验证生成源码快照。队列由内核文件锁串行执行，清空即退出。正常任务复用槽位和增量缓存，发生 worker 中断、强制取消或超时后改用新的槽位路径。状态位于 `~/.local/state/agent-governance/verify`，本机结果标记为 `local_dev`。重复提交只合并排队或运行任务，已结束的任务会重新执行。
- **`ci-dispatch`** 需要项目先配置实际远端作业，再切换执行后端。使用 GitHub Actions 时，启用 `workflow_dispatch` 并按 `profile` 运行真实检查，配置明确的远端仓库及 workflow，使用能从 `gh workflow run` 返回本次运行链接的 `gh` 版本。验证器按确切运行标识核对结果。缺少运行链接时派发结果不确定，先核查远端运行再决定是否重试。通用 `command` provider 应返回确切的 `run_id`，由项目保障该运行确实验证对应提交和 profile。

执行边界和兼容行为见[验证执行与证据](docs/specs/verify/execution.md)。

## 设备更新

新设备或已有设备都执行：

```bash
cd agent-governance
git pull --ff-only
bash scripts/gov install
```

首次使用见 [`onboarding.md`](onboarding.md)。跨项目与多仓库上下文工程化设计参考见 [`docs/guides/大型软件项目_AI_Agent_上下文工程化建设方案_v2.0.md`](docs/guides/大型软件项目_AI_Agent_上下文工程化建设方案_v2.0.md) 与 [`docs/guides/AI_Agent_多项目上下文工程实施方案.md`](docs/guides/AI_Agent_多项目上下文工程实施方案.md)（仅作按需阅读参考，不注入全局规则上下文）；规则、脚本和检查的当前行为以代码、测试和提交历史为准。
