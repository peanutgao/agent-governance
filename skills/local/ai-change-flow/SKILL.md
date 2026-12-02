---
name: ai-change-flow
description: Detailed change flow for L2 contract/architecture changes, non-obvious or cross-module bugs, requirement changes, independent proposal review, and V2–V3 async verification or shared-worktree locking. Load when a task is classified L2, a bug's root cause is unclear or spans modules, approved behavior must change, a plan hits an independent-review gate, or heavy verification must be queued. Routine L0/L1 work follows the global baseline instead.
---

# 变更与实现详细流程

全局基线（常驻）负责分级、动手前三行、提问格式与红线；本 Skill 负责 L2 及高风险任务的完整流程。正文在 `references/full-flow.md`，用 `grep -n '^## ' references/full-flow.md` 定位后只读所需章节。

## 加载后先做

1. **分类**：按 full-flow §3 判断 A–I 类型，不默认是代码 Bug。
2. **定真源**：回答 `What defines correctness for this task?`（§1）；找不到权威来源时记 `Truth Source = undefined` 并进入澄清。
3. **过门禁**：按 §4 区分业务问题（停下澄清）与工程问题（自行查证）。
4. **按下表读对应章节**，完成后按 §17 收尾。

## 路由

| 情形 | 读 full-flow |
| --- | --- |
| 新需求（含新项目、大重构的前期规划） | §6 → §10 → §11 → §12 → §13 |
| Bug 根因不明，或非显然、间歇性、跨模块、高风险 | §7.2–§7.3；技术根因复杂时配合 `diagnosing-bugs` |
| 已批准行为要改（Requirement Change / Incorrect Requirement） | §8.1、§9 |
| Spec 未定义相关行为 | §8.2 |
| 现有架构无法正确实现已批准需求 | §8.3 |
| 方案命中或可能命中独立方案复核 | §11 |
| 需要提问澄清或核验用户回答 | §5（格式见全局基线「澄清」或 `grilling`） |
| 构建/测试失败需要归因，或范围开始扩大 | §14 |
| 结论依赖版本、API、配置等可变事实 | §15 |
| V2–V3 异步重构建、多窗口共享工作树验证锁 | §16.1–§16.2 |
| 宣称完成前的复核、完成定义与汇报格式 | §17、§18 |
| 提交归属检查细则 | §19 |

## 主流程速览

```text
INTAKE → CONTEXT(§2) → 定真源(§1) → 分类(§3) → 不确定性门禁(§4/§5)
  ├─ 符合快速路径(§7.1) → 根因 → 最小修复 → 针对性验证 → 局部对抗性复核 → DONE
  └─ 完整流程 → Impact Analysis(§10) → 变更门禁与独立复核(§9/§11)
       → 更新 Spec/ADR/Contract(§12) → Plan(§13) → 实现(§14/§15)
       → 验证(§16) → 对抗性复核与 Reconciliation(§17) → 汇报(§18) → DONE
```

Skill 是流程工具：环境缺少路由中提到的 Skill 时，执行等价的最小流程并说明；关键业务决定未确认时，不因流程工具缺失而继续猜测实现。
