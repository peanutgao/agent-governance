---
name: ys-doc-gardening
description: Audit and maintain repository specs, docs, todos, and rules against actual code drift (doc gardening): broken links and anchors, stale specs, unarchived completed todos, high-frequency Spec-Exempt hotspots, and recurring rules ready to promote into native linters. 涵盖文档巡检、Spec 保鲜、过期 Todo 归档、豁免热点审计与规则做减法。
---

# 文档与知识库巡检（Doc Gardening）

对抗仓库知识腐化（Context Rot）的按需巡检流程。建议每 1–2 周或里程碑收尾执行一次；**默认先只读产出巡检报告与最小改动清单，改写已批准 Spec 或删改项目规则前须经负责人确认**。

## 1. 确定巡检范围

1. 确认当前仓库根目录、分支与未提交状态（不覆盖工作区已有改动）。
2. 读取根 `AGENTS.md`、`governance.config.json`（如有）及文档索引（`docs/specs/README.md`、`docs/todos/README.md`、`docs/contracts/README.md`、`docs/architecture/tech-stack.md`）；多端 Monorepo 同时覆盖各 `<app>/docs/`。
3. 存量仓若沿用 `specs/`、`plans/` 等目录，按实际目录巡检，不强行搬迁。

## 2. 按范围巡检

### A. 文档链接与 Spec 锚点可达性
- 业务项目运行：`python3 <project>/scripts/governance/check-doc-links.py --root .`（Windows 可用 `python`；该脚本基于当前工作树校验相对链接与 Spec 锚点，默认跳过 `archive/`、`docs/generated/`、`docs/references/`）。
- 治理仓自身运行：`bash scripts/gov check paths`（校验规则内仓内路径、文档相对链接与锚点，自动跳过 `archive/`）。
- 列出所有失效的 Markdown 相对链接以及失效的 `Code-Anchors` / `Test-Anchors` / `Related Spec`。

### B. Spec 漂移与测试锚点核对
- 遍历活跃 Spec（状态为 `active` / `draft` / `observed`），逐项对照：
  - 用 `git log` 比较该 Spec 最近一次提交与其 `Code-Anchors` 指向源码的近期变更，判断源码是否发生实质行为变化而 Spec 长期未更新；
  - 核对 `Test-Anchors` 指向的测试是否仍存在并覆盖 Spec 中的核心反例，以及 `docs/specs/README.md` 索引状态是否与正文一致。
- **冲突调查铁律**：发现源码与 Spec 不一致时，查 `git log`、PR 与批准记录分辨「文档过期 / 实现缺陷 / 并行未合入」；**严禁未经确认静默改写已批准 Spec 或按旧 Spec 回退近期已合入代码**。无法立即定案的条目建议标为 `stale` 并列出证据。

### C. Todo 生命周期归档
- 检查 `docs/todos/`（不含 `archive/`），定位以下两类堆积项：
  - 所有项均已勾选（或标注 `(deferred: ...)`）且对应变更已合入的 Todo → 建议状态改为 `archived` 并移入 `docs/todos/archive/`，从 `docs/todos/README.md` 活跃表移除；
  - 长期无进展、已被取代或停留在 `ready-to-close` 未收尾的 Todo → 标出待负责人决定继续或废弃。

### D. `Spec-Exempt` 豁免热点与真源盲区
- 业务项目运行：`python3 <project>/scripts/governance/check-spec-sync.py --root . --audit-exempt`（Windows 可用 `python`，支持 `--limit N` 与 `--json`；注意仅统计 Git commit message 中的豁免，不含 PR 正文豁免）。
- 重点识别：连续多次走 `Spec-Exempt` 却无对应 Spec 覆盖的高变动源码目录——判断是「缺少 Spec 真源」「缺少 `governance.config.json` 的 `specSync.moduleMappings` 绑定」还是「该目录本属非业务脚手架应加入 `ignoreGlobs`」。

### E. 规则做减法与派生区治理
- **把高频偏移下沉为原生 Linter**：检查近期 Review 或 `AGENTS.md` 中反复出现的约束，凡能由 ESLint / Stylelint / ArchUnit / SwiftLint / Detekt / `knip` / `periphery` / `jscpd` 机械拦截的，提议新增一条 Linter 规则并删除 Markdown 里的重复叮嘱。
- **剥离易漂移结构事实**：检查 Spec 中是否手抄了大段 DB Schema、路由表、权限矩阵或错误码全表；若是，建议改为构建/脚本导出至 `docs/generated/`，Spec 只留业务意图、不变量与验收反例。
- **控制入口体积**：确认根 `AGENTS.md` 仍保持精简地图形态，未膨胀成项目百科。

### F. 模型或工具升级后的指令有效性
- 检查常驻规则是否保留了无法从代码推断的事实或偏好，旧的纠错指令是否仍有可复现的失败场景。重复流程下沉到按需 Skill，可机械验证的规则先落实自动检查再删减。保留授权、安全和业务决策边界。
- 使用 Claude Code 时可用 `/doctor prompt-audit` 做只读复查，配合 `/memory` 与 `/context` 核对实际加载。审计建议单独列出，未获授权不修改个人配置。

## 3. 输出巡检报告与落地边界

输出一份精简、带真实路径与命令证据的巡检报告，按相关项列明：

1. **失效链接与锚点**（可直接修复项）
2. **疑似漂移的 Spec 与测试锚点缺口**（附源码提交证据，待确认更新或标 `stale`）
3. **待归档 / 过期 Todo**（建议移入 `archive/` 清单）
4. **豁免热点与 `moduleMappings` 建议**
5. **可下沉原生 Linter / 可删减的规则与可迁至 `docs/generated/` 的内容**

6. **升级后需复核的过时指令及依据**

仅在用户确认拟执行范围后落盘修改；修改完成后复跑文档链接检查与受影响校验并贴真实输出。
