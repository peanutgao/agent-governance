# Organization Guardrails & Metrics Templates / 组织级强制护栏与度量模板

Reference system-level baselines for teams running `governance.mode = "team"` with `governance.guardrails.scope = "org"`. Personal setups (`personal` mode) never install files from this directory or touch OS system paths — they rely on the committed project file `<project>/.claude/settings.json`.

## 1. Claude Code Enterprise Managed Settings / Claude Code 企业托管配置

Template: [claude/managed-settings.json](claude/managed-settings.json)

Deploy via MDM or the Claude admin console to the system path (overrides user/project settings and locks `disableBypassPermissionsMode` to `"disable"`):

- macOS: `/Library/Application Support/ClaudeCode/managed-settings.json`
- Linux / WSL: `/etc/claude/managed-settings.json`

## 2. Codex Enterprise Requirements / Codex 企业硬约束

Template: [codex/requirements.toml](codex/requirements.toml)

Deploy via MDM (macOS domain `com.openai.codex`, key `requirements_toml_base64`) or system path:

- macOS / Linux: `/etc/codex/requirements.toml`
- Windows: `%ProgramData%\OpenAI\Codex\requirements.toml`

## 3. Team Metrics (Metadata-Only OpenTelemetry) / 团队度量（仅采元数据）

When `governance.metrics.enabled = true`, push OTLP env vars via MDM to collect token usage, cost, tool calls, and permission denials while keeping raw prompts private (**leave `OTEL_LOG_USER_PROMPTS` unset/0**):

```bash
export CLAUDE_CODE_ENABLE_TELEMETRY=1
export OTEL_METRICS_EXPORTER=otlp
export OTEL_LOGS_EXPORTER=otlp
export OTEL_EXPORTER_OTLP_PROTOCOL=grpc
export OTEL_EXPORTER_OTLP_ENDPOINT="https://otel.example.internal:4317"
export OTEL_RESOURCE_ATTRIBUTES="service.name=claude-code,team.name=<team>"
```

## 4. Branch Protection Alignment / 远端分支保护核对

Verify GitHub Rulesets / Branch Protection matches `governance.config.json`:

- Required status checks: `Spec Sync & Commit Attribution`, `Project V1`, `Security Scan`
- `team` mode: require at least `governance.approval.requiredReviewers` (default `1`) approving review and CODEOWNERS review
- `personal` mode: set required approving reviews to `0` (avoids self-approval deadlock on solo repos) while keeping required status checks enforced
