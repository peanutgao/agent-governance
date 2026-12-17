# Claude Code 历史授权与安全配置

Anthropic 在 2026 年 12 月 16 日发布的 [Claude 官方最佳实践](https://claude.dev/blog/rethinking-claude-code-best-practices/) 建议定期审查过去通过“不再询问”留下的授权，移除不再需要的放行规则。比如 `Bash(git push *)` 也可能放行强制推送。不同权限模式对宽泛规则的处理有差异，详见[权限规则文档](https://code.claude.com/docs/en/permissions)。

## 复查与清理

在治理仓根目录执行。默认预览只输出目标路径、命中的固定规则、原因和计数。用户范围默认读 `~/.claude/settings.json`，设置了 `CLAUDE_CONFIG_DIR` 时仅接受主目录内的绝对目录。指定项目后只检查该项目的 `.claude/settings.local.json`。

```bash
bash scripts/gov claude
bash scripts/gov claude --cleanup
bash scripts/gov claude --project /path/to/project
bash scripts/gov claude --project /path/to/project --cleanup
```

`gov install` 完成分发和 Skills 同步后，在交互终端先询问是否检查用户配置。回车跳过，非交互安装仅提示命令。单独执行 `distribute`、`--check` 或 `--rollback` 不检查也不改写个人设置。

以下清单由本仓选定，只精确匹配 `permissions.allow` 数组。Claude 官方没有宣布这些写法全部失效。

| 复查候选 | 需要评估的范围 |
| --- | --- |
| `Bash`、`Bash(*)` | 任意 Bash 命令 |
| `Bash(python*)` | 任意 python 前缀命令 |
| `Bash(git *)`、`Bash(git:*)` | 所有 Git 子命令 |
| `Bash(git push *)`、`Bash(git push:*)` | 包括强制推送在内的推送操作 |

- 只有交互终端中逐项输入 `y` 或 `yes` 才授权删除该规则的全部同名记录。回车或其他输入保留。全部问完后一次写入，问答中断或确认期间文件变化则放弃本批修改。
- 仅处理普通 UTF-8 JSON 文件。拒绝重复键、链接文件、链接配置目录和异常结构。保留其他授权、拒绝规则、Hooks 和凭据。输出不含未匹配规则或配置正文。文件不存在时跳过。
- 工具使用同目录临时文件原子替换，不把含凭据的设置复制到分发快照。误删时按成功输出中的名称和数量，在原文件的 `permissions.allow` 数组中重新添加所需规则，再用 `/permissions` 核对。移除放行后仍可能受其他权限来源影响。
- 未命中只代表清单内没有候选。共享的 `.claude/settings.json`、组织策略、自定义命令及其他工具的设置由相应负责人单独审查。

## 其他官方建议

- 新建项目的根目录与各端用 `@AGENTS.md` 导入同目录规则。旧项目若只有普通 Markdown 链接，先核对本地补充内容再调整。用 `/memory` 确认加载来源，`/context` 查看开销。升级后可用 `/doctor prompt-audit` 复查过时指令，再决定保留、下沉或删除。详见[规则加载说明](https://code.claude.com/docs/en/memory)。
- 在 `/permissions` 核对读取密钥和不可逆操作的限制。命令匹配无法限制所有间接访问。在 `/sandbox` 按项目需要限制文件与网络，使用虚构值验证工具链，保留生产、签名与钥匙串授权边界。详见[沙箱说明](https://code.claude.com/docs/en/sandboxing)。
- 用 `/hooks` 核对实际执行的检查。不要默认让本机 Stop Hook 在沙箱外运行不可信项目脚本。云端环境与 Projects 线程的设置来源可能不同，分别核实有效权限。合并前以受保护的远端 CI、核心验收和责任人审批为准。
