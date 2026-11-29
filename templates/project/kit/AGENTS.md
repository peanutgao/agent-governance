# __PROJECT_NAME__ — 项目工程规范入口

本文件是 `__PROJECT_NAME__` 对所有开发者与 AI 工具（Antigravity / WorkBuddy / ZCode / Codex / Cursor / Claude Code / Copilot 等）的唯一项目级规则地图。

## 必读顺序（编码前）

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

# 测试
# <填写项目测试命令>

# 原生 Lint / 静态检查（同步写入 .github/workflows/ai-governance.yml）
# <填写项目原生 Lint / Typecheck 命令，如 eslint / stylelint / checkstyle / swiftlint / detekt>
```

## 不可协商红线

1. **先查复用，禁止绕过封装**：写业务代码前先查 `docs/architecture/tech-stack.md` 指向的 Token、二次封装组件、公共工具与三方库封装目录；有成熟开源库优先选用并登记，不自造重型轮子。
2. **代码规范交给原生 Linter 强制拦截**：Design Token 防硬编码、禁止直引底层 UI/HTTP 库等约束统一配置在项目原生 Linter 并在 CI 执行。
3. **先文档后实现，改需求必更 Spec**：新需求调研定案后先落 `docs/specs/<Module>/` 与 `docs/todos/<task>.md`；改需求前先更 Spec。仅 L0、恢复既有 Spec 的 L1 Bug、纯内部重构可在 commit 或 PR 中用 `Spec-Exempt: <类型> | reason=<原因>` 豁免。
4. **基建先于业务**：新项目或新模块先搭好最小 Token / 组件 / 三方库封装层并跑通构建与原生 Lint，再写业务功能。
5. **分层验证与 V1 同步红线**：V1 本机快检（≤60s：原生 Lint / Typecheck / 针对性单测）强制当前轮次同步跑通，即使未接异步队列或远端 CI 也绝不跳过；编译报错修复默认不走异步（先本机同步收口最小可编译单元）；V2–V3 重型全量构建与打包默认经 `scripts/governance/verify.sh` 异步移交，不阻塞对话与并发构建。
6. **价值驱动测试**：优先复用并补充保护真实业务契约与回归边界的行为测试，禁止为凑覆盖率刷无意义断言，禁止静默弱化或删除核心验收断言。
7. **冲突先查证再动手**：遇到代码、Spec 与测试三方不一致时，先查 `git log` / 历史 PR / ADR 厘清演进脉络与真实意图，禁止盲目回退既有代码或擅自重写 Spec。

## 首次拉取仓库

```bash
bash scripts/governance/install-hooks.sh
```
