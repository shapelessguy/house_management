#!/bin/sh
# Builds the rclone that Earth sync runs (Sync.kt) into
# app/src/main/jniLibs/arm64-v8a/librclone.so, where the APK picks it up.
#
# A slim rclone: only the local disk, WebDAV and bisync, so it is a fraction
# of the full one (which carries ~70 storage services). Built for Android
# itself (GOOS=android), not plain Linux: a Linux build can be killed by
# Android's system-call filter.
#
# Needs Go (https://go.dev/dl/). Without cgo by default; if that build
# doesn't run on a phone, set ANDROID_NDK_HOME to build with the NDK's
# compiler instead.
#
#   scripts/build_rclone.sh            # the version below
#   RCLONE_VERSION=v1.77.0 scripts/build_rclone.sh
set -eu

RCLONE_VERSION="${RCLONE_VERSION:-v1.76.0}"
here="$(cd "$(dirname "$0")/.." && pwd)"
out="$here/app/src/main/jniLibs/arm64-v8a"
work="${TMPDIR:-/tmp}/cyan-rclone-build"

command -v go >/dev/null 2>&1 || PATH="$HOME/.local/go/bin:$PATH"
command -v go >/dev/null 2>&1 || { echo "Go is not installed (https://go.dev/dl/)" >&2; exit 1; }

rm -rf "$work"; mkdir -p "$work" "$out"
cd "$work"
cat > main.go <<'GO'
// rclone with only what Earth sync uses.
package main

import (
	"github.com/rclone/rclone/cmd"
	_ "github.com/rclone/rclone/backend/local"
	_ "github.com/rclone/rclone/backend/webdav"
	_ "github.com/rclone/rclone/cmd/bisync"
	_ "github.com/rclone/rclone/cmd/version"
)

func main() { cmd.Main() }
GO
go mod init cyanrclone >/dev/null 2>&1
go get "github.com/rclone/rclone@$RCLONE_VERSION"
go mod tidy

ldflags="-s -w -X github.com/rclone/rclone/fs.Version=$RCLONE_VERSION-cyan"
if [ -n "${ANDROID_NDK_HOME:-}" ]; then
    cc="$(ls "$ANDROID_NDK_HOME"/toolchains/llvm/prebuilt/*/bin/aarch64-linux-android29-clang | head -1)"
    CGO_ENABLED=1 CC="$cc" GOOS=android GOARCH=arm64 go build -trimpath -ldflags "$ldflags" -o rclone .
else
    CGO_ENABLED=0 GOOS=android GOARCH=arm64 go build -trimpath -ldflags "$ldflags" -o rclone .
fi
cp rclone "$out/librclone.so"
ls -lh "$out/librclone.so"
