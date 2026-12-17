# 多设备使用说明

`agent-governance` 是个人跨设备共享的全局 AI 开发约束仓库。每台设备拉取本仓并运行安装脚本，即可部署全局规则和常用 Skills。

## 新设备一键部署

部署入口安装全局规则、清单中的 Skills，以及安装所需的 Git 和 Python。运行时可用时直接复用，否则用 conda-forge 在当前用户目录创建专用运行时。支持 macOS、Linux 和 Windows 原生的 x64、ARM64。首次部署需要访问 GitHub（缺少 Git/Python 时还需访问 conda-forge）。

**macOS / Linux** 在终端粘贴整段。系统需能运行 Bash、curl、tar，解包可用 bzip2 并支持 SHA-256 校验。

```bash
(
  launcher="$(mktemp)" || exit 1
  trap 'rm -f "$launcher"' EXIT
  curl -fsSL --proto '=https' --proto-redir '=https' https://raw.githubusercontent.com/peanutgao/agent-governance/main/scripts/bootstrap.sh -o "$launcher" || exit 1
  if command -v sha256sum >/dev/null; then
    digest="$(sha256sum < "$launcher")" || exit 1
  else
    digest="$(shasum -a 256 < "$launcher")" || exit 1
  fi
  [ "${digest%% *}" = b458236b6170127af832e7e6d3bc874044f94468992cfb4254cac2b980d217ff ] || { echo '启动器摘要不匹配' >&2; exit 1; }
  bash "$launcher"
)
```

**Windows 原生** 在 PowerShell（5.1 或更新版本）粘贴整段。系统需提供 Windows tar，部署不要求管理员权限或开发者模式。

```powershell
$stage = New-Item -ItemType Directory -ErrorAction Stop -Path (Join-Path ([System.IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString("N")))
$launcher = Join-Path $stage.FullName "bootstrap.ps1"
try {
    Invoke-WebRequest -UseBasicParsing -ErrorAction Stop -Uri "https://raw.githubusercontent.com/peanutgao/agent-governance/main/scripts/bootstrap.ps1" -OutFile $launcher
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $launcher -ErrorAction Stop).Hash -ne '0a742d07deb0b22629d1802b89d5549378d3b8f113df617de0eb1cc173f83033') {
        throw "启动器摘要不匹配"
    }
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File $launcher
    if ($LASTEXITCODE -ne 0) { throw "部署失败，退出码 $LASTEXITCODE" }
} finally {
    if (Test-Path -LiteralPath $launcher) { Remove-Item -LiteralPath $launcher }
    Remove-Item -LiteralPath $stage.FullName
}
```

请从可信版本的本文复制命令。上述 SHA-256 仅校验下载的启动器，Windows 还会校验后续下载的 Bash 启动器。摘要不匹配时停止安装，核对启动器变更后再使用新版命令。

两种入口都从 GitHub 的 `main` 拉取完整仓库到用户目录下的 `.local/share/agent-governance/bootstrap/repo`，未锁定仓库版本。再次运行同一命令会快进更新并分发。AI 客户端由设备自行安装。PowerShell 执行策略仅对上面启动的子进程生效。

已经自行克隆仓库且运行时齐备时，可以从仓库根目录直接运行 `bash scripts/gov install`。Windows 从 PowerShell 运行 `scripts/bootstrap.ps1`，可一并准备所需运行时。

