# 全局 Skills 同步

在 macOS、Linux 或 Windows 的治理仓根目录使用 Python 3.9 或更新版本。新设备可用 [一键部署入口](../onboarding.md#新设备一键部署) 准备运行时。首次获取上游 Skill 还需要 `curl` 以及可访问 GitHub 的网络（不依赖 Node.js 或 npm）。

```bash
bash scripts/gov skills plan
bash scripts/gov skills sync
bash scripts/gov skills sync --adopt-all
bash scripts/gov skills status
bash scripts/gov skills prune
bash scripts/gov skills rollback
```

- `plan` 只读，列出每个工具的有效路径及下一步。已有相同内容标为 `reuse`，本命令已安装的相同内容标为 `ready`。不同内容标为 `conflict`，软链同时显示它的目标。
- `sync` 默认安装缺失项，更新本命令安装且当前内容仍匹配记录的项；若本机其他受管工具目录已存在与清单 SHA-256 摘要完全一致的同版本副本，优先本地验证复用而非重复下载；存在未接管冲突时保留这些路径，并以退出码 1 报告。重复同步在内容一致时跳过。
- `sync --adopt-all` 自动接管并覆盖所有同名冲突路径（仍先创建事务快照以支持 `rollback`），同时保留指向其他受管工具主目录的内部软链（`linked`）；Windows NTFS 重解析点/目录联接点仍按路径安全边界拒绝。不能与 `--adopt` 同时使用。
- `status` 核对清单和本机内容。需要同步或存在冲突时退出码为 1。
- `prune` 以事务方式清理清单中已移除的 `retained` 受管路径。仍被活动软链引用的旧目录会保留并提示引用来源，外部修改过的路径会报错。清理前校验内容并保存整组快照，可通过 `rollback` 恢复。
- `rollback` 撤销最近一次有变更的同步或清理并恢复原目录、文件或软链。可以连续回退（默认保留最近 10 份事务快照，可用 `AGENT_GOVERNANCE_SKILLS_BACKUP_KEEP` 调整）。待恢复路径若被外部修改，会报出路径并保留快照。检测到上次操作中断时，下一次 `sync`、`prune` 或 `rollback` 会先恢复中断事务。

要只接管预览里指定的部分现有名称，用打印出来的 `TOOL:SKILL` 标识（可重复传入多个 `--adopt`）；一键部署入口 `bash scripts/gov install` 默认使用 `sync --adopt-all` 直接接管全部同名冲突：

```bash
bash scripts/gov skills sync --adopt codex:grilling --adopt claude-code:code-review
bash scripts/gov skills sync --adopt-all
```

快照存于 `~/.local/state/agent-governance/skills`，默认保留最近 10 次事务快照。清单移除或目标路径发生变化后，已有受管路径显示为 `retained`，可用 `bash scripts/gov skills prune` 事务化清理或用 `rollback` 回退。检验另一台设备的默认路径时，可以传入一个已创建的临时目录 `--home <目录>`。

需要通过本机代理获取 GitHub 源时，在 `sync` 传入 `--proxy <代理地址>`。

## 分发路径

| 工具 | 默认目录 |
|---|---|
| Codex | `~/.agents/skills`，已存在的 `~/.codex/skills` 同名项也会检查 |
| Claude Code | `~/.claude/skills` |
| pi | `~/.pi/agent/skills` |
| OpenCode | `~/.config/opencode/skills` |
| DeepSeek Harness | `~/.dsh/skills` |
| Command Code | `~/.commandcode/skills` |
| omp | `~/.omp/agent/skills` |
| WorkBuddy AI | `~/.workbuddy-ai/skills` |
| Antigravity | `~/.gemini/config/skills` |

已配置自定义目录时以 `plan` 输出为准。在 OrbStack 内运行的工具应在 VM 内运行同步。状态检查覆盖表中的物理目录。Antigravity 的 `~/.gemini/config/skills` 同时覆盖 App 与 CLI；CLI 更高优先级的 `~/.gemini/antigravity-cli/skills` 与 `~/.gemini/skills` 不受本命令管理，若存在同名旧副本可能遮蔽受管版本。项目级 Skills、额外插件，以及 OpenCode 的平铺或分组 Skill 也可能提供同名定义，验收时以新会话实际发现的来源为准。

## 更新来源

以 [manifest.json](manifest.json) 为清单。自改版在 `local/` 下保留上游许可证。升级原版时选择上游 Git 提交，用纯 Python 从锁定 commit 归档提取目录（自动排除 `metadata.json`、`.git`、`__pycache__`、`__pypackages__`），核对 `SKILL.md`、附带资料并用 `scripts/internal/skills.py` 的 `skill_key` 计算新摘要。

`bash scripts/gov install` 默认以 `skills sync --adopt-all` 同步 [清单](manifest.json) 中的全部 Skills（自动覆盖同名旧副本并保留事务快照），具体名称和来源见清单。新增仓内原创 Skill 优先使用 `ys-` 前缀。已发布的原创名称可在需要时单独迁移；上游和改编版本沿用其名称，来源查清单和 Git 历史。

新建项目、存量接入、老项目整理、新设备和跨仓治理统一走 [`ys-project-governance`](local/ys-project-governance/SKILL.md)；定期文档巡检、Spec 漂移核对、过期 Todo 归档与规则做减法走 [`ys-doc-gardening`](local/ys-doc-gardening/SKILL.md)；页面与组件文案把关及存量冗余说明清理走 [`ys-ui-copy-discipline`](local/ys-ui-copy-discipline/SKILL.md)。手动调用原 `new-project-bootstrap` 的场景改用 `ys-project-governance`。已受管旧副本在同步后可能显示为 `retained`，继续存在于设备上。清理前先用 `bash scripts/gov skills plan` 核对受影响项；`prune` 作用于所有退役的受管副本，会保留外部修改过的内容。未受管的同名副本需按设备另行核对。

存量代码质量审计用 [`ys-code-audit`](local/ys-code-audit/SKILL.md)。例如「`$ys-code-audit` 并发检查整个项目」或「`$ys-code-audit` 只查支付模块」。默认按模块并发检查死代码、冗余和过度设计等问题，结合项目契约、技术栈和失败路径扩展检查。统一复核跨模块证据，仍有疑点先询问用户。仅对已核实的问题在对话中给出分批整改计划、风险和验证方式，全程只读。

GitHub 源的 `path` 为 `.` 时，从仓库根目录读取 Skill。根目录源可用 `upstreamName` 声明上游名称，安装时使用清单中的名称，摘要以调整名称后的目录为准。Windows 摘要按文件内容校验，源包含 Unix 可执行位时用 `windowsDigest` 记录对应的 Windows 摘要。

当前原版 `codebase-design` 与 `diagnosing-bugs` 锁定在 [Matt Pocock Skills v1.3.2 对应提交](https://github.com/mattpocock/skills/commit/d1478fcb140db0b93c0c8df17bcfd311844749d0)。`grilling` 保留核心分叉一次一问（独立小项可合并 2–3 条）和事实核对。`code-review` 从项目现有文档读取规则和 Spec，并根据工具能力执行两路审查。项目要求独立审查时，单会话复核应明确标记其状态。
