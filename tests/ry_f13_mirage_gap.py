"""ropeyard-13 · 总览对账不得把喂入/落盘撕裂映成齐套假绿。

失败测乙：旧实现 `if fed else True`，喂入为 0 时对账灯直接回绿；
总览也不暴露逐机次喂入合计与卷盘落盘长度，撕裂被映成「齐套」。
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


def _build_split_run(client: TestClient, h: dict, run_code: str, reel_code: str, reel_m: float) -> int:
    """零喂入却已落盘的机次：喂入合计 0，落盘长度非 0，撕裂最易被映成假绿。"""
    r = client.post(
        "/api/twist/runs",
        headers=h,
        json={
            "run_code": run_code,
            "machine_id": 2,
            "lot_id": 1,
            "target_tpi": 12.5,
            "spool_ids": [2],
            "note": "f13 零喂入夹具",
        },
    )
    assert r.status_code == 200, r.text
    run_id = int(r.json()["item"]["id"])
    for tpi in (12.4, 12.6):
        rr = client.post(
            f"/api/twist/runs/{run_id}/readings",
            headers=h,
            json={"tpi_value": tpi, "tension_n": 121},
        )
        assert rr.status_code == 200, rr.text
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


def test_reconcile_zero_feed_is_not_green(client):
    """喂入 0 / 落盘 600：对账灯必须红，不得因 fed 为 0 直接齐套。"""
    h = _login(client)
    run_id = _build_split_run(client, h, "RUN-F13-MIRAGE-A", "REEL-F13-MIRAGE-A", 600)
    d = client.get(f"/api/reconcile/{run_id}", headers=h).json()["data"]
    assert d["meters_fed"] == 0.0
    assert d["reel_length_m"] == 600.0
    assert d["length_gap_m"] == -600.0
    assert d["ok"] is False
    # 阈值必须随喂入合计同源给出，便于页面同屏
    assert d["tolerance_m"] == 5.0


def test_dashboard_reconcile_exposes_split_not_mirage(client):
    """总览对账逐机次同屏喂入合计与卷盘长度，撕裂不得映成假绿。"""
    h = _login(client)
    run_id = _build_split_run(client, h, "RUN-F13-MIRAGE-B", "REEL-F13-MIRAGE-B", 700)
    d = client.get(f"/api/reconcile/{run_id}", headers=h).json()["data"]
    dash = client.get("/api/dashboard", headers=h).json()["data"]
    assert "reconcile" in dash, "总览必须暴露对账灯与逐机次对账行"
    rec = dash["reconcile"]
    assert rec["ok"] is False
    assert rec["gap_count"] >= 1
    entry = next(x for x in rec["runs"] if int(x["run_id"]) == run_id)
    assert entry["ok"] is False
    # 同源：总览行与单机次对账必须一模一样
    assert entry["meters_fed"] == d["meters_fed"] == 0.0
    assert entry["reel_length_m"] == d["reel_length_m"] == 700.0
    assert entry["length_gap_m"] == d["length_gap_m"] == -700.0
    assert entry["tolerance_m"] == d["tolerance_m"]


def test_dashboard_light_red_when_any_torn_run(client):
    """任一机次撕裂，总览灯即红，不允许「整体齐套」假绿。"""
    h = _login(client)
    dash = client.get("/api/dashboard", headers=h).json()["data"]
    rec = dash["reconcile"]
    torn = [x for x in rec["runs"] if not x["ok"]]
    assert torn, "种子中已有撕裂机次（RUN-2402 喂入 900 / 落盘 800）"
    assert rec["ok"] is False
    assert all(x["length_gap_m"] != 0 for x in torn)


def test_settlement_flips_light_only_after_gap_closes(client):
    """差距过大先结清被拒灯红；补齐落盘后结清成功灯绿，结清不参与灯判定。"""
    h = _login(client)
    r = client.post(
        "/api/twist/runs",
        headers=h,
        json={
            "run_code": "RUN-F13-MIRAGE-C",
            "machine_id": 4,
            "lot_id": 1,
            "target_tpi": 12.5,
            "spool_ids": [2],
            "note": "f13 灯时序夹具",
        },
    )
    assert r.status_code == 200, r.text
    run_id = int(r.json()["item"]["id"])
    for tpi in (12.4, 12.6):
        assert client.post(
            f"/api/twist/runs/{run_id}/readings",
            headers=h,
            json={"tpi_value": tpi, "tension_n": 121},
        ).status_code == 200
    assert client.post(
        f"/api/twist/runs/{run_id}/feed", headers=h, json={"spool_id": 2, "meters": 400}
    ).status_code == 200
    assert client.post(f"/api/twist/runs/{run_id}/close", headers=h).status_code == 200
    assert client.post(
        "/api/reels",
        headers=h,
        json={
            "reel_code": "REEL-F13-MIRAGE-C",
            "run_id": run_id,
            "length_m": 100,
            "diameter_mm": 16,
            "require_closed": True,
        },
    ).status_code == 200

    d = client.get(f"/api/reconcile/{run_id}", headers=h).json()["data"]
    assert d["ok"] is False
    assert client.get("/api/dashboard", headers=h).json()["data"]["reconcile"]["ok"] is False
    denied = client.post(f"/api/reconcile/{run_id}/settle", headers=h)
    assert denied.status_code == 400, denied.text
    d2 = client.get(f"/api/reconcile/{run_id}", headers=h).json()["data"]
    assert d2["ok"] is False
    assert d2["settled"] is False

    assert client.post(
        "/api/reels",
        headers=h,
        json={
            "reel_code": "REEL-F13-MIRAGE-C2",
            "run_id": run_id,
            "length_m": 280,
            "diameter_mm": 16,
            "require_closed": True,
        },
    ).status_code == 200
    d3 = client.get(f"/api/reconcile/{run_id}", headers=h).json()["data"]
    assert d3["ok"] is True
    assert d3["settled"] is False
    ok = client.post(f"/api/reconcile/{run_id}/settle", headers=h)
    assert ok.status_code == 200, ok.text
    d4 = client.get(f"/api/reconcile/{run_id}", headers=h).json()["data"]
    assert d4["ok"] is True
    assert d4["settled"] is True
