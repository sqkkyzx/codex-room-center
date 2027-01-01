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
