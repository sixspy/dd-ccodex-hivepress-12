"""hivepress-12 · 手册页假绿闸：重叠窗不得映成"可开"。

钉点：手册页把重叠窗显示为可开 = 假绿。手册可开态须与实际开场闸同源，
重叠窗口在手册页必须显示"禁开/重叠"。

本文件在修复前应挂红：当前根本没有班次面板，/api/meta 也不暴露可开态。
"""
from __future__ import annotations

COLONY = 2


def _open(client, auth, session_code, shift_code, super_id=3):
    return client.post(
        "/api/sessions",
        headers=auth,
        json={
            "session_code": session_code,
            "colony_id": COLONY,
            "super_ids": [super_id],
            "note": "",
            "shift_code": shift_code,
        },
    )


def test_meta_handbook_reports_shift_overlap(client, auth):
    """重叠窗在手册数据里必须可见，且标禁开；两条窗同屏。"""
    client.patch("/api/stubs/humid", headers=auth, json={"linked": True, "last_rh": 52})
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
    assert _open(client, auth, "EX-A", "SW-A").status_code == 200

    meta = client.get("/api/meta").json()
    board = meta.get("shift_board")
    assert board is not None, "手册/元信息缺少班次面板"
    windows = {w["shift_code"]: w for w in board["windows"]}
    assert set(windows) == {"SW-A", "SW-B"}
    # 两条窗须同屏带场次号
    assert windows["SW-A"]["session_code"] == "EX-A"
    assert windows["SW-B"]["session_code"] == "EX-B"
    # 重叠窗必须判禁开，不得映成可开
    assert windows["SW-B"]["openable"] is False
    assert "重叠" in windows["SW-B"]["blocked_reason"]
    # 已开场的窗也不再"可开"
    assert windows["SW-A"]["openable"] is False


def test_handbook_block_states_overlap_forbidden(client, auth):
    """手册正文必须写明"班次重叠禁开正式场次"。"""
    meta = client.get("/api/meta").json()
    titles = " ".join(b["title"] for b in meta["handbook"])
    bodies = " ".join(b["body"] for b in meta["handbook"])
    assert "班次" in titles or "班次" in bodies
    assert "重叠" in bodies
    assert "禁开" in bodies or "禁止" in bodies


def test_handbook_not_green_when_overlap_blocked(client, auth):
    """可开态与开场闸同源：手册说可开时，开场必须真能成；反之必须真拒。"""
    client.patch("/api/stubs/humid", headers=auth, json={"linked": True, "last_rh": 52})
    for code, sess, a, b in (
        ("SW-P", "EX-P", "2026-03-24T08:00:00+00:00", "2026-03-24T12:00:00+00:00"),
        ("SW-Q", "EX-Q", "2026-03-24T09:00:00+00:00", "2026-03-24T13:00:00+00:00"),
    ):
        assert (
            client.post(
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
            ).status_code
            == 200
        )
    assert _open(client, auth, "EX-P", "SW-P").status_code == 200

    board = client.get("/api/meta").json()["shift_board"]
    windows = {w["shift_code"]: w for w in board["windows"]}
    q = windows["SW-Q"]
    assert q["openable"] is False
    # 手册说禁开 → 实际开场必须拒
    assert _open(client, auth, "EX-Q", "SW-Q").status_code in (400, 409)
