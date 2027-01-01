"""Create a private Center environment file, refusing to overwrite existing keys."""

import argparse
import base64
import getpass
import os
import secrets
import shlex
from pathlib import Path
from urllib.parse import urlsplit


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--url", required=True)
    parser.add_argument("--engine", choices=("kiri", "docker"))
    parser.add_argument(
        "--compose",
        action="store_true",
        help="Generate Docker Compose settings and a new local database password",
    )
    args = parser.parse_args()
    try:
        u = urlsplit(args.url)
        port = u.port
    except ValueError as e:
        raise SystemExit("请输入 HTTPS 根地址") from e
    if (
        u.scheme != "https"
        or not u.hostname
        or u.query
        or u.fragment
        or u.username is not None
        or port == 0
        or any(c.isspace() or c in "\\?#" or ord(c) < 32 for c in args.url)
        or u.path not in ("", "/")
    ):
        raise SystemExit("请输入 HTTPS 根地址")
    if args.compose and args.engine == "kiri":
        parser.error("--compose requires Docker Engine")
    if args.compose:
        connection = dict(
            POSTGRES_PASSWORD=secrets.token_urlsafe(32),
            ROOM_NODE_TOKEN="",
            ROOM_DATA="/var/lib/room-node",
            ROOM_IMAGE_TAG="dev",
            MEMORY_MIB="640",
            CPU_MILLIS="1000",
        )
    else:
        dsn = getpass.getpass("PostgreSQL URL（输入不回显） ")
        if not dsn.startswith(("postgresql://", "postgres://")) or any(c in dsn for c in "\n\r\0"):
            raise SystemExit("需要 PostgreSQL URL")
        connection = dict(DATABASE_URL=dsn)
    values = dict(
        ROOM_ENGINE="docker" if args.compose else args.engine or "kiri",
        **connection,
        PUBLIC_URL=args.url.rstrip("/"),
        ADMIN_TOKEN=secrets.token_urlsafe(32),
        CENTER_KEY=base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
        ENABLE_LIVE_SEND="0",
        IDLE_SECONDS="600",
        DEDUP_SECONDS="3",
    )
    with os.fdopen(
        os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w"
    ) as target:
        for k, v in values.items():
            target.write(f"{k}={shlex.quote(v) if v else v}\n")
    print("配置已生成，请保管好文件和加密密钥。")


if __name__ == "__main__":
    main()
