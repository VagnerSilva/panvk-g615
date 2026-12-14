#!/bin/sh
# Fetch the official Android NDK r31-beta1 for Linux (legacy r30 for macOS).
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$ROOT/work"
VERSION="31.0.16996043"
RELEASE="r31-beta1"
REVISION="$VERSION-beta1"

case "$(uname -s)-$(uname -m)" in
  Linux-x86_64)
    PREBUILT="linux-x86_64"
    SHA1="2447e89ff0cba8cfd78a8d9cc5030a8fb9c20c40"
    ;;
  Linux-aarch64|Linux-arm64)
    PREBUILT="linux-arm64"
    SHA1="be1d2d5505fcee614bb81e43b77abf06b8751be3"
    ;;
  Darwin-x86_64|Darwin-arm64)
    VERSION="30.0.16248370"
    RELEASE="r30"
    REVISION="$VERSION"
    PREBUILT="darwin-x86_64"
    SHA1="c060be96767eefbb8e0a27796d6f43115fc1a0c4"
    ;;
  *)
    echo "ERROR: unsupported NDK host; use Linux x86_64/ARM64 or macOS Intel/Apple Silicon" >&2
    exit 1
    ;;
esac
case "$PREBUILT" in
  darwin-*) ARCHIVE="android-ndk-$RELEASE-darwin.zip";;
  *) ARCHIVE="android-ndk-$RELEASE-$PREBUILT.zip";;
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
  awk -v revision="$REVISION" \
    '$1 == "Pkg.Revision" && $2 == "=" && $3 == revision { found = 1 } END { exit !found }' \
    "$1/source.properties" || return 1
  [ -x "$1/toolchains/llvm/prebuilt/$PREBUILT/bin/aarch64-linux-android29-clang" ]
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

SOURCE="$STAGE/android-ndk-$RELEASE"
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
