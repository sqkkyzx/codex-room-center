import shlex
import stat
import sys
from unittest.mock import AsyncMock

import pytest
from cryptography.fernet import Fernet

from node.__main__ import center_spec, start_center
from node.kiri import EngineError
from scripts import new_config


def test_private_config_roundtrip(tmp_path, monkeypatch, capsys):
    dsn = "postgresql://dbuser:p'ass@db.example.org/room?sslmode=require&connect_timeout=5"
    path = tmp_path / "center.env"
    monkeypatch.setattr(sys, "argv", ["config", str(path), "--url", "https://rooms.example.org/"])
    monkeypatch.setattr(new_config.getpass, "getpass", lambda _prompt: dsn)
    new_config.main()
    saved = path.read_text()
    values = dict(pair.split("=", 1) for pair in shlex.split(saved))
    assert values["DATABASE_URL"] == dsn
    assert values["PUBLIC_URL"] == "https://rooms.example.org"
    assert values["ENABLE_LIVE_SEND"] == "0"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    key, admin = values["CENTER_KEY"], values["ADMIN_TOKEN"]
    assert Fernet(key).decrypt(Fernet(key).encrypt(b"ok")) == b"ok"
    assert admin != key and len(admin) >= 32
    with pytest.raises(FileExistsError):
        new_config.main()
    assert saved == path.read_text()
    assert values["ROOM_ENGINE"] == "kiri"
    other = tmp_path / "docker.env"
    monkeypatch.setattr(
        sys,
        "argv",
        ["config", str(other), "--url", "https://rooms.example.org", "--engine", "docker"],
    )
    new_config.main()
    assert "ROOM_ENGINE=docker" in other.read_text()
    console = str(capsys.readouterr())
    for secret in (key, admin, dsn):
        assert secret not in console


@pytest.mark.parametrize(
    "url",
    [
        "http://rooms.example.org",
        "https://@rooms.example.org",
        "https://host:abc",
        "https://rooms.example.org/tenant",
        "https://rooms.example.org/?debug=1",
        "https://rooms.example.org\n",
    ],
)
def test_public_address_must_be_an_https_origin(url, tmp_path, monkeypatch):
    path = tmp_path / "center.env"
    monkeypatch.setattr(sys, "argv", ["config", str(path), "--url", url])
    with pytest.raises(SystemExit):
        new_config.main()
    assert not path.exists()


async def test_only_explicit_replacement_of_a_managed_center():
    spec = center_spec("localhost/room-center:dev", {}, 8123, "bridge")
    assert spec["HostConfig"]["PortBindings"]["8080/tcp"] == [
        {"HostIp": "127.0.0.1", "HostPort": "8123"}
    ]
    assert "Binds" not in spec["HostConfig"] and spec["HostConfig"]["ReadonlyRootfs"]
    engine = AsyncMock()
    old = {"Id": "existing", "Names": ["/room-center"], "Labels": {}}
    engine.list.return_value = [old]
    with pytest.raises(EngineError):
        await start_center(engine, spec, replace=True)
    old["Labels"] = spec["Labels"]
    with pytest.raises(EngineError):
        await start_center(engine, spec)
    engine.remove.assert_not_awaited()
    engine.create.assert_not_awaited()
    await start_center(engine, spec, replace=True)
    engine.remove.assert_awaited_once_with("existing")
    engine.create.assert_awaited_once_with("room-center", spec)


def test_compose_config_and_boundaries(tmp_path, monkeypatch, capsys):
    from pathlib import Path

    import yaml

    path = tmp_path / "compose.env"
    monkeypatch.setattr(
        sys, "argv", ["config", str(path), "--compose", "--url", "https://rooms.example.org"]
    )
    new_config.main()
    config = dict(line.split("=", 1) for line in path.read_text().splitlines())
    assert config["ROOM_ENGINE"] == "docker" and config["ROOM_NODE_TOKEN"] == ""
    assert config["ENABLE_LIVE_SEND"] == "0" and "DATABASE_URL" not in config
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    keys = {config[name] for name in ("ADMIN_TOKEN", "CENTER_KEY", "POSTGRES_PASSWORD")}
    assert len(keys) == 3 and min(map(len, keys)) >= 32
    assert Fernet(config["CENTER_KEY"]).encrypt(b"ok")
    message = str(capsys.readouterr())
    assert not any(key in message for key in keys)
    with pytest.raises(FileExistsError):
        new_config.main()

    services = yaml.safe_load(Path("deploy/compose.yaml").read_text())["services"]
    center, node, db = (services[key] for key in ("center", "node", "db"))
    assert node["profiles"] == ["node"] and node["environment"]["ROOM_ENGINE"] == "docker"
    assert node["command"] == ["-m", "node", "serve"]
    assert not node.get("privileged") and "ports" not in node
    assert "volumes" not in center and "docker.sock" not in str([center, db])
    assert "ports" not in db and center["ports"][0].startswith("127.0.0.1:")
    assert "ADMIN_TOKEN" not in str(node) and "POSTGRES_PASSWORD" not in str(node)
    assert "ROOM_NODE_TOKEN" not in str(center)
    socket, data = node["volumes"]
    assert socket["target"] == "/var/run/docker.sock" and not socket["bind"]["create_host_path"]
    assert data["source"] == data["target"] == node["environment"]["ROOM_DATA"]
    assert center["read_only"] and center["cap_drop"] == ["ALL"]
