import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

os.environ["SEEDTRIAL_DB"] = str(ROOT / "data" / "test_seedtrial.db")
os.environ["SEEDTRIAL_STATIC"] = str(ROOT / "frontend")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db = tmp_path / "t.db"
    monkeypatch.setenv("SEEDTRIAL_DB", str(db))
    import db as dbmod
    import app as appmod

    dbmod.DB_PATH = db
    dbmod.init_db(force=True)
    with TestClient(appmod.app) as c:
        yield c


@pytest.fixture()
def token(client):
    r = client.post("/api/auth/login", json={"username": "dispatcher", "password": "seedtrial"})
    assert r.status_code == 200
    return r.json()["token"]


@pytest.fixture()
def auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def two_dispatchers(client, auth):
    """夹具「双会话败方仍写出正式证」：同一审定调度权限下的两名持证人。

    A 与 B 是两个独立令牌（均为 dispatcher 角色），用于复现
    「双人同抢 cert:季:品种，败方仍写入正式证」。两令牌都带审定调度权限，
    故角色层无法区分持锁人；持锁关系只能靠服务端锁表判定。
    """
    import auth as authmod

    token_b = authmod.issue_token("dispatcher2", "dispatcher")
    sessions = {
        "a": {"Authorization": auth["Authorization"]},
        "b": {"Authorization": f"Bearer {token_b}"},
    }
    assert sessions["a"] != sessions["b"]
    return sessions
