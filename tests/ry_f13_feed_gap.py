"""ropeyard-13 · 喂入米数与卷盘落盘长度必须对账同源。

事故夹具：「喂入与落盘差距过大却正式结清」。
失败测甲：盯差距过大仍写入 formal 结清行。
修复口径（甲）：喂入合计联查与结清落库同一数据库事务；差距超阈时
正式结清区保持零新增行；差距回落后才允许原子落一行。
"""
from __future__ import annotations

import os
import tempfile
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

_tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_tmp.close()
os.environ["ROPEYARD_DB"] = _tmp.name

import app as app_module  # noqa: E402
from backend import reel_svc  # noqa: E402
from backend.db import row_dict  # noqa: E402
from backend.rules import RuleError  # noqa: E402


@pytest.fixture(scope="module")
def client():
    app_module._conn = None
    app_module.conn()
    with TestClient(app_module.app, raise_server_exceptions=False) as c:
        yield c


def _login(client: TestClient, user: str = "foreman", password: str = "rope-demo") -> dict:
    r = client.post("/api/login", json={"username": user, "password": password})
    assert r.status_code == 200, r.text
    return {"X-Token": r.json()["token"]}


def _settlement_rows(run_id: int) -> list[dict]:
    conn = app_module.conn()
    rows = conn.execute(
        "SELECT * FROM settlements WHERE run_id=? ORDER BY id", (run_id,)
    ).fetchall()
    return [dict(r) for r in rows]


def _build_run(
    client: TestClient,
    h: dict,
    run_code: str,
    reel_code: str,
    feed_m: float,
    reel_m: float,
    do_feed: bool = True,
) -> int:
    """构造机次：开跑 → 两笔读数 → 喂入 → 结批 → 落盘一卷。"""
    r = client.post(
        "/api/twist/runs",
        headers=h,
        json={
            "run_code": run_code,
            "machine_id": 1,
            "lot_id": 1,
            "target_tpi": 12.5,
            "spool_ids": [1],
            "note": "f13 夹具",
        },
    )
    assert r.status_code == 200, r.text
    run_id = int(r.json()["item"]["id"])
    for tpi in (12.4, 12.6):
        rr = client.post(
            f"/api/twist/runs/{run_id}/readings",
            headers=h,
            json={"tpi_value": tpi, "tension_n": 120},
        )
        assert rr.status_code == 200, rr.text
    if do_feed:
        rf = client.post(
            f"/api/twist/runs/{run_id}/feed",
            headers=h,
            json={"spool_id": 1, "meters": feed_m},
        )
        assert rf.status_code == 200, rf.text
    rc = client.post(f"/api/twist/runs/{run_id}/close", headers=h)
    assert rc.status_code == 200, rc.text
    rr = client.post(
        "/api/reels",
        headers=h,
        json={
            "reel_code": reel_code,
            "run_id": run_id,
            "length_m": reel_m,
            "diameter_mm": 16,
            "require_closed": True,
        },
    )
    assert rr.status_code == 200, rr.text
    return run_id


def test_fixture_feed_gap_formal_settle_writes_zero_rows(client):
    """失败测甲：喂入 300 / 落盘 100，差 200 米超阈，结清被拒且正式区零增行。"""
    h = _login(client)
    run_id = _build_run(client, h, "RUN-F13-GAP-A", "REEL-F13-GAP-A", 300, 100)
    # 事故复现点：差距过大（200 > max(5, 300*8%)）原本仍可落正式结清
    before = len(_settlement_rows(run_id))
    r = client.post(f"/api/reconcile/{run_id}/settle", headers=h)
    assert r.status_code == 400, r.text
    assert "不对账" in r.json()["error"]
    assert len(_settlement_rows(run_id)) == before == 0
    # 结清被拒后不得改动其他台账：机次仍结批、卷盘仍在
    detail = client.get(f"/api/reconcile/{run_id}", headers=h).json()["data"]
    assert detail["ok"] is False
    assert detail["meters_fed"] == 300.0
    assert detail["reel_length_m"] == 100.0
    assert detail["length_gap_m"] == 200.0


def test_gap_closed_settle_single_row_same_numbers(client):
    """差距回落后原子落一行，行内喂入合计与卷盘长度同源。"""
    h = _login(client)
    run_id = _build_run(client, h, "RUN-F13-GAP-B", "REEL-F13-GAP-B", 300, 100)
    r = client.post(f"/api/reconcile/{run_id}/settle", headers=h)
    assert r.status_code == 400, r.text
    assert len(_settlement_rows(run_id)) == 0

    # 补落第二卷 180 米，合计 280，差 20 ≤ max(5, 24)，回到阈内
    r2 = client.post(
        "/api/reels",
        headers=h,
        json={
            "reel_code": "REEL-F13-GAP-B2",
            "run_id": run_id,
            "length_m": 180,
            "diameter_mm": 16,
            "require_closed": True,
        },
    )
    assert r2.status_code == 200, r2.text
    detail = client.get(f"/api/reconcile/{run_id}", headers=h).json()["data"]
    assert detail["ok"] is True
    assert detail["meters_fed"] == 300.0
    assert detail["reel_length_m"] == 280.0
    assert detail["length_gap_m"] == 20.0

    ok = client.post(f"/api/reconcile/{run_id}/settle", headers=h)
    assert ok.status_code == 200, ok.text
    rows = _settlement_rows(run_id)
    assert len(rows) == 1
    row = rows[0]
    assert row["status"] == "正式"
    assert row["meters_fed"] == 300.0
    assert row["reel_length_m"] == 280.0
    assert row["length_gap_m"] == 20.0
    assert row["operator"] == "foreman"

    # 再结清为幂等，不新增第二行
    again = client.post(f"/api/reconcile/{run_id}/settle", headers=h)
    assert again.status_code == 200, again.text
    assert len(_settlement_rows(run_id)) == 1


def test_settle_and_feed_query_share_one_transaction(client, monkeypatch):
    """结清落库与喂入合计联查同事务：审计写失败则整笔回滚，正式区零增行。"""
    h = _login(client)
    run_id = _build_run(client, h, "RUN-F13-GAP-C", "REEL-F13-GAP-C", 300, 280)
    assert len(_settlement_rows(run_id)) == 0

    def _boom(*_args, **_kwargs):
        raise RuntimeError("审计落库失败（夹具注入）")

    monkeypatch.setattr(reel_svc.audit_svc, "write", _boom)
    r = client.post(f"/api/reconcile/{run_id}/settle", headers=h)
    assert r.status_code == 500, r.text
    assert len(_settlement_rows(run_id)) == 0
    monkeypatch.undo()
    assert len(_settlement_rows(run_id)) == 0


def test_settle_requires_closed_run(client):
    """未结批不得结清：结清写口只认已结批机次的喂入/落盘账。"""
    h = _login(client)
    # 用种子未结批机次 2（喂入 900 / 落盘 800），直接请求结清
    r = client.post("/api/reconcile/2/settle", headers=h)
    assert r.status_code == 400, r.text
    assert "未结批" in r.json()["error"]
