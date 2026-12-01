"""失败测甲（seedtrial-09）：双会话争抢 cert:季:品种，败方仍插入 formal 审定证。

主链路：争用败方禁写正式证。正确性钉在落库边界：
持锁核验与正式证插入同事务；未持锁则事务失败、正式证表无新行。
本测盯「败方无锁仍写出正式证」这一事故，不允许只改争用锁页成功色交差。
"""
from __future__ import annotations

import pytest


def _pick_season_and_variety(client, auth):
    seasons = client.get("/api/trials/seasons", headers=auth).json()["items"]
    season = [s for s in seasons if s["code"] == "SQ-2025A"][0]
    varieties = client.get("/api/trials/varieties", headers=auth).json()["items"]
    variety = [v for v in varieties if v["code"] == "VN-RY-01"][0]
    return season, variety


def _seal_dus(client, auth, season_id: int, variety_id: int) -> None:
    up = client.post(
        "/api/dus/reviews",
        headers=auth,
        json={
            "season_id": season_id,
            "variety_id": variety_id,
            "specificity": 0.9,
            "uniformity": 0.88,
            "stability": 0.82,
        },
    )
    assert up.status_code == 200, up.text
    seal = client.post(f"/api/dus/{up.json()['id']}/seal", headers=auth)
    assert seal.status_code == 200, seal.text


def _formal_rows(client, auth, season_id: int) -> list[dict]:
    items = client.get(
        f"/api/certificates?season_id={season_id}", headers=auth
    ).json()["items"]
    return [c for c in items if c.get("cert_kind") == "formal"]


def _cert_payload(season_id: int, variety_id: int) -> dict:
    return {
        "season_id": season_id,
        "variety_id": variety_id,
        "conclusion": "予以审定通过",
    }


@pytest.fixture()
def staged_two_sessions(client, auth, two_dispatchers):
    """夹具「双会话败方仍写出正式证」：A 先持锁，B 争用败阵。

    B 与 A 同具审定调度角色，角色层无法拦住 B；能否落正式证只能由
    落库边界的持锁核验决定。
    """
    season, variety = _pick_season_and_variety(client, auth)
    sid, vid = season["id"], variety["id"]
    _seal_dus(client, auth, sid, vid)
    lock_key = f"cert:{sid}:{vid}"

    a = client.post(
        "/api/locks/acquire",
        headers=two_dispatchers["a"],
        json={"lock_key": lock_key, "ttl_seconds": 300},
    )
    assert a.status_code == 200, a.text
    b = client.post(
        "/api/locks/acquire",
        headers=two_dispatchers["b"],
        json={"lock_key": lock_key, "ttl_seconds": 300},
    )
    assert b.status_code == 409, "夹具前提：B 必须是争用败方"
    return {
        "session_id": sid,
        "variety_id": vid,
        "lock_key": lock_key,
        "a": two_dispatchers["a"],
        "b": two_dispatchers["b"],
    }


def test_loser_without_lock_cannot_insert_formal(client, auth, staged_two_sessions):
    """甲：败方无锁仍插入 formal 审定证 → 必须红。"""
    st = staged_two_sessions
    before = _formal_rows(client, auth, st["session_id"])

    loser = client.post(
        "/api/certificates/post_formal",
        headers=st["b"],
        json=_cert_payload(st["session_id"], st["variety_id"]),
    )
    assert loser.status_code == 409, loser.text

    after = _formal_rows(client, auth, st["session_id"])
    assert len(after) == len(before), "败方不得使正式证表增行"
    assert not any(c.get("created_by") == "dispatcher2" for c in after)


def test_loser_attempt_leaves_contention_trace(client, auth, staged_two_sessions):
    """败方只留争用痕：争用痕迹须可见，正式证零增。"""
    st = staged_two_sessions
    client.post(
        "/api/certificates/post_formal",
        headers=st["b"],
        json=_cert_payload(st["session_id"], st["variety_id"]),
    )
    logs = client.get(
        "/api/audit/logs", headers=auth, params={"limit": 100}
    ).json()["items"]
    traces = [
        x for x in logs if "争用" in x["action"] and x["actor"] == "dispatcher2"
    ]
    assert traces, "败方争用须留痕，供操作审计页对照"
    assert any(st["lock_key"] in (x.get("target") or "") for x in traces)


def test_holder_with_lock_can_insert_formal(client, auth, staged_two_sessions):
    """持锁方正式发证仍应成功，且正式证表恰好 +1。"""
    st = staged_two_sessions
    before = _formal_rows(client, auth, st["session_id"])

    winner = client.post(
        "/api/certificates/post_formal",
        headers=st["a"],
        json=_cert_payload(st["session_id"], st["variety_id"]),
    )
    assert winner.status_code == 200, winner.text
    assert winner.json()["formal_after"] == winner.json()["formal_before"] + 1

    after = _formal_rows(client, auth, st["session_id"])
    assert len(after) == len(before) + 1
