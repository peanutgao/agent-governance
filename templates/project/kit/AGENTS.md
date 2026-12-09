# __PROJECT_NAME__ — 项目工程规范入口

本文件是 `__PROJECT_NAME__` 对所有开发者与 AI 工具（Antigravity / WorkBuddy / ZCode / Codex / Cursor / Claude Code / Copilot 等）的唯一项目级规则地图。

## 必读顺序（编码前）

第 1 项每次必读（含数据安全、提交授权与归属等红线）；其余按任务相关性读取。

1. 公共工程治理基线：[AI-GOVERNANCE.md](AI-GOVERNANCE.md)（任务分类、分级、需求变更门禁、独立复核、提交归属）
2. 项目总览与术语：[docs/overview.md](docs/overview.md)（产品目标、Non-Goals、多端分工与术语）
3. 跨端共享契约：[docs/contracts/README.md](docs/contracts/README.md)（共享 API / Event / Schema / Design Token 契约）
4. 开源选型与封装地图：[docs/architecture/tech-stack.md](docs/architecture/tech-stack.md)（已批准开源库、封装与公共能力目录——写代码前先检视对应目录复用）
5. 业务规格与 Todo：[docs/specs/README.md](docs/specs/README.md)、[docs/todos/README.md](docs/todos/README.md)、[docs/adr/README.md](docs/adr/README.md)
6. 分层验证配置：[governance.verify.json](governance.verify.json)（V1 同步快检 / V2–V3 异步重构建 profile；启用前需改为真实命令并设 `"configured": true`）
__APPS_ROUTING_SECTION__
## 常用命令（按项目实际填写）

```bash
# 统一验证入口（先配置 governance.verify.json 并将对应 profile 的 configured 设为 true）
bash scripts/governance/verify.sh doctor
bash scripts/governance/verify.sh submit --profile <name> --json

# 构建 / 启动
# <填写项目构建命令>

# 改动快检（V1，每个任务后跑；只查改动文件与受影响测试）
# <填写只查改动文件与受影响测试的命令>

# 全量测试（提交前跑一次）
# <填写项目全量测试命令>

# 全量原生 Lint / 静态检查（提交前跑一次；同步写入 .github/workflows/ai-governance.yml）
# <填写项目原生 Lint / Typecheck 命令，如 eslint / stylelint / checkstyle / swiftlint / detekt>
```

## 不可协商红线

1. **先查复用，禁止绕过封装**：写业务代码前先查 `docs/architecture/tech-stack.md` 指向的 Token、二次封装组件、公共工具与三方库封装目录；有成熟开源库优先选用并登记，不自造重型轮子。
2. **代码规范交给原生 Linter 强制拦截**：Design Token 防硬编码、禁止直引底层 UI/HTTP 库等约束统一配置在项目原生 Linter 并在 CI 执行。
3. **行为变更必同步 Spec**：业务行为新增或变化在方案对齐、验证跑通后、提交/宣称完成前同步更新 `docs/specs/<Module>/`（跨仓公共契约需先锁契约再并行开发；启用 `commit-msg` 门禁的仓库须在同一提交或同一 PR 内带齐 Spec 更新，避免拆分提交时被钩子拦截）。仅 L0、恢复既有 Spec 的 L1 Bug、纯内部重构可用 `Spec-Exempt: <类型> | reason=<原因>` 豁免：写在提交说明里只覆盖该提交自己的改动，写在 PR 正文里覆盖整个 PR（合并后的 push 检查经 GitHub API 读取 PR 正文，不可用时只认提交说明）。`governance.config.json` 的门禁改动从下一个提交起生效。
4. **基建先于业务**：新项目或新模块先搭好最小 Token / 组件 / 三方库封装层并跑通构建与原生 Lint，再写业务功能。
5. **分层验证**：按 `AI-GOVERNANCE.md` §11——V1 改动快检每个任务跑，全量检查提交前跑一次，V2–V3 经 `scripts/governance/verify.sh` 异步；本项目命令见上方「常用命令」。

价值驱动测试、冲突先查证、数据安全与提交归属等公共红线以 `AI-GOVERNANCE.md` 为准；本项目更严的规则直接追加在本节。

## 首次拉取仓库

```bash
bash scripts/governance/install-hooks.sh
```
