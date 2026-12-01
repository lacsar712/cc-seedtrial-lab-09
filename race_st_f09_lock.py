"""并发双请求脚本 race_st_f09_lock（seedtrial-09）。

两路同治并发同抢「证锁互斥」键 ``cert:<season>:<variety>``：
- 一路胜出持锁并可落正式证；
- 败方争用须 409，正式证表零增，且只留争用痕。

用法：
    python3 race_st_f09_lock.py            # 进程内 TestClient（临时库）
    BASE_URL=http://127.0.0.1:12809 TOKEN_A=... TOKEN_B=... \
        python3 race_st_f09_lock.py        # 对已起服务

退出码非 0 表示争用/落库边界失守。
"""
from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))


def _make_inproc_client():
    import tempfile

    tmpdir = tempfile.mkdtemp(prefix="race_f09_")
    os.environ["SEEDTRIAL_DB"] = str(Path(tmpdir) / "race.db")
    os.environ.setdefault("SEEDTRIAL_STATIC", str(ROOT / "frontend"))
    import auth as authmod
    import db as dbmod
    from fastapi.testclient import TestClient
    import app as appmod

    dbmod.DB_PATH = Path(os.environ["SEEDTRIAL_DB"])
    dbmod.init_db(force=True)
    c = TestClient(appmod.app)
    c.__enter__()
    tok_a = c.post(
        "/api/auth/login", json={"username": "dispatcher", "password": "seedtrial"}
    ).json()["token"]
    tok_b = authmod.issue_token("dispatcher2", "dispatcher")
    return c, tok_a, tok_b


def _make_http_client(base_url: str, token_a: str, token_b: str):
    import httpx

    class _Wrapper:
        def __init__(self, client):
            self._c = client

        def get(self, path, headers=None, params=None):
            return self._c.get(base_url + path, headers=headers, params=params)

        def post(self, path, headers=None, json=None):
            return self._c.post(base_url + path, headers=headers, json=json)

    return _Wrapper(httpx.Client(timeout=20)), token_a, token_b


