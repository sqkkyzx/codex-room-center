"""Local disposable console. Only explicit opt-in enables writing assistance and model lists."""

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


def preview_config(dsn, address, allow_system_model=False):
    return Config(
        dsn,
        issue(),
        Fernet.generate_key().decode(),
        address,
        live=False,
        worktool="http://127.0.0.1:1",
        dispatcher=False,
        allow_room_models=False,
        allow_ilink=False,
        allow_console_models=allow_system_model,
    )


def main():
    if os.geteuid() == 0:
        raise SystemExit("预览请使用普通用户运行。")
    parser = argparse.ArgumentParser(description="在本机启动临时控制台")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--demo", action="store_true", help="加载虚构群会话和示例活动")
    parser.add_argument(
        "--allow-system-model",
        action="store_true",
        help="允许获取模型列表及使用手动配置的系统模型代填，可能产生费用",
    )
    args = parser.parse_args()
    ensure_frontend()
    with tempfile.TemporaryDirectory(dir="/tmp") as root:
        pg = pgserver.get_server(Path(root) / "pg")
        try:
            address = f"http://127.0.0.1:{args.port}"
            cfg = preview_config(pg.get_uri(), address, args.allow_system_model)
            print(
                "临时预览，关闭后删除数据。"
                + (
                    "已允许系统模型代填和模型列表请求，可能产生费用。"
                    if args.allow_system_model
                    else "只填写模拟数据。"
                ),
                flush=True,
            )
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
