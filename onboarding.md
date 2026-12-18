# Multi-Device & Team Onboarding / 多设备与团队部署指南

`agents-governance` distributes shared global AI rules, tiered Skills, commit-author checks, and a portable verification CLI across personal devices and engineering teams.

## Quick Start / 新设备一键部署

The bootstrapper installs global rules, manifest Skills, and Git + Python if missing (using an isolated `conda-forge` runtime in your home directory; no admin privileges required). Supports macOS, Linux, and native Windows (x64 / ARM64).

### macOS / Linux

Paste the block below into your terminal (verifies SHA-256 before running):

```bash
(
  launcher="$(mktemp)" || exit 1
  trap 'rm -f "$launcher"' EXIT
  curl -fsSL --proto '=https' --proto-redir '=https' https://raw.githubusercontent.com/peanutgao/agents-governance/main/scripts/bootstrap.sh -o "$launcher" || exit 1
  if command -v sha256sum >/dev/null; then
    digest="$(sha256sum < "$launcher")" || exit 1
  else
    digest="$(shasum -a 256 < "$launcher")" || exit 1
  fi
  [ "${digest%% *}" = 46aa84802771b1b2748a8ddf40f96fc4259abd5de87fe67be1e073df2ec429ba ] || { echo 'Launcher checksum mismatch / 启动器摘要不匹配' >&2; exit 1; }
  bash "$launcher"
)
```

### Windows (PowerShell 5.1+)

Paste the block below into PowerShell (uses built-in Windows `tar`, no admin/Developer Mode required):

```powershell
$stage = New-Item -ItemType Directory -ErrorAction Stop -Path (Join-Path ([System.IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString("N")))
$launcher = Join-Path $stage.FullName "bootstrap.ps1"
try {
    Invoke-WebRequest -UseBasicParsing -ErrorAction Stop -Uri "https://raw.githubusercontent.com/peanutgao/agents-governance/main/scripts/bootstrap.ps1" -OutFile $launcher
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $launcher -ErrorAction Stop).Hash -ne '9d3387b6d1f37ea19aa181c8796115721b8025479fd6d6829c9325a6e22597f0') {
        throw "Launcher checksum mismatch"
    }
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File $launcher
    if ($LASTEXITCODE -ne 0) { throw "Deployment failed (exit $LASTEXITCODE)" }
} finally {
    if (Test-Path -LiteralPath $launcher) { Remove-Item -LiteralPath $launcher }
    Remove-Item -LiteralPath $stage.FullName
}
```

### Version Pinning & Team Mode / 版本锁定与团队档位

Both launchers clone/update the repo into `.local/share/agents-governance/bootstrap/repo`. Before running, you may set optional environment variables:

- `AGENTS_GOVERNANCE_VERSION`: default `main`. Set to a SemVer tag (e.g. `v3.11.0`) to pin an exact release, or `latest` to check out the newest SemVer tag automatically (recommended for staged team rollouts / 团队稳定发版与灰度).
- `AGENTS_GOVERNANCE_MODE`: default `personal` (installs `core + team + personal` Skills). Team members can set `team` (`core + team`) or `core` (minimal governance essentials); the selected mode is saved locally.

If you already cloned the repo and have Git + Python ≥ 3.9, run directly from the repo root:

```bash
bash scripts/gov install                       # Personal mode (default)
bash scripts/gov install --mode team           # Team mode (core + team Skills)
```

## Installed Files / 本机部署产物

`gov install` distributes global rules and syncs Skills in one transaction (automatic rollback snapshots — see [skills/README.md](skills/README.md)). Existing hand-edited or non-managed Skills are kept and reported by default; pass `--overwrite-all` to take them over explicitly. The bootstrapper also installs a stable `gov` entry at `~/.local/bin/gov` so you can run it from any directory:

- `~/.codex/AGENTS.md`: canonical global AI rules (全局规则真源副本)
- `~/.codex/check-commit-attribution.sh`: commit-author & AI-disclosure checker
- `~/.codex/gov-verify.py`: portable verification queue CLI (`python3 ~/.codex/gov-verify.py <subcommand>`)
- `~/.claude/CLAUDE.md`, `~/.pi/agent/AGENTS.md`, `~/.config/opencode/AGENTS.md`, `~/.dsh/AGENTS.md`, `~/.commandcode/AGENTS.md`, `~/.omp/agent/AGENTS.md`, `~/.config/zed/AGENTS.md`, `~/.config/amp/AGENTS.md`, `~/.gemini/AGENTS.md`, `~/.zcode/AGENTS.md`: symlinks on Unix, file copies on Windows
- `~/.copilot/copilot-instructions.md`: GitHub Copilot CLI user-level copy
- `~/.workbuddy-ai/rules/agents-governance.md`: generated WorkBuddy rule with frontmatter
- `$AGENTS_GOVERNANCE_SHARED_WORK_DIR/CLAUDE.md` (optional, off by default): host-mounted VM copy
- `~/.codex/.gov-version`: installed SemVer version

Do not hand-edit distributed files — edit this repository, commit, and re-run `gov install`. Personal configs (`~/.claude/settings.json`, `settings.local.json`, tokens, personal memory) are never touched. Run `bash scripts/gov claude` to review broad Claude Code allow rules ([docs/guides/claude-code.md](docs/guides/claude-code.md)).

## Updating Existing Devices / 已有设备更新

Run one explicit command (pulls latest branch/tag, redistributes rules & Skills, and cleans retired Skill copies — no background daemon):

```bash
gov update                            # Track main / 跟踪主分支
gov update --version latest           # Latest compatible SemVer tag / 最新兼容稳定标签
gov update --check-only               # Read-only check; non-zero on query failure / 只读检查，查询失败返回非零
gov status                            # Whole-device status / 整机状态
gov doctor                            # Read-only diagnosis / 只读诊断
gov rollback                          # Roll back last deployment / 整体回滚
```

`update` refuses implicit downgrades (use `gov rollback` instead) and shows the same target SHA in check and apply. Query failures and missing tags return a non-zero exit code. Legacy single-directory state (`agent-governance`) is migrated on the next `sync`/`clean` by content fingerprint; mismatched or hand-edited records are kept, not taken over.

## Verification & Rollback / 本地校验与回滚

```bash
bash scripts/gov test                       # Run full isolated test suite / 全量测试
bash scripts/gov distribute --check         # Verify local copies match repo / 校验本机一致性
bash scripts/gov distribute --list-targets  # Preview managed targets / 查看目标清单
bash scripts/gov distribute --rollback      # Roll back rules snapshot / 回滚规则分发
bash scripts/gov skills rollback            # Roll back Skills snapshot / 回滚 Skills 同步
```

## Working in a Project / 进入项目仓库

Read the project's own entry file first (`AGENTS.md`), then follow its links to `AI-GOVERNANCE.md`, `governance.config.json`, `governance.verify.json`, Specs, and Contracts:

```bash
cd /path/to/project
sed -n '1,240p' AGENTS.md
```

For brand-new repositories, initialize with `bash scripts/gov project init --target <dir> [--mode personal|team]` and run `bash <project>/scripts/governance/install-hooks.sh`.
