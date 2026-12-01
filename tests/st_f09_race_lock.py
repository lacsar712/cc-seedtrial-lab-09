"""失败测（seedtrial-09 并发段）：两路抢「证锁互斥」，败阵者不得占正式栏。

占用键固定为「证锁互斥」的本域落地形态：cert:<season>:<variety>。
本测只记争用痕事实，正式证位禁写由写口事务兜底；
争用痕迹与正式证须同事务口径，不允许只改锁页颜色。
"""
from __future__ import annotations

import threading


def _formal_rows(client, auth, season_id: int) -> list[dict]:
    items = client.get(
        f"/api/certificates?season_id={season_id}", headers=auth
    ).json()["items"]
    return [c for c in items if c.get("cert_kind") == "formal"]


def test_two_racers_only_holder_lands_formal(client, auth, two_dispatchers):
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
    before = len(_formal_rows(client, auth, sid))

    results: dict[str, object] = {}
    barrier = threading.Barrier(2)

    def race(name: str, headers: dict):
        barrier.wait()
        acq = client.post(
            "/api/locks/acquire",
            headers=headers,
            json={"lock_key": lock_key, "ttl_seconds": 300},
        )
        results[name] = acq.status_code
        if acq.status_code != 200:
            return
        formal = client.post(
            "/api/certificates/post_formal",
            headers=headers,
            json={"season_id": sid, "variety_id": vid, "conclusion": "予以审定通过"},
        )
        results[f"{name}_formal"] = formal.status_code

    threads = [
        threading.Thread(target=race, args=("a", two_dispatchers["a"])),
        threading.Thread(target=race, args=("b", two_dispatchers["b"])),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    acq_codes = sorted([results.get("a"), results.get("b")])
    assert acq_codes == [200, 409], f"两路争用须一胜一败，实得 {results}"

    after = _formal_rows(client, auth, sid)
    assert len(after) == before + 1, "只有持锁方可以落一笔正式证"
    winners = {results.get("a_formal"), results.get("b_formal")} - {None}
    assert 200 in winners
    assert set(winners) <= {200}, "败方若走到写口也必须是 409 被拒：须先争用成功"
