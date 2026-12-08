---
name: ai-change-flow
description: Detailed change-and-implementation flow for L2 contract/architecture changes, non-obvious bugs, requirement changes, and independent proposal review. Load when a task is classified L2, when a bug's root cause is unclear or spans modules, when a requirement change needs approval, or when a plan needs an independent reviewer. Do not load for routine L0/L1 work.
---

# 变更与实现详细流程

本 Skill 是 `agent-governance` 针对复杂变更的**按需触发**流程。普通 L0（文案/样式/注释/文档）与 L1（单模块局部实现）**不加载本 Skill**，直接按 `global/AGENTS.md` 执行。

## 何时加载

| 触发条件 | 读取范围 |
|---|---|
| **L2 变更**（改公共接口、数据模型、权限、持久化、安全边界或跨模块重构） | 本文 + 按需 grep `references/full-flow.md` |
| **非显然 Bug**（根因不明、间歇性、跨模块或高风险） | `references/full-flow.md` §5–§6 |
| **需求变更**（已批准业务行为要改） | `references/full-flow.md` §10 Requirement Change Gate |
| **高风险前置复核**（命中下方复核条件） | 下方「独立方案复核」一节 |
| **业务目标/边界不清** | 转用 `grilling` Skill |

完整参考正文在 `references/full-flow.md`，按需用 `grep -n '^## '` 定位小节读取，不要整篇读入。

## 变更分级

| 级别 | 判定 | 流程 |
| --- | --- | --- |
| L0 文案/样式/注释/文档 | 只改可见文字、类名、注释、说明；不改逻辑、接口、数据、构建配置 | 直接改 + 适用静态检查；不建决策条目 |
| L1 局部实现 | 单模块行为修正；不改公共接口、数据模型、权限、持久化、编译边界 | 读清局部链路后最小修复 + 针对性验证 |
| L2 契约/架构 | 改公共接口、数据模型、权限、持久化、安全边界，或跨模块重构 | 澄清/同步 Spec/ADR → 方案对齐 → 实现 → 相称验证 |

## 歧义判断与路由

编码前先区分「业务未定」与「技术待查」：

- **业务目标、交互路径、验收或失败行为未定**：暂停实现，走 `grilling`（一次问最关键的 1 个问题，附推荐项），确认后再落地。
- **技术根因、现有生命周期、刷新链路或埋点边界未明**：自己查代码、文档、复现和日志，不要把可查证的技术事实反问用户；非显然根因按需用 `diagnosing-bugs`。
- **方案存在多个可行架构路线**：先在内部比较优劣，仅当路线差异会影响业务行为、页面形态、范围或风险时与用户对齐。

| 不确定内容 | 使用流程 |
|---|---|
| 不清楚做什么、验收条件或边界 | `grilling` |
| 预期明确但复杂/间歇/跨模块技术根因不明 | `diagnosing-bugs` 或等价深度诊断 |
| 需权衡多套架构路线或拆解大型多阶段重构 | `superpowers`（可选） |
| 目标、路线与范围明确 | 直接实现 |

Skill 均为按需流程工具；当前环境缺失时执行等价最小流程，不伪造调用、不阻塞任务。用户回答若与 Spec / 代码 / 复现冲突，先拿证据指出冲突再确认，区分「可核验事实错误」与「明确业务取舍」。

## 工程设计底线

- **先读通再动手**：改跨页面或复杂交互前，先把受影响的生命周期、刷新链路、数据流与埋点边界读透，再选最简单的根本方案。
- **接口干净优先于表面 diff 少**：宁可直接整理清楚方法签名和调用方，也不为了保旧签名叠加重叠回调或跨层透传 `host`/`presenter`。
- **反过度抽象与过度防御**：不为单一实现造 protocol / policy / resolver / config 空壳；已有 UI 或框架阻断（如全屏 HUD）时不额外叠布尔防重入锁。

## 独立方案复核（仅高风险/不可逆项）

仅当改动命中下列**高返工/不可逆**条件之一时，才在实现前做独立方案复核：

- 新项目的根基础架构；
- 实质改变安全、权限、信任边界、持久化模型、数据迁移或真实资金/交易逻辑；
- 跨仓库公共 API / Event / Data Contract 变更；
- 项目规则自身另有明确前置复核要求。

普通 L2 改动（如常规功能开发、普通跨模块重构、内部组件替换）**不需要**编码前阻塞复核，也不强制额外派发对抗性 diff reviewer。

需要复核时：优先由未参与起草的独立子 Agent（无子 Agent 时由独立会话或人）评审，**减法审查优先**——先问「有没有更简单的根本方案、哪些抽象/状态/参数/防御可以删掉」，再核对需求契合度与真实失败场景，严禁为了凑反例硬加防御代码。主 Agent 独立核验结论不盲从，循环上限 **2 轮**，未收敛则列分歧交用户裁决。

## 其余章节索引

Impact Analysis（§12）、知识更新与 Spec/ADR 目录约定（§13–§13.1）、实施计划（§15）、最小改动与主目标锁定（§16–§16.2）、测试与自查（§17–§20）、提交归属（§21.1）见 `references/full-flow.md`，按需局部查阅。
