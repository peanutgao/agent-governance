# Global Skills Sync / 全局 Skills 同步

Requires Python ≥ 3.9 on macOS, Linux, or Windows (see [onboarding.md](../onboarding.md#quick-start--新设备一键部署) to bootstrap the runtime). Downloading upstream GitHub Skills also requires `curl` and access to GitHub (no Node.js / npm required).

## Commands / 常用命令

```bash
bash scripts/gov skills plan [--mode personal|team|core]
bash scripts/gov skills sync [--mode personal|team|core]
bash scripts/gov skills sync --overwrite-all [--mode personal|team|core]
bash scripts/gov skills status [--mode personal|team|core]
bash scripts/gov skills clean [--extra]
bash scripts/gov skills rollback
```

- **Tiered Modes / 分层模式 (`--mode` / `AGENTS_GOVERNANCE_MODE`)**: Each entry in [manifest.json](manifest.json) has a `tier`:
  - `core`: governance essentials (`ys-ai-change-flow`, `grilling`, `code-review`, `ys-project-governance`, `ys-doc-check`, `ys-ui-discipline`, `ys-code-audit`)
  - `team`: shared engineering skills (`codebase-design`, `diagnosing-bugs`, `research`, `superpowers`, `frontend-design`)
  - `personal`: individual workflow & UI polish preferences
  - `--mode personal` (default) syncs all three tiers; `--mode team` syncs `core + team`; `--mode core` syncs `core` only. `sync` saves the active mode in `state.json` so later `status` / `sync` reuse it automatically.
- `plan`: read-only preview (`reuse` = identical existing copy, `ready` = already managed, `conflict` = differing local copy).
- `sync`: installs missing skills and updates managed ones (reusing verified local copies across tool dirs when SHA-256 matches). Conflicts are preserved with exit code `1` unless overwritten.
- `--keep-conflicts`: keeps existing conflicting copies, reports them, and exits `0`. `gov install` uses this by default so upgrades never take over hand-edited skills.
- `--overwrite TOOL:SKILL` / `--overwrite-all` (compatible aliases: `--adopt` / `--adopt-all`): overwrites conflicting copies after creating a transactional rollback snapshot, preserving internal symlinks (`linked`). Pass `--overwrite-all` to `gov install` for explicit takeover.
- `status`: checks installed copies against the manifest and active mode (exits `1` if out of sync).
- `clean` (compatible alias: `prune`): removes `retained` managed copies for skills retired from the **full** manifest (switching modes never accidentally deletes skills still in the manifest). Pass `--extra` to also remove managed copies outside the active mode. Externally modified copies are kept and reported; active symlink targets are preserved.
- `rollback`: restores the previous transactional snapshot (keeps last 10 by default, configurable via `AGENTS_GOVERNANCE_SKILLS_BACKUP_KEEP`). Interrupted transactions auto-recover on the next command.

Pass `--home <dir>` to test in an isolated directory, or `--proxy <url>` on `sync` when fetching through an HTTP/SOCKS proxy. State and snapshots live in `~/.local/state/agents-governance/skills`.

## Target Directories / 分发路径

| Tool / 工具 | Default Path / 默认目录 |
|---|---|
| Codex | `~/.agents/skills` (also checks existing matching names in `~/.codex/skills`) |
| Claude Code | `~/.claude/skills` |
| pi | `~/.pi/agent/skills` |
| OpenCode | `~/.config/opencode/skills` |
| DeepSeek Harness | `~/.dsh/skills` |
| Command Code | `~/.commandcode/skills` |
| omp | `~/.omp/agent/skills` |
| WorkBuddy AI | `~/.workbuddy-ai/skills` |
| ZCode | `~/.zcode/skills` |
| Antigravity | `~/.gemini/config/skills` |

Antigravity's `~/.gemini/config/skills` covers both App and CLI; higher-priority `~/.gemini/antigravity-cli/skills` and `~/.gemini/skills` are unmanaged and may shadow managed copies if present.

## Local & Upstream Sources / 本地与上游来源

All skills are pinned in [manifest.json](manifest.json) (local skills live under `local/`, upstream GitHub skills are pinned to commit + SHA-256 digest, with `windowsDigest` when executable bits differ).

- Project setup, onboarding, legacy cleanup, cross-repo handoff: [`ys-project-governance`](local/ys-project-governance/SKILL.md)
- Periodic doc link & Spec drift check, Todo archiving, rule cleanup: [`ys-doc-check`](local/ys-doc-check/SKILL.md)
- Minimal UI copy discipline & redundant description cleanup: [`ys-ui-discipline`](local/ys-ui-discipline/SKILL.md)
- Parallel read-only code quality audit: [`ys-code-audit`](local/ys-code-audit/SKILL.md)
- Complex L2 / non-obvious bug / high-risk review flow: [`ys-ai-change-flow`](local/ys-ai-change-flow/SKILL.md)
- Upstream `codebase-design` & `diagnosing-bugs` are pinned to [Matt Pocock Skills](https://github.com/mattpocock/skills/commit/d1478fcb140db0b93c0c8df17bcfd311844749d0); `grilling` and `code-review` carry local adaptations with original MIT licenses preserved.
