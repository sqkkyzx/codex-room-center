#!/usr/bin/env bash
# Assemble local Linux images. No engine socket, registry credentials or pushes.
set -euo pipefail
umask 022
cd "$(dirname "$0")/.."
BASE="mirror.gcr.io/library/python@sha256:139b4d7d7a59d354cc889099e972f4b3e1652b71ee03209024e74c76660d8ac7"
TAG="${1:-dev}"
[[ "$TAG" =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$ ]] || exit 2
test "$(uname -sm)" = "Linux x86_64"
command -v crane >/dev/null
command -v uv >/dev/null
test "$(codex --version)" = "codex-cli 0.177.4"
python3 -m scripts.frontend
out="$PWD/dist"
mkdir -p "$out"
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
uv export --frozen --no-dev --no-emit-project -o "$tmp/requirements.txt" >/dev/null
layer="$tmp/fs"
mkdir -p "$layer/opt/room"
uv pip install --python 3.12 --only-binary :all: --require-hashes --no-deps --target "$layer/opt/lib" -r "$tmp/requirements.txt"
make_image() {
    local role="$1" module="$2"
    chmod -R a+rX,go-w "$layer/opt"
    tar --sort=name --mtime=@0 --numeric-owner --owner=0 --group=0 \
        --exclude=__pycache__ --exclude='*.pyc' -C "$layer" -cf "$tmp/layer.tar" opt
    crane mutate --platform linux/amd64 "$BASE" --append "$tmp/layer.tar" \
        --workdir /opt/room --env PYTHONPATH=/opt/lib --env PYTHONDONTWRITEBYTECODE=1 \
        --env PATH=/opt/bin:/usr/local/bin:/usr/bin:/bin --env PYTHONUNBUFFERED=1 --user 10001:10001 --entrypoint /usr/local/bin/python --cmd="-m,$module" \
        --tag "localhost/room-$role:$TAG" --output "$out/room-$role.tar"
}
# The optional Compose node runs the same image with a separate entry point and permissions.
mkdir -p "$layer/opt/room/roomcenter/static" "$layer/opt/room/node"
cp node/*.py "$layer/opt/room/node/"
cp roomcenter/*.py roomcenter/schema.sql "$layer/opt/room/roomcenter/"
cp roomcenter/static/{app.js,app.js.gz,index.html,style.css,style.css.gz,mark.svg,notices.txt} "$layer/opt/room/roomcenter/static/"
make_image center roomcenter
rm -rf "$layer/opt/room/roomcenter" "$layer/opt/room/node"
mkdir -p "$layer/opt/room/runtime"
cp runtime/*.py "$layer/opt/room/runtime/"
for skill in room-chat weixin-direct; do
    dest="$layer/opt/room/runtime/.agents/skills/$skill"
    mkdir -p "$dest"
    cp "runtime/.agents/skills/$skill/SKILL.md" "$dest/"
done
mkdir -p "$layer/opt/bin"
install -m 755 "$(command -v codex)" "$layer/opt/bin/codex"
make_image runtime runtime.worker
(cd "$out" && sha256sum room-center.tar room-runtime.tar > SHA256SUMS)
