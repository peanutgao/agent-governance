---
name: ai-change-flow
description: Detailed change flow for L2 contract/architecture changes, non-obvious or cross-module bugs, requirement changes, independent proposal review, and V2–V3 async verification or shared-worktree locking. Load when a task is classified L2, a bug's root cause is unclear or spans modules, approved behavior must change, a plan hits an independent-review gate, or heavy verification must be queued. Routine L0/L1 work follows the global baseline instead.
---

# 变更与实现详细流程

本 Skill 是 `agent-governance` 针对复杂变更的**按需触发**流程。普通 L0（文案/样式/注释/文档）与 L1（单模块局部实现）**不加载本 Skill**，直接按 `global/AGENTS.md` 执行。

## 路由

| 触发条件 | 读取 `references/full-flow.md` 哪一节 |
| --- | --- |
| **L2 变更**（改公共接口、数据模型、权限、持久化、安全边界或跨模块重构） | `§1–§2` + `§9`（按需查 `§4`、`§8`） |
| **非显然 Bug**（根因不明、间歇性、跨模块或高风险） | `§1` + `§4–§5` |
| **报错跑偏 / 证据存疑 / 前提被推翻** | `§3–§4` |
| **高风险前置复核**（安全/权限/资金/迁移/跨仓契约/新项目根架构） | `§2`「独立方案复核」 |
| **V2–V3 异步重构建 / 共享工作树构建锁 / 测试与库权限 / Git 归属细则** | `§6` / `§7` / `§10` |
| **业务目标或边界不清** | 转用 `grilling` Skill |

完整操作细则在 `references/full-flow.md`，按需用 `grep -n '^## ' references/full-flow.md` 定位小节读取。

## 变更分级

| 级别 | 判定 | 流程 |
| --- | --- | --- |
| L0 文案/样式/注释/文档 | 只改可见文字、类名、注释、说明；不改逻辑、接口、数据、构建配置 | 直接改并同步文案真源 + 适用静态检查；不建决策条目 |
| L1 局部实现 | 单模块行为修正；不改公共接口、数据模型、权限、持久化、编译边界 | 读清局部链路后最小修复 + 相称验证 |
| L2 契约/架构 | 改公共接口、数据模型、权限、持久化、分发、安全边界，或跨模块重构 | 对齐方案 → 命中高风险门禁时先过独立复核 → 实现与相称验证 → 宣称完成前同步 Spec/ADR（跨仓契约先锁契约） |

## 歧义判断与路由

编码前先区分「业务未定」与「技术待查」：

- **业务目标、交互路径、验收或失败行为未定**：暂停实现，走 `grilling`（核心分叉一次 1 问，2–3 个独立小确认可合并一次问，均附推荐项），确认后再落地。
- **技术根因、现有生命周期、刷新链路或埋点边界未明**：自己查代码、文档、复现和日志，不把可查证的技术事实反问用户；非显然根因按需用 `diagnosing-bugs`（UI/客户端无现成 CLI 复现时以代码执行链和日志/实机证据为准，不机械卡死）。
- **方案存在多条可行架构路线**：先在内部比较优劣，仅当路线差异会影响业务行为、页面形态、范围或风险时与用户对齐。

Skill 均为按需流程工具；当前环境缺失时执行等价最小流程，不伪造调用、不阻塞任务。用户回答若与 Spec / 代码 / 复现冲突，先拿证据指出冲突再确认，区分「可核验事实错误」与「明确业务取舍」。

## 工程设计底线

- **先读通再动手**：跨页面或多步业务交互动手前，先读透涉及模块的生命周期、刷新链路与副作用/埋点边界，在 5 行以内理清「入口/页面栈流转 → 状态与数据刷新顺序 → 后续动作与副作用/埋点归属」（需求明确时自核无误即实现，核心结构或时序未定再与用户对齐）；方向被指出根本错误时先退一步重看整条链路，不在旧错设计上局部打补丁。
- **接口干净优先于表面 diff 少**：宁可直接改清楚方法签名和调用方，也不叠加重叠回调或跨层透传 `host`/`presenter`。
- **反过度抽象与过度防御**：不为单一实现或简单分支造 protocol / policy / resolver / coordinator / helper 空壳；已有 UI/框架阻断（如全屏 HUD）时不额外叠布尔防重入锁。
