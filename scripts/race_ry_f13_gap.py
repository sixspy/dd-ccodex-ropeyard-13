#!/usr/bin/env python3
"""ropeyard-13 并发双请求：喂入对账结清争用。

两路同时 POST /api/reconcile/{run_id}/settle：
  胜方落正式结清恰一行；
  败方被喂入对账令牌拒绝，正式结清区零新增行；
  对账灯只由喂入合计与卷盘长度决定，绝不被结清请求拉绿。

用法：
  python3 scripts/race_ry_f13_gap.py            # 自起临时库，构造夹具后并发
  python3 scripts/race_ry_f13_gap.py --run-id 7 # 对已有库既有撕裂机次并发
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _prepare_db() -> Path:
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    return Path(tmp.name)


def _login(client, user: str, password: str) -> dict:
    r = client.post("/api/login", json={"username": user, "password": password})
    r.raise_for_status()
    return {"X-Token": r.json()["token"]}


def _build_torn_run(client, h: dict) -> int:
    r = client.post(
        "/api/twist/runs",
        headers=h,
        json={
            "run_code": "RUN-RACE-F13",
            "machine_id": 3,
            "lot_id": 1,
            "target_tpi": 12.5,
            "spool_ids": [3],
            "note": "race_ry_f13_gap 夹具",
        },
    )
    r.raise_for_status()
    run_id = int(r.json()["item"]["id"])
    for tpi in (12.4, 12.6):
        client.post(
            f"/api/twist/runs/{run_id}/readings",
            headers=h,
            json={"tpi_value": tpi, "tension_n": 122},
        ).raise_for_status()
    client.post(
        f"/api/twist/runs/{run_id}/feed",
        headers=h,
        json={"spool_id": 3, "meters": 700},
    ).raise_for_status()
    client.post(f"/api/twist/runs/{run_id}/close", headers=h).raise_for_status()
    client.post(
        "/api/reels",
        headers=h,
        json={
            "reel_code": "REEL-RACE-F13",
            "run_id": run_id,
            "length_m": 200,
            "diameter_mm": 16,
            "require_closed": True,
        },
    ).raise_for_status()
    return run_id


def _settle_count(run_id: int) -> int:
    import app as app_module

    row = app_module.conn().execute(
        "SELECT COUNT(*) AS c FROM settlements WHERE run_id=?", (run_id,)
    ).fetchone()
    return int(row["c"])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", type=int, default=0)
    ap.add_argument("--db", default="")
    args = ap.parse_args()

    if args.db:
        os.environ["ROPEYARD_DB"] = args.db
    elif not os.environ.get("ROPEYARD_DB"):
        os.environ["ROPEYARD_DB"] = str(_prepare_db())

    from fastapi.testclient import TestClient
    import app as app_module
    from backend import locks_svc

    app_module._conn = None
    app_module.conn()
    h_f = _login(TestClient(app_module.app), "foreman", "rope-demo")
    h_t = _login(TestClient(app_module.app), "twister", "twist123")

    run_id = args.run_id or _build_torn_run(TestClient(app_module.app), h_f)

    client = TestClient(app_module.app)
    a = client.post(f"/api/reconcile/{run_id}/settle", headers=h_f)
    # 抢令牌：twister 在 foreman 结清后立即争用
    key = f"reconcile-feed:{run_id}"
    locks_svc.acquire(app_module.conn(), key, "twister", "race 夹具抢令牌")
    results: dict[str, dict] = {}
    gate = threading.Barrier(2)

    def hit(name: str, headers: dict) -> None:
        gate.wait()
        r = client.post(f"/api/reconcile/{run_id}/settle", headers=headers)
        results[name] = {"status": r.status_code, "body": r.json()}

    t_f = threading.Thread(target=hit, args=("foreman", h_f))
    t_t = threading.Thread(target=hit, args=("twister", h_t))
    t_f.start()
    t_t.start()
    t_f.join()
    t_t.join()
    locks_svc.release(app_module.conn(), key, "twister")

    d = client.get(f"/api/reconcile/{run_id}", headers=h_t).json()["data"]
    print(json.dumps(
        {
            "run_id": run_id,
            "initial_forbidden_settle": {"status": a.status_code, "body": a.json()},
            "race": results,
            "settlement_rows": _settle_count(run_id),
            "reconcile": {
                "meters_fed": d.get("meters_fed"),
                "reel_length_m": d.get("reel_length_m"),
                "length_gap_m": d.get("length_gap_m"),
                "ok": d.get("ok"),
                "settled": d.get("settled"),
            },
        },
        ensure_ascii=False,
        indent=2,
    ))
    bad = 0
    if _settle_count(run_id) != 0:
        print("FAIL: 差距过大仍落正式结清行", file=sys.stderr)
        bad |= 1
    if d.get("ok") is not False:
        print("FAIL: 撕裂对账灯被映成齐套", file=sys.stderr)
        bad |= 2
    if not any(v["status"] == 400 for v in results.values()):
        print("FAIL: 争用败方未被拒", file=sys.stderr)
        bad |= 4
    print("PASS" if bad == 0 else "FAIL", file=sys.stderr)
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
