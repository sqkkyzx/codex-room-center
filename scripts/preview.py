"""Local, disposable console. No Kiri socket, no model key and no sender."""

import argparse
import os
import tempfile
from pathlib import Path

import pgserver
from aiohttp import web
from cryptography.fernet import Fernet

from roomcenter.core import Config, issue
from roomcenter.server import app
from scripts.demo import start_demo
from scripts.frontend import ensure_frontend


def main():
    if os.geteuid() == 0:
        raise SystemExit("预览请使用普通用户运行。")
    parser = argparse.ArgumentParser(description="在本机启动临时控制台")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--demo", action="store_true", help="加载虚构群会话和示例活动")
    args = parser.parse_args()
    ensure_frontend()
    with tempfile.TemporaryDirectory(dir="/tmp") as root:
        pg = pgserver.get_server(Path(root) / "pg")
        try:
            address = f"http://127.0.0.1:{args.port}"
            cfg = Config(
                pg.get_uri(),
                issue(),
                Fernet.generate_key().decode(),
                address,
                live=False,
                worktool="http://127.0.0.1:1",
                responses="http://127.0.0.1:1",
                dispatcher=False,
            )
            print("临时预览，关闭后删除数据。只填写模拟数据。", flush=True)
            print("本机地址", address, flush=True)
            print("一次性管理密钥", cfg.admin, flush=True)
            console = app(cfg)
            if args.demo:
                console.on_startup.append(start_demo)
            web.run_app(console, host="127.0.0.1", port=args.port, access_log=None, print=None)
        finally:
            pg.cleanup()


if __name__ == "__main__":
    main()
