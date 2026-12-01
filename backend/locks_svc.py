"""行级争用锁（审定发证互斥）。

约定：
- 发证锁键固定为 ``cert:<season_id>:<variety_id>``；
- 锁争用须在 ``BEGIN IMMEDIATE`` 事务内判定，保证两路同抢只有一路胜；
- 争用败方只留争用痕（审计），正式证写口由 ``claim_cert_lock`` 在
  落库边界同事务拒写。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from auth import AuthHeader, require_dispatcher, require_user
from db import connect, now_iso, write_audit
from policies import cert_lock_key

router = APIRouter(tags=["locks"])

CONTENDED = "争用失败"


class LockIn(BaseModel):
    lock_key: str
    ttl_seconds: int = 300


def lock_holder(conn, lock_key: str):
    return conn.execute(
        "SELECT holder FROM row_locks WHERE lock_key=?", (lock_key,)
    ).fetchone()


def claim_cert_lock(
    conn,
    actor: str,
    lock_key: str,
    purpose: str,
    ttl_seconds: int = 300,
) -> None:
    """在发证写口事务内核验/取得锁（调用方须已 ``BEGIN IMMEDIATE``）。

    - 他人持锁：写争用痕并拒写，正式证表零增（甲路径）；
    - 本人持锁：放行并续 TTL；
    - 无人持锁：同事务内原子取得，避免两个写口各自「先查后写」双胜。
    """
    row = lock_holder(conn, lock_key)
    if row and row["holder"] != actor:
        write_audit(
            conn,
            actor,
            CONTENDED,
            lock_key,
            {"holder": row["holder"], "purpose": purpose},
        )
        # 争用痕须独立落库；正式证写入随本事务失败，不被带出。
        conn.commit()
        raise HTTPException(409, "发证锁被他人持有，争用败方禁止写入正式证")
    if row is None:
        conn.execute(
            """INSERT INTO row_locks(lock_key,holder,acquired_at,ttl_seconds)
               VALUES (?,?,?,?)""",
            (lock_key, actor, now_iso(), ttl_seconds),
        )
    else:
        conn.execute(
            "UPDATE row_locks SET acquired_at=?, ttl_seconds=? WHERE lock_key=?",
            (now_iso(), ttl_seconds, lock_key),
        )


@router.get("/api/locks")
def list_locks(authorization: AuthHeader):
    require_user(authorization)
    with connect() as conn:
        rows = conn.execute(
            "SELECT lock_key,holder,acquired_at,ttl_seconds FROM row_locks ORDER BY acquired_at DESC"
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.get("/api/locks/hold")
def hold_state(lock_key: str, authorization: AuthHeader):
    """读服务端锁表事实，供争用锁页呈现「本方持有 / 他人持有 / 空闲」。

    页面不得自行把败方映成持锁成功；状态一律由本接口判定。
    """
    me = require_user(authorization)["username"]
    with connect() as conn:
        row = lock_holder(conn, lock_key)
    holder = row["holder"] if row else None
    held_by_me = bool(holder and holder == me)
    if not holder:
        status = "free"
    elif held_by_me:
        status = "held_by_me"
    else:
        status = "held_by_other"
    return {
        "lock_key": lock_key,
        "holder": holder,
        "held_by_me": held_by_me,
        "status": status,
    }


@router.post("/api/locks/acquire")
def acquire(body: LockIn, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    with connect() as conn:
        # 同键两路同抢须串行判定，避免双方都读到「无人占用」而双胜。
        conn.execute("BEGIN IMMEDIATE")
        busy = lock_holder(conn, body.lock_key)
        if busy and busy["holder"] != user:
            write_audit(
                conn,
                user,
                CONTENDED,
                body.lock_key,
                {"holder": busy["holder"]},
            )
            conn.commit()
            raise HTTPException(409, "资源已被占用")
        conn.execute(
            """INSERT INTO row_locks(lock_key,holder,acquired_at,ttl_seconds)
               VALUES (?,?,?,?)
               ON CONFLICT(lock_key) DO UPDATE SET holder=excluded.holder,
                 acquired_at=excluded.acquired_at, ttl_seconds=excluded.ttl_seconds""",
            (body.lock_key, user, now_iso(), body.ttl_seconds),
        )
        write_audit(conn, user, "获取锁", body.lock_key, {})
        conn.commit()
    return {"lock_key": body.lock_key, "holder": user}


@router.post("/api/locks/release")
def release(body: LockIn, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = lock_holder(conn, body.lock_key)
        if not row:
            conn.commit()
            return {"released": False}
        if row["holder"] != user:
            conn.rollback()
            raise HTTPException(403, "非锁持有人不可释放")
        conn.execute("DELETE FROM row_locks WHERE lock_key=?", (body.lock_key,))
        write_audit(conn, user, "释放锁", body.lock_key, {})
        conn.commit()
    return {"released": True}
