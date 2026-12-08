---
name: superpowers
description: "Opt-in structured planning and execution workflow for new projects, major refactors, or complex L2 changes: brainstorming, design validation, implementation planning, and verification. Load on demand for substantial upfront planning; do not force onto routine L0/L1 tasks."
---

# Superpowers

按需使用的结构化规划与实施流程，配合 `global/AGENTS.md` 与 `ai-change-flow` 用于从零建项或大型跨模块重构。

> 本 Skill 是**可选流程工具**，不是固定前置步骤：
> - L0 文案/文档修改与普通 L1 局部实现直接按 `global/AGENTS.md` 执行，不套用本流程；
> - 本 Skill 不得覆盖 `global/AGENTS.md` 的安全、授权与 Git 归属底线（**严禁自动 `git commit`**，不为简单任务额外新建冗余文档）；
> - 本 Skill 不替代「实现前的独立方案复核」，命中前置复核门禁时仍须先通过独立复核。

## 适用场景

- 从零搭建新项目；
- 跨模块重构或实质改写架构；
- 目标明确但存在多个可行架构方案、需要分阶段拆解与验收的 L2 复杂任务。

## 核心阶段（按任务需要裁剪）

### 1. Brainstorming（需求澄清与方案探索）
- 业务目标、边界或验收条件不清时，先按 `grilling` 澄清（核心分叉一次 1 问，独立小项可合并 2–3 条），禁止猜测落地；
- 需求明确后，搜索仓库已有组件、服务和约定，列出 2–3 个候选方案及取舍，推荐最简可行方案；
- 跨仓公共契约需先锁契约再并行开发；其余业务 Spec 待设计验证和代码跑通后在收尾同步，避免草稿锁死设计。

### 2. Design Validation（设计确认与独立复核）
- 将关键架构决定拆成易评审的小块（边界、数据流、失败路径、兼容与迁移影响），与用户对齐；
- 命中 `global/AGENTS.md` / `ai-change-flow` 高风险独立方案复核条件时，由独立 reviewer 减法优先复核通过后再进入实现；
- 需要长期保留的架构或契约决策写入项目约定的 `docs/adr/<Module>/`。

### 3. Implementation Planning（可执行任务拆解）
- 将已确认设计拆为顺序清晰、可独立验证的 todo，落到项目已有计划文件或既有文档结构下（不强制在根目录散落 `design.md`/`plan.md`）；
- 每个任务写明：目标、精确文件/模块范围、依赖、具体验证命令与预期信号；
- 坚持 YAGNI 与最小连贯改动，不夹带无关重构或推测性抽象。

### 4. Implementation & Testing（实现与相称验证）
- 存在合适测试接缝时优先采用测试驱动（先写失败测试，再做最小实现，最后重构）；没有合适测试接缝时不强行造无价值桩测试，改用可观测的针对性验证；
- 严格遵守「只改范围内文件、不吞错掩盖根因、验证先局部后整体」；
- 绝不在未经用户明确授权时执行 `git commit` 或全量破坏性操作。

### 5. Parallel Subagents（独立子任务优先并发）
- 宿主支持子 Agent 且存在多个独立子项时优先并发：只读调研/排查/审查自动并发；独立写入任务在需求明确、无顺序依赖且满足文件分区或 git worktree 隔离时优先并发（无需每次单独审批拆分），严禁多 Agent 并发写同一组文件；
- 写入子 Agent 交付前各自自验，合并后必须由主会话统一审查集成点并做跨模块集成验证。

### 6. Review & Handoff（减法自查与收尾）
- 宣称完成前通读 diff 做减法优先自查（有没有更简单的根本方案、可删掉的多余抽象/状态/防御、真实边界与验证证据），并将最终确认的业务行为同步到项目约定的 Spec（`docs/specs/<Module>/` 或既有仓 `specs/<Module>/`）与索引，必要时跑 `code-review` 双轴审查；
- 保留工作区改动，汇报 `git status` / 关键 diff 摘要、实际执行的验证结果和剩余风险，由用户决定后续提交或合并。

## 参考资料

- 阶段模板与检查清单见 `references/workflow.md`；
- 设计、测试与代码质量准则见 `references/best_practices.md`。按需读取，不必整篇加载。
