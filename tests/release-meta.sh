#!/usr/bin/env bash
# release_meta.py 的版本判定与退出码回归：防降级、错误返回、目标一致性。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
META="$ROOT_DIR/scripts/internal/release_meta.py"
PY_CMD=python3
case "$(uname -s)" in
  MINGW*|MSYS*) PY_CMD=python ;;
esac
TMP_BASE="${TMPDIR:-/tmp}"
TMP_BASE="${TMP_BASE%/}"
TEST_ROOT="$(mktemp -d "$TMP_BASE/agents-governance-release-meta.XXXXXX")"
cleanup() { rm -rf "$TEST_ROOT"; }
trap cleanup EXIT

failures=0
pass() { printf 'PASS %s\n' "$1"; }
fail() { printf 'FAIL %s: %s\n' "$1" "${2:-}" >&2; failures=$((failures + 1)); }

# 构造一个带语义标签的本地 bare 仓作为 origin。
remote="$TEST_ROOT/origin.git"
work="$TEST_ROOT/work"
git init -q --bare "$remote"
git init -q "$work"
git -C "$work" config user.email test@example.com
git -C "$work" config user.name test
printf '3.8.3\n' >"$work/VERSION"
git -C "$work" add VERSION
git -C "$work" commit -q -m v383
git -C "$work" tag v3.8.3
printf '3.12.0\n' >"$work/VERSION"
git -C "$work" commit -q -am v3120
git -C "$work" tag v3.12.0
git -C "$work" remote add origin "$remote"
git -C "$work" push -q origin HEAD:main
git -C "$work" push -q origin --tags

run_meta() {
  "$PY_CMD" -B "$META" "$@" 2>/dev/null
}

expect_status() {
  local label="$1" expected_status="$2" expected_code="$3"
  shift 3
  local out code status
  set +e
  out="$(run_meta "$@")"
  code=$?
  set -e
  status="$(printf '%s\n' "$out" | sed -n "s/^STATUS='\(.*\)'/\1/p")"
  if [[ "$status" == "$expected_status" && "$code" -eq "$expected_code" ]]; then
    pass "$label"
  else
    fail "$label" "expected STATUS=$expected_status code=$expected_code, got STATUS=$status code=$code; out=$out"
  fi
}

# 1. latest 解析到最高语义标签（v3.12.0，而非字典序或 v3.8.3）。
expect_status latest-picks-highest-semver upgrade-available 0 \
  check --repo "$work" --ref latest --installed 3.11.1
out="$(run_meta check --repo "$work" --ref latest --installed 3.11.1)"
printf '%s\n' "$out" | grep -q "TARGET_VER='v3.12.0'" && pass latest-target-ver || fail latest-target-ver "$out"

# 2. 已是最新。
expect_status up-to-date up-to-date 0 check --repo "$work" --ref v3.12.0 --installed 3.12.0

# 本地领先：远端最高标签低于本机版本（latest 解析出 v3.8.3，已装 3.11.1）。
old_remote="$TEST_ROOT/old-origin.git"
old_work="$TEST_ROOT/old-work"
git init -q --bare "$old_remote"
git init -q "$old_work"
git -C "$old_work" config user.email test@example.com
git -C "$old_work" config user.name test
printf '3.8.3\n' >"$old_work/VERSION"
git -C "$old_work" add VERSION
git -C "$old_work" commit -q -m v383
git -C "$old_work" tag v3.8.3
git -C "$old_work" remote add origin "$old_remote"
git -C "$old_work" push -q origin HEAD:main
git -C "$old_work" push -q origin --tags
expect_status ahead ahead 0 check --repo "$old_work" --ref latest --installed 3.11.1

# 3. 不存在的标签必须非零（旧实现误报成功）。
expect_status tag-not-found tag-not-found 3 check --repo "$work" --ref v9.9.9 --installed 3.11.1

# 4. 远端不可达必须非零（旧实现误报「尚无标签」并返回 0）。
# 用有效 git 仓但 origin 指向不存在路径，避免邻近同名目录被误当作远端。
broken="$TEST_ROOT/broken"
git init -q "$broken"
git -C "$broken" config user.email test@example.com
git -C "$broken" config user.name test
printf '3.11.1\n' >"$broken/VERSION"
git -C "$broken" add VERSION
git -C "$broken" commit -q -m init
git -C "$broken" remote add origin "$TEST_ROOT/no-such-origin"
expect_status remote-unreachable remote-unreachable 2 \
  check --repo "$broken" --ref latest --installed 3.11.1

# 5. 执行更新时隐式降级一律拒绝（check 只报告 ahead，resolve 才拒绝）。
expect_status resolve-downgrade-refused downgrade-refused 4 \
  resolve --repo "$work" --ref v3.8.3 --installed 3.11.1
expect_status resolve-latest-downgrade-refused downgrade-refused 4 \
  resolve --repo "$old_work" --ref latest --installed 3.11.1

# 6. resolve 输出的目标 SHA 与远端标签一致，检查与执行同源。
out="$(run_meta resolve --repo "$work" --ref latest --installed 3.11.1)"
tag_sha="$(git -C "$work" rev-parse v3.12.0^{commit})"
meta_sha="$(printf '%s\n' "$out" | sed -n "s/^TARGET_SHA='\(.*\)'/\1/p")"
[[ "$meta_sha" == "$tag_sha" ]] && pass resolve-sha-matches-tag || fail resolve-sha-matches-tag "meta=$meta_sha tag=$tag_sha"

# 7. 非法 ref 失败关闭。
expect_status invalid-ref invalid-ref 2 check --repo "$work" --ref=--evil --installed 3.11.1

if (( failures > 0 )); then
  printf '%d release-meta check(s) failed.\n' "$failures" >&2
  exit 1
fi
printf 'All release-meta checks passed.\n'
