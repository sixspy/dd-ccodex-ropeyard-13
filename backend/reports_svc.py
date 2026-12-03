"""台账汇总与对账视图。"""
from __future__ import annotations

import sqlite3
from typing import Any

from backend import cutship_svc, proof_svc, reel_svc, twist_svc, yarn_svc
from backend.rules import DOMAIN_BLURB, handbook_sections


def dashboard(conn: sqlite3.Connection) -> dict[str, Any]:
    lots = yarn_svc.lot_summary(conn)
    runs = twist_svc.board(conn)
    proofs = proof_svc.desk(conn)
    cuts = cutship_svc.desk(conn)
    inv = reel_svc.inventory(conn)
    rec = reconcile_board(conn)
    return {
        "blurb": DOMAIN_BLURB.strip(),
        "lots": len(lots),
        "locked_lots": sum(1 for x in lots if int(x["locked"])),
        "open_runs": runs["open_runs"],
        "closed_runs": runs["closed_runs"],
        "formal_proofs": len(proofs["formal"]),
        "shadow_proofs": len(proofs["shadow"]),
        "formal_cuts": len(cuts["formal"]),
        "total_cut_m": cuts["total_cut_m"],
        "reel_residual_m": inv["total_residual_m"],
        "reconcile": rec,
        "handbook": handbook_sections(),
    }


def reconcile_run(conn: sqlite3.Connection, run_id: int) -> dict[str, Any]:
    detail = twist_svc.run_detail(conn, run_id)
    reels = reel_svc.list_reels(conn, run_id)
    proofs = [
        t
        for t in proof_svc.list_tests(conn)
        if int(t["run_id"]) == int(run_id) and not int(t["is_shadow"])
    ]
    totals = reel_svc.feed_reel_totals(conn, run_id)
    settled = reel_svc.get_settlement(conn, run_id)
    return {
        "run": detail["run"],
        "avg_tpi": detail["avg_tpi"],
        "meters_fed": totals["meters_fed"],
        "reel_length_m": totals["reel_length_m"],
        "length_gap_m": totals["length_gap_m"],
        "tolerance_m": totals["tolerance_m"],
        # 灯只由喂入合计与落盘长度同源判定；喂入为零也照样对账，绝不回绿
        "ok": reel_svc.feed_reel_reconciled(totals["meters_fed"], totals["reel_length_m"]),
        "settled": bool(settled),
        "settlement": settled,
        "reels": reels,
        "proofs": proofs,
    }


def reconcile_board(conn: sqlite3.Connection) -> dict[str, Any]:
    """总览对账：逐机次同屏喂入合计与卷盘长度，任一撕裂则总灯熄。"""
    rows = twist_svc.list_runs(conn)
    entries = []
    for run in rows:
        totals = reel_svc.feed_reel_totals(conn, int(run["id"]))
        entries.append(
            {
                "run_id": int(run["id"]),
                "run_code": run["run_code"],
                "closed": int(run["closed"]),
                "meters_fed": totals["meters_fed"],
                "reel_length_m": totals["reel_length_m"],
                "length_gap_m": totals["length_gap_m"],
                "tolerance_m": totals["tolerance_m"],
                "ok": reel_svc.feed_reel_reconciled(
                    totals["meters_fed"], totals["reel_length_m"]
                ),
            }
        )
    gap_count = sum(1 for e in entries if not e["ok"])
    return {
        "ok": gap_count == 0,
        "gap_count": gap_count,
        "run_count": len(entries),
        "runs": entries,
    }


def export_snapshot(conn: sqlite3.Connection) -> dict[str, Any]:
    return {
        "lots": yarn_svc.list_lots(conn),
        "runs": twist_svc.list_runs(conn),
        "reels": reel_svc.list_reels(conn),
        "proofs": proof_svc.list_tests(conn, include_shadow=False),
        "cuts": cutship_svc.list_orders(conn, include_shadow=False),
    }
