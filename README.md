# agents-governance — Unified Personal & Team AI Engineering Governance

> 个人多设备与团队统一的 AI 研发治理基线。个人默认使用 **`personal`** 档，未来扩展到团队只需在配置中切换为 **`team`** 档（`governance.config.json` 与 Skills `--mode`），无需迁移目录或重写脚本。

One governance repository for both personal multi-device setups and engineering teams. Personal setups run the same governance system in **`personal`** mode; scaling to a team is a config switch to **`team`** mode — no migration required.

- New machine one-command setup (macOS / Linux / Windows): [Quick Start / 新设备一键部署](onboarding.md#quick-start--新设备一键部署)
- Already cloned? Run `bash scripts/gov install` (or `--mode team` / `--mode core` for team rollouts).

Project-specific architecture, Specs, Contracts, tests, and release rules live in each project repository. This repository distributes global rules, tiered Skills, commit-author checks, a portable verification scheduler, and a language-agnostic project governance kit.

## Architecture Sketch / 架构文本草图

```text
+------------------------------------------------------------------------------+
|                  agents-governance (Single Source of Truth)                  |
|  global/AGENTS.md  |  skills/manifest.json (core/team/personal)  |  VERSION  |
|  templates/project/ (kit + AI-GOVERNANCE.md)  |  templates/org/ (MDM)        |
+--------------------------------------+---------------------------------------+
                                       |
          +----------------------------+----------------------------+
          | (1) Workstation Setup      | (2) Project Kit            | (3) Org Scale
          |     gov install            |     gov project init/sync  |     (Team + org)
          v                            v                            v
+-------------------------+  +-----------------------------+  +-----------------------+
| User Machine / 本机端点  |  | Project Repo / 项目仓库      |  | MDM / Admin Console   |
| ~/.codex/AGENTS.md      |  | AGENTS.md -> AI-GOVERNANCE  |  | Claude managed-       |
|   -> symlinks to 10+ AI |  | governance.config.json      |  |   settings.json       |
|      CLI / IDE tools    |  |   mode: personal -> team    |  | Codex requirements    |
| ~/.codex/gov-verify.py  |  | .claude/settings.json       |  |   .toml               |
| Skills (--mode):        |  |   (deny secrets/force-push, |  | OTel metadata metrics |
|   personal|team|core    |  |    ask commit/push)         |  | (no raw prompts)      |
| (never touches user     |  | .githooks/commit-msg        |  +-----------------------+
| ~/.claude/settings.json)|  +--------------+--------------+
+-------------------------+                 |
                                            v
                    +-----------------------------------------------+
                    | Local & CI Gates / 本地与远端门禁              |
                    | 1. Spec Sync + Commit Author (base-ref bots)  |
                    | 2. Doc Links + verify.sh doctor (mode check)  |
                    | 3. Security Scan (TruffleHog + Dep Review)    |
                    | 4. Verify Tiers: V1 sync | V2-V3 local/CI     |
                    +-----------------------------------------------+
```

## Repository Layout / 仓库结构

```text
AGENTS.md                              # Lightweight pointer → global/AGENTS.md (avoids duplicate injection)
global/
└── AGENTS.md                          # Canonical global AI rules (唯一全局约束正文)
onboarding.md                          # Multi-device & team setup / update guide
docs/guides/                           # Context engineering & onboarding reference guides
templates/project/AI-GOVERNANCE.md     # Portable project governance snapshot template
templates/project/kit/                 # Language-agnostic project kit (includes .claude/settings.json guardrails)
templates/org/                         # Team org-level managed guardrails & OTel templates (via MDM)
skills/                                # Tiered global Skills manifest (core / team / personal) & local skills
scripts/gov                            # Unified CLI (install / claude / distribute / skills / check / project / verify / test)
scripts/bootstrap.sh                   # macOS / Linux one-command bootstrapper
scripts/bootstrap.ps1                  # Windows PowerShell native bootstrapper
scripts/check-commit-attribution.sh    # Standalone commit-author & AI-disclosure checker
scripts/internal/                      # Internal implementation modules
tests/run-all.sh                       # Single test entry point (or: bash scripts/gov test)
VERSION                                # SemVer baseline version
```

Root `AGENTS.md` is a lightweight pointer (not a symlink, not a second copy) so tools that load both workspace and user-level rules do not inject the same rule text twice (`tests/distribute.sh` guards this invariant).

## Distribution Targets / 本机分发目标

`~/.codex/AGENTS.md` is the canonical local copy. Entries marked **Symlink** point to it on macOS/Linux and are written as plain file copies on Windows.

| Tool / 工具 | Local Path / 本机路径 | Method / 方式 |
|---|---|---|
| Codex | `~/.codex/AGENTS.md` | File copy (canonical) |
| Codex | `~/.codex/check-commit-attribution.sh` | File copy (reusable in projects) |
| Codex | `~/.codex/gov-verify.py` | File copy (from `scripts/internal/verify.py`, zero-dependency verification CLI) |
| Claude Code | `~/.claude/CLAUDE.md` | Symlink |
| pi | `~/.pi/agent/AGENTS.md` | Symlink |
| opencode | `~/.config/opencode/AGENTS.md` | Symlink |
| DeepSeek Harness | `$DSH_HOME/AGENTS.md` (default `~/.dsh/AGENTS.md`) | Symlink |
| commandcode | `~/.commandcode/AGENTS.md` | Symlink |
| omp | `~/.omp/agent/AGENTS.md` | Symlink |
| Zed | `~/.config/zed/AGENTS.md` | Symlink |
| Amp | `~/.config/amp/AGENTS.md` | Symlink |
| Antigravity | `~/.gemini/AGENTS.md` | Symlink |
| GitHub Copilot CLI | `~/.copilot/copilot-instructions.md` | File copy |
| WorkBuddy | `~/.workbuddy-ai/rules/agents-governance.md` | Generated file (with `alwaysApply` frontmatter) |
| ZCode | `~/.zcode/AGENTS.md` | Symlink |
| VM shared dir (optional) | `$AGENTS_GOVERNANCE_SHARED_WORK_DIR/CLAUDE.md` | File copy (disabled by default; for VMs that mount only a host workspace) |

Custom directory env vars (`CLAUDE_CONFIG_DIR`, `PI_CODING_AGENT_DIR`, `XDG_CONFIG_HOME`, `OPENCODE_CONFIG_DIR`, `DSH_HOME`, `WORKBUDDY_CONFIG_DIR`, `ZCODE_HOME`) are accepted only under `$HOME` unless `AGENTS_GOVERNANCE_ALLOW_EXTERNAL_TARGETS=1` is set.

> Personal settings (`~/.claude/settings.json`, `settings.local.json`, `~/.workbuddy-ai/` personal memory, `~/.gemini/GEMINI.md`, `~/.gemini/config/rules/*.md`, `~/.gemini/config/plugins/*`) are never modified or backed up by `distribute`.

### Enforcement Boundary / 分层强制边界

Markdown rules are advisory context, not a hard sandbox. Hard guardrails are separated cleanly by scope:

- **Personal global settings (untouched / 不接管)**: `~/.claude/settings.json` and `settings.local.json` may hold personal credentials and custom rules; `distribute` never overwrites them. Use `bash scripts/gov claude` (read-only) or `--cleanup` (interactive) to review overly broad `allow` rules ([docs/guides/claude-code.md](docs/guides/claude-code.md)).
- **Project-level guardrails (committed by default / 项目级默认护栏)**: `gov project init` creates `<project>/.claude/settings.json` (no secrets, protected by `<project>/.github/CODEOWNERS`). It `deny`s secret file reads (`.env`, `.env.local`, `.env.production*`, `*.pem`, `*.key`, `~/.ssh/*`, `~/.aws/*` — keeping `.env.example` readable) and force-push / `rm -rf /`, while setting `git commit`, `git push`, and `git reset --hard` to `ask` so personal workflows are never deadlocked.
- **Org-level system controls (Team + `guardrails.scope: "org"` / 组织级托管)**: Teams with MDM can deploy [templates/org/README.md](templates/org/README.md) (`managed-settings.json` with `disableBypassPermissionsMode`, Codex `requirements.toml`, and metadata-only OTel metrics).

## Distributing & Updating / 分发、校验与回滚

```bash
bash scripts/gov install [--mode personal|team|core] [--overwrite-all]
bash scripts/gov status [--json]             # Whole-device status / 整机状态
bash scripts/gov version                     # Installed version + channel / 版本与渠道
bash scripts/gov doctor                      # Read-only diagnosis / 只读诊断
bash scripts/gov repair                      # Recover interrupted state / 修复安装
bash scripts/gov rollback                    # Roll back last deployment / 整体回滚
bash scripts/gov update [--version main|latest|vX.Y.Z] [--mode <mode>] [--check-only]
bash scripts/gov distribute --check          # Verify installed copies match repo / 校验本机副本
bash scripts/gov distribute --list-targets   # List target paths only / 只看目标清单
```

`gov install` runs a single deployment transaction (rules + Skills + retired cleanup + verification) tracked in `installation.json` under the device state directory; on failure it compensates in reverse order. By default existing hand-edited / non-managed Skills are **kept and reported**; pass `--overwrite-all` to take them over explicitly. `gov status` is the source of truth for whether the whole device is installed, not `.gov-version` alone.

`gov update` resolves the target with the same parser used by `--check-only`: query failures and missing tags return non-zero, implicit downgrades are refused (use explicit rollback instead), and the exact target SHA is shown for both check and apply. Interactive `gov install` runs a 24-hour throttled read-only tag check (disable via `AGENTS_GOVERNANCE_NO_UPDATE_CHECK=1`).

A stable `gov` entry point is installed to `~/.local/bin/gov` by the bootstrapper; it locates the managed repo without depending on the current directory (override with `AGENTS_GOVERNANCE_REPO`).

Before writing, `distribute` checks: clean rule paths, strictly increasing SemVer in `VERSION`, local syntax + test suites, and remote freshness against `origin` (or exact tag match when `AGENTS_GOVERNANCE_PINNED_TAG` is set). All managed targets + `.gov-version` are snapshotted atomically under `~/.codex/.gov-backup/` (keeps last 10 by default, configurable via `AGENTS_GOVERNANCE_BACKUP_KEEP`).

Rule size & path gates prevent silent truncation across tools (`global/AGENTS.md` ≤ 7,500 B, `templates/project/AI-GOVERNANCE.md` ≤ 12,000 B, combined session context ≤ 22,000 B; tool ceiling 24,000 B / 40,000 chars):

```bash
bash scripts/gov check                       # Version bump + repo path checks
bash scripts/gov check paths --installed     # Verify installed user-level paths
bash scripts/gov check author --print-policy # Inspect commit-author & AI-disclosure policy
```

## Global Skills (Tiered) / 全局分层 Skills

[skills/manifest.json](skills/manifest.json) tags every Skill with a `tier`: `core` (governance essentials), `team` (shared engineering), or `personal` (individual preferences). Third-party GitHub Skills are pinned to exact commits and SHA-256 digests.

- `--mode personal` (default): `core + team + personal`
- `--mode team`: `core + team`
- `--mode core`: `core` only

`sync` persists the active mode so subsequent `status` / `sync` reuse it. `clean` (alias `prune`) removes only skills retired from the full manifest unless `--extra` is passed. See [skills/README.md](skills/README.md).

| Scenario / 场景 | Loaded Skill / 加载 |
|---|---|
| L2 changes, non-obvious bugs, requirement gates, independent review | [`ys-ai-change-flow`](skills/local/ys-ai-change-flow/SKILL.md) |
| Unclear requirements or design trade-offs | [`grilling`](skills/local/grilling/SKILL.md) |
| New project setup, legacy onboarding, cross-repo governance | [`ys-project-governance`](skills/local/ys-project-governance/SKILL.md) |
| Periodic doc checks, Spec drift, Todo archiving, rule cleanup | [`ys-doc-check`](skills/local/ys-doc-check/SKILL.md) |
| Minimal UI copy discipline and redundant text cleanup | [`ys-ui-discipline`](skills/local/ys-ui-discipline/SKILL.md) |
| Parallel read-only code quality audit | [`ys-code-audit`](skills/local/ys-code-audit/SKILL.md) |
| Routine L0 / L1 work | Only `global/AGENTS.md` |

## Project Governance Kit / 项目级治理脚手架

Scaffold a self-contained governance setup for any language (works for Antigravity, WorkBuddy, ZCode, Codex, Cursor, Claude Code, Copilot without installing this repo):

```bash
# Single-app project (default: --mode personal; switch to --mode team anytime in governance.config.json)
bash scripts/gov project init --target /path/to/project --project-name MyProject
bash scripts/gov project init --target /path/to/team-project --project-name TeamProject --mode team

# Multi-app Monorepo / 多端仓库
bash scripts/gov project init --target /path/to/mono --project-name MyMono \
  --apps backend,client-ios,admin,frontend
bash scripts/gov project init --target /path/to/mono --add-app client-android

# Enable local commit-msg hook (Spec sync + Commit author check)
bash <project>/scripts/governance/install-hooks.sh
```

### Personal → Team Upgrade (Zero Migration / 零迁移扩团队)

`governance.config.json` stores `governance.mode` (`personal` | `team`), `approval` (`requiredReviewers`, `allowSelfApproval`, `requireCodeowners`), `guardrails.scope` (`project` | `org`), `metrics.enabled`, and `commitCheck` (`allowedBots` + optional `prLabel`, disabled by default).

- In `personal` mode: `requiredReviewers: 0` avoids GitHub's self-approval deadlock while keeping required CI checks active.
- To scale to a team: flip `governance.mode` to `"team"`, set `requiredReviewers: 1`, replace `@team-leads` in `<project>/.github/CODEOWNERS`, and enable branch protection. Run `bash <project>/scripts/governance/verify.sh doctor` to validate mode consistency offline.

### Project CI Gates & Reusable Workflow / 项目 CI 门禁与可复用工作流

The scaffolded workflow (`<project>/.github/workflows/ai-governance.yml`) runs three gates:

1. **Spec Sync & Commit Attribution** (via `<project>/scripts/governance/run-ci-gate.sh`): enforces Spec sync, doc links, `verify.py doctor`, and commit-author checks reading `governance.commitCheck.allowedBots` from the **base commit** (blocks same-PR allowlist weakening while allowing official `dependabot[bot]`, `renovate[bot]`, and `github-actions[bot]` noreply emails).
2. **Security Scan**: TruffleHog OSS verified secret scan (no org license required) + GitHub `dependency-review-action` (automatic on public repos; opt-in via repo variable `ENABLE_DEPENDENCY_REVIEW=true` on private repos with GHAS).
3. **Project V1**: runs `bash <project>/scripts/governance/verify.sh check-v1` (fails closed until real V1 commands are configured).

GitHub teams can also call this repo's [reusable-governance-gate.yml](.github/workflows/reusable-governance-gate.yml) (pinned to a 40-char commit SHA) to keep governance & security gates centrally updated.

### Syncing `AI-GOVERNANCE.md` Snapshots / 同步治理快照

```bash
bash scripts/gov project sync --root /path/to/workspace          # Regenerate snapshots
bash scripts/gov project sync --check --root /path/to/workspace  # Check only (offline-safe)
```

## Portable Verification Scheduler (`gov verify`) / 可移植分层验证

Zero-dependency cross-platform verification runner (`scripts/internal/verify.py`, distributed to `~/.codex/gov-verify.py` and embedded in project kits):

```bash
bash scripts/gov verify <submit|check-v1|status|logs|cancel|wait|list|doctor> [options]
python3 ~/.codex/gov-verify.py <subcommand> [options]
bash <project>/scripts/governance/verify.sh <subcommand> [options]

# Add or upgrade verifier in an existing repo / 为既有项目补齐或升级验证器
bash scripts/gov project verify --target /path/to/project --dry-run
bash scripts/gov project verify --target /path/to/project [--replace-verifier]
```

- `V1` profiles run synchronously (≤ 60s). `V2–V3` heavy builds run asynchronously via `local-slot` (sticky incremental cache, state under `~/.local/state/agents-governance/verify`, labeled `local_dev`) or `ci-dispatch` (GitHub Actions / custom command). See [docs/specs/verify/execution.md](docs/specs/verify/execution.md).

## Modifying & Testing This Repo / 修改与测试

1. Edit rules (`global/AGENTS.md`, `templates/project/AI-GOVERNANCE.md`, `skills/local/ys-ai-change-flow/`) or scripts.
2. Bump `VERSION` (strict SemVer).
3. Run `bash scripts/gov test` (runs all 11 isolated suites in `tests/run-all.sh`).
4. Commit and push; update other devices via `git pull --ff-only && bash scripts/gov install`.

Reference architecture guides (read on demand, not injected into global context): [docs/guides/大型软件项目_AI_Agent_上下文工程化建设方案_v2.0.md](docs/guides/大型软件项目_AI_Agent_上下文工程化建设方案_v2.0.md), [docs/guides/AI_Agent_多项目上下文工程实施方案.md](docs/guides/AI_Agent_多项目上下文工程实施方案.md).
