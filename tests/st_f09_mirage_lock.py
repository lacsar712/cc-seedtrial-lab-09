"""失败测乙（seedtrial-09）：争用锁页把败方写入映成持锁成功假绿。

假绿不得由单点救齐：争用锁页的「胜/败」呈现必须读服务端锁表事实，
不得在页面/前端本地把败方写成成功。本测同时盯：
1) 锁页接口对败方的呈现；
2) 败方落正式证的写口不被锁页的「已持锁」假象放行。
"""
from __future__ import annotations

import pytest


def _formal_rows(client, auth, season_id: int) -> list[dict]:
    items = client.get(
        f"/api/certificates?season_id={season_id}", headers=auth
    ).json()["items"]
    return [c for c in items if c.get("cert_kind") == "formal"]


@pytest.fixture()
def contested(client, auth, two_dispatchers):
    seasons = client.get("/api/trials/seasons", headers=auth).json()["items"]
    season = [s for s in seasons if s["code"] == "SQ-2025A"][0]
    varieties = client.get("/api/trials/varieties", headers=auth).json()["items"]
    variety = [v for v in varieties if v["code"] == "VN-RY-01"][0]
    sid, vid = season["id"], variety["id"]
    up = client.post(
        "/api/dus/reviews",
        headers=auth,
        json={
            "season_id": sid,
            "variety_id": vid,
            "specificity": 0.9,
            "uniformity": 0.88,
            "stability": 0.82,
        },
    )
    assert up.status_code == 200
    assert client.post(f"/api/dus/{up.json()['id']}/seal", headers=auth).status_code == 200
    lock_key = f"cert:{sid}:{vid}"
    assert (
        client.post(
            "/api/locks/acquire",
            headers=two_dispatchers["a"],
            json={"lock_key": lock_key, "ttl_seconds": 300},
        ).status_code
        == 200
    )
    lost = client.post(
        "/api/locks/acquire",
        headers=two_dispatchers["b"],
        json={"lock_key": lock_key, "ttl_seconds": 300},
    )
    assert lost.status_code == 409
    return {"sid": sid, "vid": vid, "lock_key": lock_key, **two_dispatchers}


def test_loser_hold_state_is_not_reported_as_success(client, auth, contested):
    """败方自检锁态时不得被映成持锁成功。服务端须给出 holder 与 held_by_me。"""
    c = contested
    r = client.get(
        "/api/locks/hold", headers=c["b"], params={"lock_key": c["lock_key"]}
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["holder"] == "dispatcher", "持有人须为实际持锁者"
    assert body["held_by_me"] is False, "败方必须被判为未持锁，禁止假绿"
    assert body.get("status") in ("held_by_other", "contended"), body


def test_loser_write_through_fails_even_if_lock_page_looks_ok(client, auth, contested):
    """即便争用锁页把接口读成持锁，正式证写口也必须按服务端锁表拒写。"""
    c = contested
    before = _formal_rows(client, auth, c["sid"])
    r = client.post(
        "/api/certificates/post_formal",
        headers=c["b"],
        json={
            "season_id": c["sid"],
            "variety_id": c["vid"],
            "conclusion": "予以审定通过",
        },
    )
    assert r.status_code == 409, "败方写口必须拒，不能靠页面颜色掩盖"
    after = _formal_rows(client, auth, c["sid"])
    assert len(after) == len(before)
