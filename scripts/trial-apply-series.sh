#!/bin/sh
set -eu

LC_ALL=C
export LC_ALL

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd -P)"
MESA=""
LOG=""
SOURCE_PIN=""
PATCH_ROOT="${PANVK_PATCH_ROOT:-$ROOT/patches}"

usage() {
  echo "usage: $0 --mesa <disposable-git-tree> --log <new-log-file> [--source-pin <commit>]" >&2
  exit 2
}

fail() {
  echo "error: $*" >&2
  exit 2
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --mesa)
      [ "$#" -ge 2 ] || usage
      MESA=$2
      shift 2
      ;;
    --log)
      [ "$#" -ge 2 ] || usage
      LOG=$2
      shift 2
      ;;
    --source-pin)
      [ "$#" -ge 2 ] || usage
      SOURCE_PIN=$2
      shift 2
      ;;
    *)
      usage
      ;;
  esac
done

[ -n "$MESA" ] && [ -n "$LOG" ] || usage
[ -d "$PATCH_ROOT" ] || fail "patch root does not exist: $PATCH_ROOT"
[ -d "$MESA" ] || fail "Mesa tree does not exist: $MESA"

MESA="$(CDPATH= cd -- "$MESA" && pwd -P)" || fail "cannot resolve Mesa tree"
GIT_ROOT="$(git -C "$MESA" rev-parse --show-toplevel 2>/dev/null)" ||
  fail "Mesa path is not a git worktree"
GIT_ROOT="$(CDPATH= cd -- "$GIT_ROOT" && pwd -P)" ||
  fail "cannot resolve git worktree root"
[ "$MESA" = "$GIT_ROOT" ] || fail "--mesa must name the git worktree root"

LOG_PARENT="$(dirname -- "$LOG")"
[ -d "$LOG_PARENT" ] || fail "log directory does not exist: $LOG_PARENT"
LOG_PARENT="$(CDPATH= cd -- "$LOG_PARENT" && pwd -P)" ||
  fail "cannot resolve log directory"
LOG="$LOG_PARENT/$(basename -- "$LOG")"

if ! python3 - "$MESA" "$LOG" "${HOME:-}" "${COPILOT_SESSION_DIR:-}" <<'PY'
import os
import sys

mesa, log, home, session_dir = sys.argv[1:]
tmp = os.path.realpath("/tmp")
allowed = [tmp]
if home:
    allowed.append(os.path.realpath(os.path.join(home, ".copilot", "session-state")))
if session_dir:
    allowed.append(os.path.realpath(session_dir))

def inside(path, root):
    try:
        return os.path.commonpath((path, root)) == root
    except ValueError:
        return False

mesa_real = os.path.realpath(mesa)
if not any(inside(mesa_real, root) for root in allowed):
    sys.exit(1)
if os.path.lexists(log):
    sys.exit(1)
PY
then
  fail "Mesa tree and log must be in /tmp or a Copilot session directory"
fi

STATUS="$(git -C "$MESA" status --porcelain --untracked-files=all --ignored=matching)" ||
  fail "cannot inspect Mesa tree"
[ -z "$STATUS" ] || fail "Mesa tree must be clean (including untracked and ignored files)"

if [ "$(git -C "$MESA" rev-parse --is-shallow-repository)" = true ]; then
  if [ -z "$SOURCE_PIN" ]; then
    PIN="$(python3 - "$ROOT/sources.lock" <<'PY'
import json
import sys

print(json.load(open(sys.argv[1], encoding="utf-8"))["mesaCommit"])
PY
)" ||
      fail "cannot read Mesa pin from sources.lock"
  else
    PIN=$SOURCE_PIN
  fi
  case "$PIN" in
    *[!0-9a-fA-F]*|'')
      fail "source pin must be a commit hash"
      ;;
  esac
  [ "${#PIN}" -eq 40 ] || [ "${#PIN}" -eq 64 ] ||
    fail "source pin must be a 40- or 64-character commit hash"
  if ! git -C "$MESA" cat-file -e "$PIN^{commit}" 2>/dev/null ||
    ! git -C "$MESA" merge-base --is-ancestor "$PIN" HEAD 2>/dev/null; then
    fail "shallow Mesa tree does not prove current pin $PIN is an ancestor"
  fi
fi

SERIES="$(python3 - "$ROOT/scripts/apply-patches.sh" <<'PY'
import re
import sys

text = open(sys.argv[1], encoding="utf-8").read()
base = re.search(r'(?m)^SERIES="([^"]+)"$', text)
extension = re.search(r'(?m)^SERIES="\$SERIES ([^"]+)"$', text)
if not base or not extension:
    sys.exit("cannot extract patch families from apply-patches.sh")
print(" ".join((base.group(1) + " " + extension.group(1)).split()))
PY
)" || fail "cannot extract patch family order from apply-patches.sh"

SYNC_FILTER="$(python3 - "$ROOT/scripts/apply-patches.sh" <<'PY'
import re
import sys

text = open(sys.argv[1], encoding="utf-8").read()
block = re.search(
    r'case "\$\(basename "\$p"\)" in(.*?)\n\s*\*\)\s*continue',
    text,
    re.S,
)
if not block:
    sys.exit("cannot extract experimental-kbase-sync filter from apply-patches.sh")
