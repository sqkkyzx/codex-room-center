"""Center-side routing. Credentials never enter room containers or URLs."""

import ipaddress
import re
import socket
from urllib.parse import urlsplit

from aiohttp import web

DEFAULT_BASE = "https://api.openai.com/v1"


def public_ip(host):
    address = ipaddress.ip_address(host)
    if getattr(address, "ipv4_mapped", None):
        address = address.ipv4_mapped
    return address.is_global and not address.is_multicast and not address.is_reserved


def public_socket(addr_info):
    """Apply policy to the actual socket address selected by aiohttp, including DNS results."""
    family, kind, proto, _, address = addr_info
    if not public_ip(address[0]):
        raise OSError("Non-public model endpoint")
    return socket.socket(family, kind, proto)


def normalize_base(raw):
    error = web.HTTPBadRequest(text="请填写有效的 Base URL，不要包含密钥、参数或片段")
    if not raw or not raw.isascii() or re.search(r"[\x00-\x20\\?#%@\x7f]", raw):
        raise error
    try:
        parsed = urlsplit(raw)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        raise error from None
    if (
        not host
        or parsed.scheme not in ("https", "http")
        or port == 0
        or parsed.netloc.endswith(":")
    ):
        raise error
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        if not re.fullmatch(r"[a-z0-9.-]+", host) or ".." in host:
            raise error from None
    else:
        host = f"[{addr}]" if addr.version == 6 else str(addr)
    path = parsed.path.rstrip("/")
    if not re.fullmatch(r"(?:/[a-zA-Z0-9._~-]+)*", path) or any(
        x in (".", "..") for x in path.split("/")
    ):
        raise error
    path = path.removesuffix("/responses")
    suffix = (
        f":{port}" if port and (parsed.scheme, port) not in (("https", 443), ("http", 80)) else ""
    )
    return f"{parsed.scheme}://{host}{suffix}{path}"


def validate_base(cfg, raw):
    url = normalize_base(raw)
    if url in cfg.model_base_urls:
        return url
    if cfg.model_base_urls:
        raise web.HTTPBadRequest(text="此地址未列入平台允许的模型服务")
    host = urlsplit(url).hostname
    try:
        allowed = public_ip(host)
    except ValueError:
        allowed = "." in host and not host.rstrip(".").endswith(
            (".local", ".localhost", ".internal")
        )
    if not allowed or not url.startswith("https://"):
        raise web.HTTPBadRequest(
            text="默认仅允许公网 HTTPS，内网网关需由部署者配置 MODEL_BASE_URLS"
        )
    return url


def endpoint(store, base, route):
    base = validate_base(store.cfg, base)
    if base == DEFAULT_BASE and route == "responses" and store.cfg.responses:
        # Local integration tests override this endpoint with a scripted SSE service.
        return store.client, store.cfg.responses
    client = store.client if base in store.cfg.model_base_urls else store.public_client
    return client, f"{base}/{route}"