def main() -> int:
    base_url = os.environ.get("BASE_URL")
    if base_url:
        ta, tb = os.environ.get("TOKEN_A"), os.environ.get("TOKEN_B")
        if not ta or not tb:
            print("HTTP 模式需同时提供 TOKEN_A / TOKEN_B", file=sys.stderr)
            return 2
        client, tok_a, tok_b = _make_http_client(base_url, ta, tb)
    else:
        client, tok_a, tok_b = _make_inproc_client()

    a = {"Authorization": f"Bearer {tok_a}"}
    b = {"Authorization": f"Bearer {tok_b}"}

    seasons = client.get("/api/trials/seasons", headers=a).json()["items"]
    season = [s for s in seasons if s["code"] == "SQ-2025A"][0]
    varieties = client.get("/api/trials/varieties", headers=a).json()["items"]
    variety = [v for v in varieties if v["code"] == "VN-RY-01"][0]
    sid, vid = season["id"], variety["id"]

    up = client.post(
        "/api/dus/reviews",
        headers=a,
        json={
            "season_id": sid,
            "variety_id": vid,
            "specificity": 0.9,
            "uniformity": 0.88,
            "stability": 0.82,
        },
    )
    assert up.status_code == 200, up.text
    seal = client.post(f"/api/dus/{up.json()['id']}/seal", headers=a)
    assert seal.status_code == 200, seal.text

    lock_key = f"cert:{sid}:{vid}"
    formal_before = len(
        [
            x
            for x in client.get(f"/api/certificates?season_id={sid}", headers=a).json()["items"]
            if x.get("cert_kind") == "formal"
        ]
    )

    results: dict[str, object] = {}
    barrier = threading.Barrier(2)

    def race(name, headers):
        barrier.wait()
        r = client.post(
            "/api/locks/acquire",
            headers=headers,
            json={"lock_key": lock_key, "ttl_seconds": 300},
        )
        results[name] = r.status_code
        if r.status_code != 200:
            return
        f = client.post(
            "/api/certificates/post_formal",
            headers=headers,
            json={"season_id": sid, "variety_id": vid, "conclusion": "予以审定通过"},
        )
        results[f"{name}_formal"] = f.status_code

    threads = [
        threading.Thread(target=race, args=("a", a)),
        threading.Thread(target=race, args=("b", b)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    formal_after = len(
        [
            x
            for x in client.get(f"/api/certificates?season_id={sid}", headers=a).json()["items"]
            if x.get("cert_kind") == "formal"
        ]
    )
    logs = client.get("/api/audit/logs", headers=a, params={"limit": 100}).json()["items"]
    # 争用胜败随机：按实际持锁方判败方身份，不写死 a/b。
    holder_name = "dispatcher" if results.get("a") == 200 else "dispatcher2"
    loser_name = "dispatcher2" if holder_name == "dispatcher" else "dispatcher"
    traces = [x for x in logs if "争用" in x["action"] and x["actor"] == loser_name]

    print("争用结果:", results)
    print("正式证 before/after:", formal_before, formal_after)
    print("持锁方:", holder_name, "败方争用痕:", len(traces))

    ok = True
    if sorted([results.get("a"), results.get("b")]) != [200, 409]:
        print("FAIL: 两路同抢未形成一胜一败", file=sys.stderr)
        ok = False
    if formal_after != formal_before + 1:
        print("FAIL: 正式证增行数不为 1", file=sys.stderr)
        ok = False
    if not traces:
        print("FAIL: 败方未留争用痕", file=sys.stderr)
        ok = False

    if ok:
        ok = _stress(client, a, sid, vid, lock_key, formal_after)

    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


STRESS_N = 120
STRESS_INFLIGHT = 40  # 与服务端同步端点线程池同量级；累计仍 >110 路
STRESS_BASE = "stress"


def _stress(client, holder_headers, sid, vid, lock_key, formal_before) -> bool:
    """P6 压迫：累计 >110 路争用同一把证锁，全部败阵且正式证零增。

    在飞上限取服务端同步线程池量级：120 线程无界同时 BEGIN IMMEDIATE 会让
    SQLite 回滚日志惊群，单连接 busy_timeout 也排不上队；实际服务不可能同时
    有超过线程池大小的写事务在飞，故按 40 在飞、120 累计施压。
    """
    if not os.environ.get("BASE_URL"):
        import auth as authmod

        tokens = [
            authmod.issue_token(f"{STRESS_BASE}{i}", "dispatcher")
            for i in range(STRESS_N)
        ]
    else:
        print("HTTP 模式跳过压迫段（需本地签发令牌）")
        return True

    codes: list[int] = []
    write_codes: list[int] = []
    errors: list[str] = []
    start = threading.Barrier(STRESS_INFLIGHT)
    gate = threading.Semaphore(STRESS_INFLIGHT)

    def contender(i: int, token: str):
        h = {"Authorization": f"Bearer {token}"}
        with gate:
            try:
                start.wait(timeout=30)
            except threading.BrokenBarrierError:
                pass
            try:
                r = client.post(
                    "/api/locks/acquire",
                    headers=h,
                    json={"lock_key": lock_key, "ttl_seconds": 300},
                )
                codes.append(r.status_code)
                if r.status_code == 200:
                    return
                w = client.post(
                    "/api/certificates/post_formal",
                    headers=h,
                    json={
                        "season_id": sid,
                        "variety_id": vid,
                        "conclusion": "予以审定通过",
                    },
                )
                write_codes.append(w.status_code)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{i}:{e}")

    threads = [
        threading.Thread(target=contender, args=(i, t)) for i, t in enumerate(tokens)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    formal_after = len(
        [
            x
            for x in client.get(
                f"/api/certificates?season_id={sid}", headers=holder_headers
            ).json()["items"]
            if x.get("cert_kind") == "formal"
        ]
    )
    ok = True
    print(f"P6 压迫路数: {len(codes)}，异常 {len(errors)}")
    if errors:
        print("FAIL: 压迫段出现异常", errors[:3], file=sys.stderr)
        ok = False
    if len(codes) != STRESS_N or any(c != 409 for c in codes):
        print("FAIL: 压迫段争用并非全败", set(codes), file=sys.stderr)
        ok = False
    if any(c != 409 for c in write_codes):
        print("FAIL: 压迫段败方写口未全拒", set(write_codes), file=sys.stderr)
        ok = False
    if formal_after != formal_before:
        print(
            f"FAIL: 压迫段正式证增行({formal_before}→{formal_after})",
            file=sys.stderr,
        )
        ok = False
    print(
        f"P6 压迫 >110: 争用全败={all(c == 409 for c in codes)}，"
        f"写口全拒={all(c == 409 for c in write_codes)}，正式证={formal_after}"
    )
    return ok


if __name__ == "__main__":
    raise SystemExit(main())