names = re.findall(r'[A-Za-z0-9._-]+\.patch', block.group(1))
if not names:
    sys.exit("experimental-kbase-sync filter is empty")
print("\n".join(names))
PY
)" || fail "cannot extract experimental patch filter from apply-patches.sh"

set -C
: > "$LOG" || fail "cannot create new log file: $LOG"
set +C
exec 3>>"$LOG"

emit() {
  printf '%s\n' "$1"
  printf '%s\n' "$1" >&3
}

ok=0
offset=0
failed=0
cascade=0
failed_created_files=""

for family in $SERIES; do
  for patch_file in "$PATCH_ROOT/$family"/*.patch; do
    [ -f "$patch_file" ] || continue
    patch_name="$(basename -- "$patch_file")"
    if [ "$family" = experimental-kbase-sync ] &&
      ! printf '%s\n' "$SYNC_FILTER" | grep -Fxq "$patch_name"; then
      continue
    fi

    status=""
    verbose=""
    recount=""
    if ! git -C "$MESA" apply --check "$patch_file" >/dev/null 2>&1; then
      recount=--recount
    fi

    if [ -n "$recount" ]; then
      if verbose="$(git -C "$MESA" apply --recount --check -v "$patch_file" 2>&1)"; then
        :
      else
        # Git can reject a moved hunk unless the diagnostic retry allows it;
        # accept that retry only when Git explicitly reports the offset.
        if offset_verbose="$(git -C "$MESA" apply --recount --unidiff-zero --check -v "$patch_file" 2>&1)" &&
          printf '%s\n' "$offset_verbose" | grep -qiE 'offset|fuzz'; then
          status=OFFSET
          verbose=$offset_verbose
          recount="--recount --unidiff-zero"
        else
          status=FAIL
        fi
      fi
    else
      if verbose="$(git -C "$MESA" apply --check -v "$patch_file" 2>&1)"; then
        :
      else
        status=FAIL
      fi
    fi

    if [ "${status:-}" != FAIL ]; then
      if [ "$status" != OFFSET ]; then
        status=OK
        case "$verbose" in
          *[Oo][Ff][Ff][Ss][Ee][Tt]*|*[Ff][Uu][Zz][Zz]*)
            status=OFFSET
            ;;
        esac
      fi

      if [ "$recount" = "--recount --unidiff-zero" ]; then
        if ! git -C "$MESA" apply --recount --unidiff-zero "$patch_file" >/dev/null 2>&1; then
          status=FAIL
        fi
      elif [ -n "$recount" ]; then
        if ! git -C "$MESA" apply --recount "$patch_file" >/dev/null 2>&1; then
          status=FAIL
        fi
      elif ! git -C "$MESA" apply "$patch_file" >/dev/null 2>&1; then
        status=FAIL
      fi
    fi

    if [ "$status" = FAIL ]; then
      error="${verbose:-}"
      is_cascade=false
      missing_files="$(printf '%s\n' "$error" |
        sed -n 's/^error: \(.*\): No such file or directory$/\1/p')"
      if [ -n "$missing_files" ]; then
        while IFS= read -r created_file; do
          [ -n "$created_file" ] || continue
          while IFS= read -r missing_file; do
            [ -n "$missing_file" ] || continue
            if [ "$missing_file" = "$created_file" ]; then
              is_cascade=true
            fi
          done <<EOF
$missing_files
EOF
        done <<EOF
$failed_created_files
EOF
      fi

      if [ "$is_cascade" = true ]; then
        status=FAIL-CASCADE
        cascade=$((cascade + 1))
      else
        failed=$((failed + 1))
      fi

      new_files="$(awk '
        /^new file mode / { new_file = 1; next }
        new_file && /^\+\+\+ b\// {
          print substr($0, 7)
          new_file = 0
        }
      ' "$patch_file")"
      if [ -n "$new_files" ]; then
        failed_created_files="${failed_created_files}
$new_files"
      fi
    else
      case "$status" in
        OK) ok=$((ok + 1)) ;;
        OFFSET) offset=$((offset + 1)) ;;
      esac
    fi

    detail="$(printf '%s\n' "${verbose:-}" |
      sed -n 's/^error: patch failed: \(.*:[0-9][0-9]*\)$/\1/p' |
      sed -n '1p')"
    if [ -n "$detail" ]; then
      emit "$status $family/$patch_name :: $detail"
    else
      emit "$status $family/$patch_name"
    fi
  done

  files_dir="$PATCH_ROOT/$family/files"
  if [ -d "$files_dir" ]; then
    archive="$(mktemp /tmp/panvk-trial-files.XXXXXX)" ||
      fail "cannot create temporary family-files archive"
    if ! (cd "$files_dir" && find . -type f ! -name README -print0 |
      tar --null -cf "$archive" -T -); then
      rm -f "$archive"
      fail "cannot archive $family/files"
    fi
    if ! tar -xf "$archive" -C "$MESA"; then
      rm -f "$archive"
      fail "cannot copy $family/files into Mesa tree"
    fi
    rm -f "$archive"
  fi
done

emit "SUMMARY ok=$ok offset=$offset fail=$failed cascade=$cascade"
