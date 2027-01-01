"""Build the console for local preview and Linux packaging. No Node.js in the image."""

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
STATIC = ROOT / "roomcenter" / "static"
ASSETS = ("app.js", "style.css", "app.js.gz", "style.css.gz", "notices.txt")
STAMP = STATIC / ".web-version"


def source_version() -> str:
    files = [
        WEB / name for name in ("package.json", "package-lock.json", "build.mjs", "tsconfig.json")
    ]
    for folder in ("src", "licenses"):
        files.extend(path for path in (WEB / folder).rglob("*") if path.is_file())
    digest = hashlib.sha256()
    for path in sorted(files):
        digest.update(path.relative_to(WEB).as_posix().encode())
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def ensure_frontend(*, rebuild=False):
    version = source_version()
    if (
        not rebuild
        and STAMP.is_file()
        and STAMP.read_text().strip() == version
        and all((STATIC / filename).is_file() for filename in ASSETS)
    ):
        return
    npm = shutil.which("npm")
    if not npm:
        raise SystemExit("首次从源码构建控制台需要 Node.js 22+ 和 npm。")
    for command in (["ci", "--ignore-scripts", "--no-fund", "--no-audit"], ["run", "build"]):
        subprocess.run([npm, *command], cwd=WEB, check=True, stdout=sys.stderr)
    STAMP.write_text(version + "\n")


if __name__ == "__main__":
    ensure_frontend(rebuild=True)
