#!/usr/bin/env bash
# Shared CI gate runner for Spec Sync & Commit Attribution.
# Used by both the self-contained project workflow and reusable-governance-gate.yml.
set -euo pipefail

REPO_ROOT="$(git rev-parse --show-toplevel)"
GOV_DIR="$REPO_ROOT/scripts/governance"
# shellcheck source=_python.sh
source "$GOV_DIR/_python.sh"
PY_CMD="$(resolve_gov_python)"

EVENT_NAME="${EVENT_NAME:-}"
PR_BASE_SHA="${PR_BASE_SHA:-}"
PR_HEAD_SHA="${PR_HEAD_SHA:-}"
PUSH_BEFORE_SHA="${PUSH_BEFORE_SHA:-}"
PUSH_AFTER_SHA="${PUSH_AFTER_SHA:-}"
PUSH_DELETED="${PUSH_DELETED:-false}"
PUSH_REF_NAME="${PUSH_REF_NAME:-}"
DEFAULT_BRANCH="${DEFAULT_BRANCH:-}"

all_zero_sha="0000000000000000000000000000000000000000"

if [[ "$PUSH_DELETED" == "true" || "$PUSH_AFTER_SHA" == "$all_zero_sha" ]]; then
  echo "No commits to check for branch deletion push."
  exit 0
fi

# 从基准提交读取白名单，避免同一 PR/push 在放宽 governance.config.json 的同时绕过归属检查。
run_attribution() {
  local base_ref="$1"
  shift
  local cfg_args=()
  if [[ -n "$base_ref" && "$base_ref" != "$all_zero_sha" ]] &&
    git cat-file -e "${base_ref}:governance.config.json" 2>/dev/null; then
    cfg_args=(--config-ref "$base_ref")
  elif [[ -f "$REPO_ROOT/governance.config.json" ]]; then
    cfg_args=(--config "$REPO_ROOT/governance.config.json")
  fi
  if (( ${#cfg_args[@]} > 0 )); then
    bash "$GOV_DIR/check-commit-attribution.sh" "${cfg_args[@]}" "$@"
  else
    bash "$GOV_DIR/check-commit-attribution.sh" "$@"
  fi
}

if [[ "$EVENT_NAME" == "push" ]]; then
  unset PR_BODY
fi
if [[ "$EVENT_NAME" == "push" && -n "${GITHUB_REPOSITORY:-}" ]]; then
  # 保留首父提交与关联 PR 的对应关系，避免一条豁免放行同次推送的其他改动。
  if command -v gh >/dev/null 2>&1; then
    if [[ "$PUSH_BEFORE_SHA" != "$all_zero_sha" ]] &&
      git rev-parse -q --verify "${PUSH_BEFORE_SHA}^{commit}" >/dev/null; then
      pushed="$(git rev-list --first-parent --max-count=100 "${PUSH_BEFORE_SHA}..${PUSH_AFTER_SHA}")"
    else
      pushed="$PUSH_AFTER_SHA"
    fi
    PUSH_PR_DIR="$(mktemp -d)"
    export PUSH_PR_DIR
    trap 'rm -rf "$PUSH_PR_DIR"' EXIT
    while IFS= read -r commit; do
      [[ -n "$commit" ]] || continue
      if ! gh api "repos/$GITHUB_REPOSITORY/commits/$commit/pulls" >"$PUSH_PR_DIR/$commit" 2>/dev/null; then
        rm -f "$PUSH_PR_DIR/$commit"
      fi
    done <<<"$pushed"
  else
    echo "gh is not available; Spec-Exempt in PR bodies is not applied to this push check." >&2
  fi
fi

if [[ "$EVENT_NAME" == "pull_request" ]]; then
  RANGE="${PR_BASE_SHA}..${PR_HEAD_SHA}"
  "$PY_CMD" "$GOV_DIR/check-spec-sync.py" --range "$RANGE"
  run_attribution "$PR_BASE_SHA" --range "$RANGE"
elif [[ "$EVENT_NAME" == "workflow_dispatch" ]]; then
  if git rev-parse --verify -q "${PUSH_AFTER_SHA}^" >/dev/null; then
    "$PY_CMD" "$GOV_DIR/check-spec-sync.py" --range "${PUSH_AFTER_SHA}^..${PUSH_AFTER_SHA}"
    run_attribution "${PUSH_AFTER_SHA}^" --commit "$PUSH_AFTER_SHA"
  else
    "$PY_CMD" "$GOV_DIR/check-spec-sync.py" --range "${all_zero_sha}..${PUSH_AFTER_SHA}"
    run_attribution "$PUSH_AFTER_SHA" --commit "$PUSH_AFTER_SHA"
  fi
elif [[ "$PUSH_BEFORE_SHA" == "$all_zero_sha" ]]; then
  # 新分支首推：检查相对默认分支新增的全部提交，不只看末尾提交。
  base=""
  if [[ -n "${DEFAULT_BRANCH:-}" && "${PUSH_REF_NAME:-}" != "$DEFAULT_BRANCH" ]] &&
    git rev-parse -q --verify "refs/remotes/origin/$DEFAULT_BRANCH" >/dev/null; then
    base="$(git merge-base "refs/remotes/origin/$DEFAULT_BRANCH" "$PUSH_AFTER_SHA" || true)"
  fi
  if [[ -n "$base" && "$base" == "$PUSH_AFTER_SHA" ]]; then
    echo "No new commits relative to $DEFAULT_BRANCH."
  elif [[ -n "$base" ]]; then
    "$PY_CMD" "$GOV_DIR/check-spec-sync.py" --range "${base}..${PUSH_AFTER_SHA}"
    run_attribution "$base" --range "${base}..${PUSH_AFTER_SHA}"
  else
    # 默认分支首推或与默认分支无共同祖先：从主线上首个接入治理（树中含 governance.config.json）的提交起，
    # 按与 PR / 常规 push 相同的范围语义检查；接入前的历史不受本门禁约束，也不要求重写。
    mainline="$(git rev-list --first-parent --reverse "$PUSH_AFTER_SHA")"
    adopted="$(printf '%s\n' "$mainline" |
      awk 'NF { print $1 ":governance.config.json " $1 }' |
      git cat-file --batch-check='%(rest)' | grep -v ' missing$' | awk 'NR == 1' || true)"
    if [[ -z "$adopted" ]]; then
      echo "No governed commits to check."
    elif git rev-parse -q --verify "${adopted}^" >/dev/null; then
      "$PY_CMD" "$GOV_DIR/check-spec-sync.py" --range "${adopted}^..${PUSH_AFTER_SHA}"
      run_attribution "$adopted" --range "${adopted}^..${PUSH_AFTER_SHA}"
    else
      # 根提交即接入提交（新建项目）：先查根提交本身，再查其后的范围。
      "$PY_CMD" "$GOV_DIR/check-spec-sync.py" --range "${all_zero_sha}..${adopted}"
      run_attribution "$adopted" --commit "$adopted"
      if [[ "$adopted" != "$PUSH_AFTER_SHA" ]]; then
        "$PY_CMD" "$GOV_DIR/check-spec-sync.py" --range "${adopted}..${PUSH_AFTER_SHA}"
        run_attribution "$adopted" --range "${adopted}..${PUSH_AFTER_SHA}"
      fi
    fi
  fi
else
  RANGE="${PUSH_BEFORE_SHA}..${PUSH_AFTER_SHA}"
  "$PY_CMD" "$GOV_DIR/check-spec-sync.py" --range "$RANGE"
  run_attribution "$PUSH_BEFORE_SHA" --range "$RANGE"
fi
