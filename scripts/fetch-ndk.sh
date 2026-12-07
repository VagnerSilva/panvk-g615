#!/bin/sh
# Fetch the official Android NDK r30 for Linux or macOS.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$ROOT/work"
VERSION="30.0.16248370"

case "$(uname -s)-$(uname -m)" in
  Linux-x86_64)
    ARCHIVE="android-ndk-r30-linux.zip"
    SHA1="5107f898313790e449e87eee2183d9a20602dee9"
    ;;
  Darwin-x86_64|Darwin-arm64)
    ARCHIVE="android-ndk-r30-darwin.zip"
    SHA1="c060be96767eefbb8e0a27796d6f43115fc1a0c4"
    ;;
  *)
    echo "ERROR: official NDK r30 is supported on Linux x86_64 and macOS Intel/Apple Silicon" >&2
    exit 1
    ;;
esac
URL="https://dl.google.com/android/repository/$ARCHIVE"

while [ "$#" -gt 0 ]; do
  case "$1" in
    --work)
      [ "$#" -ge 2 ] || { echo "ERROR: --work requires a directory" >&2; exit 2; }
      WORK="$2"
      shift 2
      ;;
    *)
      echo "Usage: $0 [--work DIRECTORY]" >&2
      exit 2
      ;;
  esac
done

for tool in curl unzip; do
  command -v "$tool" >/dev/null 2>&1 || {
    echo "ERROR: required tool not found: $tool" >&2
    exit 1
  }
done
if ! command -v sha1sum >/dev/null 2>&1 && ! command -v shasum >/dev/null 2>&1; then
  echo "ERROR: required SHA-1 tool not found: sha1sum or shasum" >&2
  exit 1
fi

DEST="$WORK/ndk/$VERSION"
valid_ndk() {
  [ -f "$1/source.properties" ] || return 1
  grep -Eq '^Pkg\.Revision[[:space:]]*=[[:space:]]*30[.]0[.]16248370[[:space:]]*$' \
    "$1/source.properties" || return 1
  for bin in "$1"/toolchains/llvm/prebuilt/*/bin; do
    [ -x "$bin/aarch64-linux-android29-clang" ] && return 0
  done
  return 1
}

if [ -e "$DEST" ] || [ -L "$DEST" ]; then
  if [ ! -L "$DEST" ] && valid_ndk "$DEST"; then
    echo "OK ndk=$DEST (already installed)"
    exit 0
  fi
  echo "ERROR: existing destination is not the expected NDK: $DEST" >&2
  exit 1
fi

mkdir -p "$WORK/ndk"
STAGE="$(mktemp -d "$WORK/ndk/.fetch-ndk.XXXXXXXX")"
trap 'rm -rf "$STAGE"' EXIT
trap 'exit 1' HUP INT TERM

curl --fail --location --show-error --proto '=https' --proto-redir '=https' \
  --output "$STAGE/$ARCHIVE" "$URL"
if command -v sha1sum >/dev/null 2>&1; then
  printf '%s  %s\n' "$SHA1" "$STAGE/$ARCHIVE" | sha1sum -c -
else
  ACTUAL_SHA1="$(shasum -a 1 "$STAGE/$ARCHIVE" | awk '{print $1}')"
  [ "$ACTUAL_SHA1" = "$SHA1" ] || {
    echo "ERROR: NDK SHA-1 mismatch: expected $SHA1, got $ACTUAL_SHA1" >&2
    exit 1
  }
fi
unzip -q "$STAGE/$ARCHIVE" -d "$STAGE"

SOURCE="$STAGE/android-ndk-r30"
valid_ndk "$SOURCE" || {
  echo "ERROR: downloaded archive does not contain the expected NDK $VERSION" >&2
  exit 1
}
mv -n "$SOURCE" "$DEST"
[ ! -e "$SOURCE" ] || {
  echo "ERROR: destination appeared during installation: $DEST" >&2
  exit 1
}
echo "OK ndk=$DEST"
