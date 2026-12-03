"""hivepress-12 · 争用闸：班次场次令牌，败方第二正式场次不得落库。

钉点：两个重叠班次窗并发开正式场次，只能有一笔落库；败方零新增行。
本文件在修复前应挂红：当前没有班次窗，也没有并发落库互斥。
"""
from __future__ import annotations

import os
import sqlite3
import threading
from pathlib import Path

from backend import extract_flow, store

COLONY = 2
SUPER = 3


def _seed_windows(client, auth):
    for code, sess, a, b in (
        ("SW-A", "EX-A", "2026-03-20T08:00:00+00:00", "2026-03-20T12:00:00+00:00"),
        ("SW-B", "EX-B", "2026-03-20T10:00:00+00:00", "2026-03-20T14:00:00+00:00"),
    ):
        r = client.post(
            "/api/shifts",
            headers=auth,
            json={
                "shift_code": code,
                "colony_id": COLONY,
                "session_code": sess,
                "starts_at": a,
                "ends_at": b,
                "note": "",
            },
        )
        assert r.status_code == 200, r.text


def _open_rows(path):
    c = sqlite3.connect(path)
    try:
        return c.execute(
            "SELECT session_code, shift_code FROM extract_sessions WHERE colony_id=?",
            (COLONY,),
        ).fetchall()
    finally:
        c.close()


def test_concurrent_overlapping_windows_only_one_lands(client, auth):
    client.patch("/api/stubs/humid", headers=auth, json={"linked": True, "last_rh": 52})
    _seed_windows(client, auth)
    path = os.environ["HIVEPRESS_DB"]

    barrier = threading.Barrier(2)
    outcomes: list[tuple[str, str]] = []

    def worker(session_code, shift_code):
        conn = store.open_db(Path(path))
        conn.execute("PRAGMA busy_timeout = 5000")
        try:
            barrier.wait(timeout=5)
            try:
                extract_flow.open_session(
                    conn,
                    session_code=session_code,
                    colony_id=COLONY,
                    super_ids=[SUPER],
                    note="",
                    actor="keeper",
                    shift_code=shift_code,
                )
                outcomes.append((shift_code, "won"))
            except Exception as exc:  # 败方：任何业务拒绝均可，关键是零落库
                outcomes.append((shift_code, f"lost:{type(exc).__name__}"))
        finally:
            conn.close()

    threads = [
        threading.Thread(target=worker, args=("EX-A", "SW-A")),
        threading.Thread(target=worker, args=("EX-B", "SW-B")),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)

    wins = [o for o in outcomes if o[1] == "won"]
    assert len(wins) == 1, f"应仅一笔正式场次，实际 {outcomes}"
    rows = _open_rows(path)
    assert len(rows) == 1, f"败方第二正式场次落库：{rows}"


def test_token_released_only_after_close(client, auth):
    """令牌=该蜂群唯一未结正式场次；结场后腾出，下一窗方可原子迁入。"""
    client.patch("/api/stubs/humid", headers=auth, json={"linked": True, "last_rh": 52})
    assert (
        client.post(
            "/api/shifts",
            headers=auth,
            json={
                "shift_code": "SW-1",
                "colony_id": COLONY,
                "session_code": "EX-1",
                "starts_at": "2026-03-25T08:00:00+00:00",
                "ends_at": "2026-03-25T12:00:00+00:00",
                "note": "",
            },
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/shifts",
            headers=auth,
            json={
                "shift_code": "SW-2",
                "colony_id": COLONY,
                "session_code": "EX-2",
                "starts_at": "2026-03-25T12:00:00+00:00",
                "ends_at": "2026-03-25T16:00:00+00:00",
                "note": "",
            },
        ).status_code
        == 200
    )
    first = client.post(
        "/api/sessions",
        headers=auth,
        json={
            "session_code": "EX-1",
            "colony_id": COLONY,
            "super_ids": [SUPER],
            "note": "",
            "shift_code": "SW-1",
        },
    )
    assert first.status_code == 200, first.text
    sid = first.json()["id"]

    # 未结场：令牌占用，相邻不重叠窗也必须拒
    second = client.post(
        "/api/sessions",
        headers=auth,
        json={
            "session_code": "EX-2",
            "colony_id": COLONY,
            "super_ids": [SUPER],
            "note": "",
            "shift_code": "SW-2",
        },
    )
    assert second.status_code in (400, 409)

    # 结场后腾出，第二窗原子迁入
    assert client.post(f"/api/sessions/{sid}/close", headers=auth).status_code == 200
    third = client.post(
        "/api/sessions",
        headers=auth,
        json={
            "session_code": "EX-2",
            "colony_id": COLONY,
            "super_ids": [SUPER],
            "note": "",
            "shift_code": "SW-2",
        },
    )
    assert third.status_code == 200, third.text
