"""ropeyard-13 · 争用：喂入对账令牌败方结清正式区零增且对账灯熄。

双请求脚本见 scripts/race_ry_f13_gap.py；本测在同进程内复刻同一时序：
一方先独占「喂入对账令牌」，另一方请求结清必须被拒且正式结清区零新增行；
撕裂机次的对账灯始终熄灭（ok=False），绝不被任何结清请求映绿。
令牌释放且差距回落之后才允许原子落一行。
"""
from __future__ import annotations

import os
import tempfile

import pytest
from fastapi.testclient import TestClient

_tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_tmp.close()
os.environ["ROPEYARD_DB"] = _tmp.name

import app as app_module  # noqa: E402
from backend import locks_svc  # noqa: E402


@pytest.fixture(scope="module")
def client():
    app_module._conn = None
    app_module.conn()
    with TestClient(app_module.app, raise_server_exceptions=False) as c:
        yield c


def _login(client: TestClient, user: str, password: str) -> dict:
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
    client: TestClient, h: dict, run_code: str, reel_code: str, feed_m: float, reel_m: float
) -> int:
    r = client.post(
        "/api/twist/runs",
        headers=h,
        json={
            "run_code": run_code,
            "machine_id": 3,
            "lot_id": 1,
            "target_tpi": 12.5,
            "spool_ids": [3],
            "note": "f13 争用夹具",
        },
    )
    assert r.status_code == 200, r.text
    run_id = int(r.json()["item"]["id"])
    for tpi in (12.4, 12.6):
        rr = client.post(
            f"/api/twist/runs/{run_id}/readings",
            headers=h,
            json={"tpi_value": tpi, "tension_n": 122},
        )
        assert rr.status_code == 200, rr.text
    rf = client.post(
        f"/api/twist/runs/{run_id}/feed",
        headers=h,
        json={"spool_id": 3, "meters": feed_m},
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


def test_token_loser_writes_zero_and_torn_light_stays_off(client):
    """败方被令牌拒绝：正式区零增，撕裂灯持续熄灭。"""
    h_f = _login(client, "foreman", "rope-demo")
    h_t = _login(client, "twister", "twist123")

    run_id = _build_run(client, h_f, "RUN-F13-RACE-A", "REEL-F13-RACE-A", 700, 200)
    d0 = client.get(f"/api/reconcile/{run_id}", headers=h_t).json()["data"]
    assert d0["ok"] is False
    assert d0["settled"] is False

    key = locks_svc.reconcile_feed_key(run_id)
    # twister 先独占喂入对账令牌
    locks_svc.acquire(app_module.conn(), key, "twister", "race 夹具持令牌")
    try:
        lost = client.post(f"/api/reconcile/{run_id}/settle", headers=h_f)
    finally:
        locks_svc.release(app_module.conn(), key, "twister")

    assert lost.status_code == 400, lost.text
    assert "锁被占用" in lost.json()["error"]
    assert len(_settlement_rows(run_id)) == 0  # 正式结清区零新增行
    d1 = client.get(f"/api/reconcile/{run_id}", headers=h_t).json()["data"]
    assert d1["ok"] is False  # 灯熄
    assert d1["settled"] is False
    assert d1["length_gap_m"] == 500.0

    # 令牌释放后差距仍超阈，也不得假绿或落行
    after = client.post(f"/api/reconcile/{run_id}/settle", headers=h_f)
    assert after.status_code == 400, after.text
    assert "不对账" in after.json()["error"]
    assert len(_settlement_rows(run_id)) == 0
    assert client.get(f"/api/reconcile/{run_id}", headers=h_f).json()["data"]["ok"] is False


def test_winner_after_release_lands_one_row_and_light_agrees(client):
    """令牌释放且差距回落：胜方原子落一行，灯与行同源。"""
    h_f = _login(client, "foreman", "rope-demo")
    run_id = _build_run(client, h_f, "RUN-F13-RACE-B", "REEL-F13-RACE-B", 500, 500)
    assert len(_settlement_rows(run_id)) == 0

    key = locks_svc.reconcile_feed_key(run_id)
    locks_svc.acquire(app_module.conn(), key, "twister", "race 夹具持令牌")
    try:
        lost = client.post(f"/api/reconcile/{run_id}/settle", headers=h_f)
        assert lost.status_code == 400, lost.text
        assert len(_settlement_rows(run_id)) == 0
    finally:
        locks_svc.release(app_module.conn(), key, "twister")

    won = client.post(f"/api/reconcile/{run_id}/settle", headers=h_f)
    assert won.status_code == 200, won.text
    rows = _settlement_rows(run_id)
    assert len(rows) == 1
    assert rows[0]["status"] == "正式"
    assert rows[0]["meters_fed"] == 500.0
    assert rows[0]["reel_length_m"] == 500.0
    d = client.get(f"/api/reconcile/{run_id}", headers=h_f).json()["data"]
    assert d["ok"] is True
    assert d["settled"] is True
