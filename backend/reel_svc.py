"""卷盘计量与线架入位。"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any

from backend import audit_svc, bay_svc, locks_svc, twist_svc
from backend.db import row_dict, rows_dict
from backend.rules import (
    RuleError,
    assert_run_closed_for_proof,
    bay_has_room,
    feed_reel_gap,
    feed_reel_reconciled,
    reconcile_tolerance,
)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def list_reels(conn: sqlite3.Connection, run_id: int | None = None) -> list[dict]:
    if run_id is None:
        return rows_dict(conn.execute("SELECT * FROM reels ORDER BY id DESC").fetchall())
    return rows_dict(
        conn.execute("SELECT * FROM reels WHERE run_id=? ORDER BY id", (run_id,)).fetchall()
    )


def get_reel(conn: sqlite3.Connection, reel_id: int) -> dict | None:
    return row_dict(conn.execute("SELECT * FROM reels WHERE id=?", (reel_id,)).fetchone())


def create_reel(
    conn: sqlite3.Connection,
    reel_code: str,
    run_id: int,
    length_m: float,
    diameter_mm: float,
    actor: str,
    require_closed: bool = True,
) -> dict:
    run = twist_svc.get_run(conn, run_id)
    if not run:
        raise RuleError("机次不存在")
    if require_closed:
        assert_run_closed_for_proof(run)
    if length_m <= 0 or diameter_mm <= 0:
        raise RuleError("卷盘尺寸无效")
    try:
        conn.execute(
            "INSERT INTO reels(reel_code,run_id,length_m,residual_m,diameter_mm,status,rack_bay,created_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (
                reel_code.strip(),
                run_id,
                float(length_m),
                float(length_m),
                float(diameter_mm),
                "待检",
                "",
                _now(),
            ),
        )
    except sqlite3.IntegrityError as e:
        raise RuleError("卷盘号已存在") from e
    rid = conn.execute("SELECT last_insert_rowid() AS i").fetchone()["i"]
    audit_svc.write(conn, actor, "create_reel", reel_code, f"run={run_id} len={length_m}")
    return get_reel(conn, rid)  # type: ignore[return-value]


def assign_bay(conn: sqlite3.Connection, reel_id: int, bay_code: str, actor: str) -> dict:
    reel = get_reel(conn, reel_id)
    if not reel:
        raise RuleError("卷盘不存在")
    bay = bay_svc.get_bay_by_code(conn, bay_code)
    bay_has_room(bay)
    old = reel.get("rack_bay") or ""
    if old and old != bay_code:
        bay_svc.release_one(conn, old)
    if old != bay_code:
        bay_svc.occupy_one(conn, bay_code)
    conn.execute("UPDATE reels SET rack_bay=? WHERE id=?", (bay_code, reel_id))
    audit_svc.write(conn, actor, "assign_bay", reel["reel_code"], f"bay={bay_code}")
    return get_reel(conn, reel_id)  # type: ignore[return-value]


def adjust_residual(conn: sqlite3.Connection, reel_id: int, residual_m: float) -> dict:
    if residual_m < 0:
        raise RuleError("余长不能为负")
    conn.execute("UPDATE reels SET residual_m=? WHERE id=?", (float(residual_m), reel_id))
    return get_reel(conn, reel_id)  # type: ignore[return-value]


def inventory(conn: sqlite3.Connection) -> dict[str, Any]:
    reels = list_reels(conn)
    return {
        "count": len(reels),
        "total_residual_m": round(sum(float(r["residual_m"]) for r in reels), 2),
        "by_status": _group_status(reels),
        "items": reels,
    }


def _group_status(reels: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for r in reels:
        out[r["status"]] = out.get(r["status"], 0) + 1
    return out


def feed_reel_totals(conn: sqlite3.Connection, run_id: int) -> dict[str, float]:
    """跨表联查：机次侧只读喂入合计，卷盘侧只读落盘长度，一次取齐。

    两侧都按 run_id 直查，不借道其它表，避免悬空关联把喂入漏算成假齐套。
    """
    row = conn.execute(
        "SELECT "
        " COALESCE((SELECT SUM(l.meters_fed) FROM twist_spool_links l "
        "           WHERE l.run_id=?), 0) AS meters_fed, "
        " COALESCE((SELECT SUM(r.length_m) FROM reels r WHERE r.run_id=?), 0) AS reel_length_m",
        (run_id, run_id),
    ).fetchone()
    fed = float(row["meters_fed"])
    reel_len = float(row["reel_length_m"])
    return {
        "meters_fed": round(fed, 2),
        "reel_length_m": round(reel_len, 2),
        "length_gap_m": feed_reel_gap(fed, reel_len),
        "tolerance_m": reconcile_tolerance(fed),
    }


def get_settlement(conn: sqlite3.Connection, run_id: int) -> dict | None:
    return row_dict(
        conn.execute("SELECT * FROM settlements WHERE run_id=?", (run_id,)).fetchone()
    )


def settle_run(conn: sqlite3.Connection, run_id: int, actor: str) -> dict:
    """甲写路径：喂入合计联查与正式结清落库必须同一数据库事务。

    差距超阈时整笔拒绝，正式结清区保持零新增行；差距回落且持令牌时
    原子落一行，重复结清幂等返回原行。
    """
    run = twist_svc.get_run(conn, run_id)
    if not run:
        raise RuleError("机次不存在")
    if not int(run["closed"]):
        raise RuleError("机次未结批，禁止结清")

    started_here = False
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
        started_here = True
    key = locks_svc.reconcile_feed_key(run_id)
    acquired = False
    try:
        # 令牌先于幂等判断：争用败方不得因已有结清行而假成功
        locks_svc.acquire(conn, key, actor, "喂入对账结清")
        acquired = True
        existing = get_settlement(conn, run_id)
        if existing:
            return existing
        totals = feed_reel_totals(conn, run_id)
        if not feed_reel_reconciled(totals["meters_fed"], totals["reel_length_m"]):
            raise RuleError(
                "喂入合计与卷盘落盘长度不对账，禁止结清："
                f"喂入 {totals['meters_fed']} 米 / 落盘 {totals['reel_length_m']} 米 / "
                f"差 {totals['length_gap_m']} 米（阈值 {totals['tolerance_m']} 米）"
            )
        conn.execute(
            "INSERT INTO settlements("
            "run_id,run_code,meters_fed,reel_length_m,length_gap_m,tolerance_m,"
            "status,sealed_at,operator,note) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                run_id,
                run["run_code"],
                totals["meters_fed"],
                totals["reel_length_m"],
                totals["length_gap_m"],
                totals["tolerance_m"],
                "正式",
                _now(),
                actor,
                "",
            ),
        )
        sid = conn.execute("SELECT last_insert_rowid() AS i").fetchone()["i"]
        audit_svc.write(
            conn,
            actor,
            "settle_run",
            run["run_code"],
            f"run={run_id} fed={totals['meters_fed']} reel={totals['reel_length_m']} "
            f"gap={totals['length_gap_m']}",
        )
        return row_dict(
            conn.execute("SELECT * FROM settlements WHERE id=?", (sid,)).fetchone()
        )  # type: ignore[return-value]
    except Exception:
        # 只回滚本函数开启的事务；共享连接下不得连坐胜方已进行的事务
        if started_here and conn.in_transaction:
            conn.rollback()
        raise
    finally:
        if acquired:
            try:
                locks_svc.release(conn, key, actor)
            finally:
                if started_here and conn.in_transaction:
                    conn.commit()
