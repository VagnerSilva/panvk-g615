#!/usr/bin/env bash
# Disposable Mesa validation worktrees backed by an existing local Mesa
# repository. Avoids a new Mesa download/clone per correction: each validation
# gets a temporary "validation/<name>" branch in a linked worktree, and only
# that worktree, branch and build directory are removed afterwards.
#
#   mesa-validation-worktree.sh create <name> [--repo DIR] [--base REV]
#                                     [--dir DIR] [--patch FILE]...
#   mesa-validation-worktree.sh remove <name> [--repo DIR] [--dir DIR]
#                                     [--build DIR]... [--discard-untracked]
#                                     [--discard-changes]
#   mesa-validation-worktree.sh list [--repo DIR]
#
# --repo defaults to work/mesa (never modified: no checkout, reset or clean is
# run there). --base defaults to the commit pinned in sources.lock. Patches are
# checked with "git apply --check --whitespace=error" and applied without
# offsets or fuzz. "remove" refuses worktrees with untracked files unless
# --discard-untracked is given, and with tracked changes (applied patches or
# edits) unless --discard-changes is given; preserve them as a patch first.
# Only build directories passed with --build whose meson source directory is
# this worktree are removed.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REPO="$ROOT/work/mesa"
BASE=""
DIR=""
PATCHES=()
BUILDS=()
DISCARD_UNTRACKED=0
DISCARD_CHANGES=0

die() { echo "mesa-validation-worktree: $*" >&2; exit 1; }

[ $# -ge 1 ] || die "usage: $0 create|remove|list ..."
CMD="$1"; shift
NAME=""
if [ "$CMD" != list ]; then
  [ $# -ge 1 ] || die "$CMD: missing <name>"
  NAME="$1"; shift
  [[ "$NAME" =~ ^[A-Za-z0-9._-]+$ ]] || die "invalid name '$NAME'"
fi

while [ $# -gt 0 ]; do
  case "$1" in
    --repo) REPO="$2"; shift 2 ;;
    --base) BASE="$2"; shift 2 ;;
    --dir) DIR="$2"; shift 2 ;;
    --patch) PATCHES+=("$(realpath "$2")"); shift 2 ;;
    --build) BUILDS+=("$2"); shift 2 ;;
    --discard-untracked) DISCARD_UNTRACKED=1; shift ;;
    --discard-changes) DISCARD_CHANGES=1; shift ;;
    *) die "unknown option '$1'" ;;
  esac
done

git -C "$REPO" rev-parse --git-dir >/dev/null 2>&1 || die "not a git repo: $REPO"
REPO="$(cd "$REPO" && pwd)"
BRANCH="validation/$NAME"
[ -n "$DIR" ] || DIR="$ROOT/build/validation/$NAME/mesa"

case "$CMD" in
  list)
    git -C "$REPO" worktree list
    git -C "$REPO" branch --list 'validation/*'
    ;;

  create)
    if [ -z "$BASE" ]; then
      BASE="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["mesaCommit"])' \
        "$ROOT/sources.lock")"
    fi
    [ -n "$BASE" ] || die "no --base and no commit in sources.lock"
    git -C "$REPO" cat-file -e "$BASE^{commit}" 2>/dev/null ||
      die "base $BASE is not available locally; fetch it once in a setup workspace"
    git -C "$REPO" show-ref --verify --quiet "refs/heads/$BRANCH" &&
      die "branch $BRANCH already exists"
    [ ! -e "$DIR" ] || die "$DIR already exists"
    mkdir -p "$(dirname "$DIR")"
    git -C "$REPO" worktree add -b "$BRANCH" "$DIR" "$BASE" >/dev/null
    for p in "${PATCHES[@]}"; do
      git -C "$DIR" apply --check --whitespace=error -v "$p" >/dev/null ||
        die "patch does not apply exactly: $p (worktree kept at $DIR)"
      git -C "$DIR" apply --whitespace=error "$p"
      echo "applied $(sha256sum "$p" | cut -d' ' -f1)  $p"
    done
    echo "worktree=$DIR branch=$BRANCH base=$(git -C "$DIR" rev-parse HEAD)"
    ;;

  remove)
    wt_branch="$(git -C "$REPO" worktree list --porcelain |
      awk -v d="$DIR" '$1=="worktree"{w=($2==d)} w && $1=="branch"{print $2}')"
    [ "$wt_branch" = "refs/heads/$BRANCH" ] ||
      die "$DIR is not a worktree of $REPO on $BRANCH; nothing removed"
    if [ "$DISCARD_UNTRACKED" -eq 0 ] &&
       [ -n "$(git -C "$DIR" ls-files --others --exclude-standard)" ]; then
      die "untracked files in $DIR; preserve them or pass --discard-untracked"
    fi
    if [ "$DISCARD_CHANGES" -eq 0 ] &&
       ! git -C "$DIR" diff --quiet HEAD --; then
      die "tracked changes in $DIR; preserve them as a patch or pass --discard-changes"
    fi
    for b in "${BUILDS[@]}"; do
      [ -d "$b" ] || continue
      [ -f "$b/meson-info/meson-info.json" ] ||
        die "$b is not a meson build directory; nothing removed"
      src="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["directories"]["source"])' \
        "$b/meson-info/meson-info.json")"
      [ "$(realpath "$src")" = "$(realpath "$DIR")" ] ||
        die "$b builds $src, not $DIR; nothing removed"
    done
    for b in "${BUILDS[@]}"; do
      [ -d "$b" ] || continue
      rm -rf -- "$b"
      echo "removed build $b"
    done
    git -C "$REPO" worktree remove --force "$DIR"
    git -C "$REPO" branch -D "$BRANCH" >/dev/null
    rmdir "$(dirname "$DIR")" 2>/dev/null || true
    echo "removed worktree $DIR and branch $BRANCH"
    ;;

  *) die "unknown command '$CMD'" ;;
esac
