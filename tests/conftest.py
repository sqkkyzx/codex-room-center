import tempfile
from pathlib import Path

import pgserver
import pytest
from aiohttp.test_utils import TestClient, TestServer
from cryptography.fernet import Fernet

from roomcenter.core import Config, issue
from roomcenter.server import app


@pytest.fixture(scope="session")
def postgres():
    with tempfile.TemporaryDirectory(dir="/tmp") as root:
        s = pgserver.get_server(Path(root) / "pg")
        try:
            yield s.get_uri()
        finally:
            s.cleanup()


@pytest.fixture
async def client(postgres):
    cfg = Config(
        postgres,
        issue(),
        Fernet.generate_key().decode(),
        "http://localhost",
        live=True,
        dispatcher=False,
    )
    async with TestClient(TestServer(app(cfg))) as api:
        from roomcenter.core import STORE

        async with api.app[STORE].db.connection() as c:
            await c.execute("TRUNCATE tenants, nodes, audit CASCADE")
        yield api
