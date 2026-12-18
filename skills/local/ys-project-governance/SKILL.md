---
name: ys-project-governance
description: Use when creating a new project from scratch, setting up a new repository, or rebuilding its project skeleton. Also use when explicitly asked to onboard an AI development device, adopt governance in an existing repository, organize a legacy project, or coordinate cross-repository development. 涵盖新项目建项、新设备、存量接入、老项目整理和跨仓协作。
---

# 项目治理

统一规则的来源、验证标准和交接记录。个人设备使用治理仓的受管规则和 Skills。团队从项目仓的入口、随仓规则与 CI 获取共同约束。产品入口指向各仓、负责人和共享 Spec、Contract。各工具和操作系统按实际加载与运行情况验收。

## 先确定范围

1. 确认请求属于哪种场景、允许读写的范围、当前设备或仓库位置。涉及产品目录时分别确认各 Git 根、分支、未提交改动和不可访问的仓库；保留用户已有改动。
2. 从当前项目规则、已批准 Spec、契约及可运行验证找出正确性依据。发现冲突时查历史、PR 和批准记录，意图未明则登记待裁决。
3. 复用现有脚本和流程。缺少个人 Skill 时，从仓内规则和说明继续完成可做的检查；商业交付要求附证据。日常文案或局部修复按项目现有的 L0/L1 路径。

## 按场景执行

- **新设备或更换工具**：使用治理仓 `onboarding.md` 的相应平台入口，核对实际设备与可信版本。有既有安装时先用 `bash scripts/gov skills plan` 查看冲突和目标路径。一键安装会接管清单中**全部**同名冲突；只批准接管指定冲突时，用 `bash scripts/gov skills sync --adopt TOOL:SKILL` 指定冲突项，并核对本次同步计划中的其他安装或更新。分发后分别用 `bash scripts/gov distribute --check` 和 `bash scripts/gov skills status` 核对落盘。对实际使用的客户端开新会话，验证来源、同名遮蔽及一条项目专属规则。
- **新建项目或重建项目骨架**：先按[项目目录](references/project-layouts.md)确认所有权、权限和发布形态，再执行[六阶段建项](references/new-project-stages.md)。用治理仓 `bash scripts/gov project init --dry-run --target <目录>` 预览。Monorepo 子端用 `--apps`；独立仓按仓接入。首期功能开发须等独立方案复核和首条端到端链路验收通过，远端门禁以托管平台实际启用状态和运行结果为准。
- **存量接入或升级**：按[存量接入与规则加载验收](references/existing-repo-onboarding.md)盘点现有入口、钩子、CI、Spec 和命令。用治理仓 `bash scripts/gov project sync --check --root <工作区> --repos <仓名列表>` 对目标仓检查公共快照。先核对钩子链、Git 暂存区和远端门禁状态，再按授权增量接入。团队验证要覆盖只克隆业务仓的用法。
- **老项目整理**：先读[整理和运行验收](references/legacy-project-cleanup.md)。交付现状树、目标树、迁移清单和验证证据。完整整理的最终门槛是**从整理后的版本启动，并走通受影响的关键业务流程**。涉及交付产物时实际运行本次产物。所需证据缺失时标为未验证，整体保持待验收。
- **跨仓协作**：读[跨仓交接记录](references/cross-repo-handoff.md)，明确任务负责人、各仓写入范围、契约所有者和集成人。只有边界清楚且能隔离的工作才并行。公开契约、权限、持久化或架构按现行 L2 流程调用 `ys-ai-change-flow`。用实际测试的版本组合验收；当测试覆盖多个仓时，分别记录分仓检查与集成结果。

## 交付记录

沿用项目已有的 Issue、任务文档或 PR 入口，记录范围、已改项、入口或版本、实际命令与结果、未验证项和负责人。多设备交接以可访问的仓库提交或任务记录为依据；个人凭据和本地配置留在授权存储中。部署、共享数据操作和删除覆盖沿用项目的授权边界。
