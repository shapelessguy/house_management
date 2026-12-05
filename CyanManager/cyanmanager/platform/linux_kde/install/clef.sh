#!/usr/bin/env bash
# llama-server with CUDA, from llama.cpp's own releases (the distributions' packages are built
# for the CPU or AMD): the newest build for the highest CUDA the NVIDIA driver supports, with
# its CUDA runtime, unpacked into $CYANMANAGER_TOOLS/llama.
set -euo pipefail
dest="${CYANMANAGER_TOOLS:?run from CyanManager}/llama"

cuda=$(nvidia-smi -q 2>/dev/null | sed -n 's/^ *CUDA \(UMD \)\?Version *: *\([0-9.]*\).*/\2/p' | head -1)
[ -n "$cuda" ] || { echo "no NVIDIA driver (nvidia-smi) found" >&2; exit 1; }
echo "the driver supports CUDA $cuda"

read -r tag bin rt < <(curl -fsSL "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10" | python3 -c '
import json, re, sys
driver = tuple(int(x) for x in sys.argv[1].split("."))
for rel in json.load(sys.stdin):
    names = [a["name"] for a in rel["assets"]]
    builds = []
    for n in names:
        m = re.fullmatch(r"llama-.*-bin-ubuntu-cuda-([\d.]+)-x64\.tar\.gz", n)
        if m and tuple(int(x) for x in m[1].split(".")) <= driver:
            rt = next((r for r in names if r.startswith("cudart-") and f"-cuda-{m[1]}-x64" in r and "ubuntu" in r), "")
            builds.append((tuple(int(x) for x in m[1].split(".")), n, rt))
    if builds:
        _, n, rt = max(builds)
        print(rel["tag_name"], n, rt or "-")
        break
' "$cuda")
[ -n "${tag:-}" ] || { echo "no llama.cpp release has a Linux CUDA build for CUDA $cuda" >&2; exit 1; }

url="https://github.com/ggml-org/llama.cpp/releases/download/$tag"
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
echo "downloading $bin"
curl -fsSL -o "$tmp/bin.tar.gz" "$url/$bin"
[ "$rt" = "-" ] || { echo "downloading $rt"; curl -fsSL -o "$tmp/rt.tar.gz" "$url/$rt"; }

rm -rf "$dest.new"; mkdir -p "$dest.new"
tar -xzf "$tmp/bin.tar.gz" -C "$dest.new" --strip-components=1
[ "$rt" = "-" ] || tar -xzf "$tmp/rt.tar.gz" -C "$dest.new" --strip-components=1
"$dest.new/llama-server" --version >/dev/null 2>&1 || LD_LIBRARY_PATH="$dest.new" "$dest.new/llama-server" --version
rm -rf "$dest"; mv "$dest.new" "$dest"
echo "llama-server $tag in $dest"