安装脚本先分发以下全局规则，再以 `--adopt-all` 自动接管并把 [清单中的 Skills](skills/manifest.json) 同步到 [各工具的全局 Skills 目录](skills/README.md#分发路径)（覆盖前自动建事务快照，可用 `bash scripts/gov skills rollback` 回退）。首次安装的依赖见 [Skills 使用说明](skills/README.md)。

- `~/.codex/AGENTS.md`：全局通用 AI 开发约束；
- `~/.codex/check-commit-attribution.sh`：commit 归属检查器，可复制进项目仓库；
- `~/.codex/gov-verify.py`：独立零外部依赖的可移植验证队列 CLI（支持 macOS / Linux / Windows，新机部署后可直接运行 `python3 ~/.codex/gov-verify.py <submit|check-v1|status|logs|cancel|wait|list|doctor>`）；
- `~/.claude/CLAUDE.md`、`~/.pi/agent/AGENTS.md`、`~/.config/opencode/AGENTS.md`、`~/.dsh/AGENTS.md`、`~/.commandcode/AGENTS.md`、`~/.omp/agent/AGENTS.md`、`~/.config/zed/AGENTS.md`、`~/.config/amp/AGENTS.md`、`~/.gemini/AGENTS.md`：Unix 上是指向真源的软链，Windows 上是普通文件副本；
- `~/.copilot/copilot-instructions.md`：GitHub Copilot CLI 的个人级入口（内容副本，它不读 AGENTS.md）；
- `~/.workbuddy-ai/rules/agent-governance.md`：WorkBuddy 用户级规则（带 frontmatter，是生成文件不是软链）；
- `$AGENT_GOVERNANCE_SHARED_WORK_DIR/CLAUDE.md`（可选，默认不装）：虚拟机只共享宿主机工作目录时，供 VM 内工具经挂载读取的普通文件副本；
- `~/.codex/.gov-version`：已安装版本号。

用 `bash scripts/gov distribute --list-targets` 可以只查看目标清单，不安装。

本仓根目录的 `AGENTS.md` 是指向 `global/AGENTS.md` 的轻量指针文件（非软链、非正文副本），避免工具把同一份规则按不同路径重复注入上下文。它不是分发产物，随仓库一起 clone 下来，`tests/distribute.sh` 会守住它。

不要直接编辑这些分发文件；它们会被下次分发覆盖。要修改全局约束，回到 `agent-governance` 修改、提交并推送。

个人配置放在 `~/.claude/settings.json`、`settings.local.json` 和其他本机配置中，分发脚本不碰。不要把 token、API key 或个人 memory 提交进任何仓库。

按 [Claude 官方最佳实践](https://claude.dev/blog/rethinking-claude-code-best-practices/)，交互安装结束后可选择检查旧的宽泛授权。默认跳过，清理时逐项询问。也可单独运行 `bash scripts/gov claude` 只读检查或 `bash scripts/gov claude --cleanup` 交互清理。详见[候选清单和恢复步骤](docs/guides/claude-code.md)。

## 已有设备更新

在任意设备执行：

```bash
cd agent-governance
git pull --ff-only
bash scripts/gov install
```

如果分发脚本提示规则文件有未提交修改，先检查本机是否手工编辑过治理源文件；不要用本机副本覆盖治理仓规则。

## 本地校验与回滚

```bash
bash scripts/gov test                       # 执行全部隔离测试套件（等价 tests/run-all.sh）
bash scripts/gov distribute --list-targets  # 只看目标清单，不安装
bash scripts/gov distribute --rollback      # 回到最近一次分发前的整组状态
```

分发门禁包含「本地仓不落后 origin」：origin 存在但 fetch 失败会直接中止，不会把本地旧规则装成「已是最新」。

`--check` 校验受管副本与版本号是否与治理仓一致。各项目需自行接入提交归属检查。`--rollback` 先核对完整快照清单，恢复全部受管目标。

## 使用项目

进入具体项目后，先读取项目自己的 AI 约束入口，再按项目说明读取架构、Spec、Contract、测试和命令：

```bash
cd /path/to/project
sed -n '1,240p' AGENTS.md
```

项目的 AI 约束、Spec 和文档不由本仓分发或覆盖。含 `governance.verify.json` 的项目可通过 `<project>/scripts/governance/verify.sh` 或 `python3 ~/.codex/gov-verify.py` 执行分层验证（`V1` 同步快检 + `V2–V3` 异步重构建）。

### 从空仓库开始

用首个可运行、可验收的功能确定项目起步约束：

1. 确认首个功能的目标、验收条件和已知限制。查找可以沿用的模板、组件和依赖，写下候选路径和取舍。
2. 第一次决定模块边界、依赖方向或基础技术选型时，按 `ai-change-flow` Skill 的「独立方案复核」核对方案。把通过复核的架构边界、复用入口、第一条可执行的验证命令和文档索引记录到项目的 `AGENTS.md`。
3. 为首批已批准的业务行为建立 Spec。在架构文档记录已确定的模块归属与依赖方向，把需要长期保留的决策和理由写入 ADR。文档按项目采用的目录约定维护。
