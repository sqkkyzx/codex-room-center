#!/usr/bin/env bash
# Fetch the exact standalone binaries used in CI into the ignored project folder.
set -euo pipefail
cd "$(dirname "$0")/.."
test "$(uname -sm)" = "Linux x86_64" || { echo "Requires Linux x86_64" >&2; exit 1; }
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
mkdir -p .local/bin .local/node
curl -fsSL --max-time 180 --retry 3 -o "$tmp/node.tar.xz" https://nodejs.org/dist/v24.21.0/node-v24.21.0-linux-x64.tar.xz
echo 'fd8e59d5a511510f6a298afb548f18c7d2b1be404d8b4a27d94fbe49f56cb2d6  node.tar.xz' | (cd "$tmp" && sha256sum -c -)
tar -xJf "$tmp/node.tar.xz" -C .local/node --strip-components=1
ln -sfn ../node/bin/node .local/bin/node
ln -sfn ../node/bin/npm .local/bin/npm
.local/bin/node --version
curl -fsSL --max-time 120 --retry 3 -o "$tmp/uv.whl" https://files.pythonhosted.org/packages/83/35/8a0bfb4065abc017dc72f39591683cc9e264e2653cf808338aac4865c063/uv-0.12.20-py3-none-manylinux_2_17_x86_64.manylinux2014_x86_64.whl
echo 'd0837cb0ec80f830198e4a0fe86385e2a8ba8846f066acd243a1c15f4d52ca74  uv.whl' | (cd "$tmp" && sha256sum -c -)
curl -fsSL --max-time 300 --retry 3 -o "$tmp/codex.tgz" https://github.com/openai/codex/releases/download/rust-v0.177.4/codex-x86_64-unknown-linux-musl.tar.gz
echo 'ce7f935d57c42f85e579062da33705e99bd1f88dd174d2abd866db077e63d22c  codex.tgz' | (cd "$tmp" && sha256sum -c -)
tar -xzf "$tmp/codex.tgz" -C "$tmp"
curl -fsSL --max-time 180 --retry 3 -o "$tmp/crane.tgz" https://github.com/google/go-containerregistry/releases/download/v0.22.1/go-containerregistry_Linux_x86_64.tar.gz
echo '0ab7a1d6932a213aed964ce97666c3077fe691c8606413674a8b3e0b9ec4cda0  crane.tgz' | (cd "$tmp" && sha256sum -c -)
tar -xzf "$tmp/crane.tgz" -C "$tmp" crane
python3 -m zipfile -e "$tmp/uv.whl" "$tmp/uv-bin"
uv_bin="$(find "$tmp/uv-bin" -name uv -type f -print -quit)"
install -m 755 "$uv_bin" .local/bin/uv
install -m 755 "$tmp/codex-x86_64-unknown-linux-musl" .local/bin/codex
install -m 755 "$tmp/crane" .local/bin/crane
.local/bin/uv --version
.local/bin/codex --version
.local/bin/crane version
