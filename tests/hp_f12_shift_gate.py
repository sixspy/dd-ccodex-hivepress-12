"""hivepress-12 · 甲写法闸：班次重叠禁开正式场次。

钉点：班次窗与场次号错位；班次重叠校验与正式场次落表必须同一数据库事务，
失败时 extract_sessions（正式场次区）保持零新增行。

本文件在修复前应挂红：当前实现根本不看班次窗，第二笔正式场次照落。
"""
from __future__ import annotations

import os
import sqlite3

import pytest

from backend import store

COLONY = 2  # 种子已锁群势
SUPER = 3  # S-02A


def _prep(client, auth):
    r = client.patch(
        "/api/stubs/humid", headers=auth, json={"linked": True, "last_rh": 52}
    )
    assert r.status_code == 200, r.text


def _make_window(client, auth, shift_code, session_code, starts_at, ends_at):
    r = client.post(
        "/api/shifts",
        headers=auth,
        json={
            "shift_code": shift_code,
            "colony_id": COLONY,
            "session_code": session_code,
            "starts_at": starts_at,
            "ends_at": ends_at,
            "note": "",
        },
    )
    assert r.status_code == 200, r.text
    return r.json()


def _open(client, auth, session_code, shift_code, super_id=SUPER):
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


def _db_counts():
    """从同一临时库直接点数，绕开接口口径。"""
    path = os.environ["HIVEPRESS_DB"]
    c = sqlite3.connect(path)
    try:
        sessions = c.execute(
            "SELECT COUNT(*) FROM extract_sessions WHERE colony_id=?", (COLONY,)
        ).fetchone()[0]
        links = c.execute("SELECT COUNT(*) FROM session_super_links").fetchone()[0]
        return sessions, links
    finally:
        c.close()


@pytest.fixture()
def overlap_fixture(client, auth):
    """夹具「班次重叠仍插入正式场次」：重叠请求前后正式场次区行数快照。

    该夹具直接复现事故现场——第二班次窗与已开场窗重叠，仍请求开正式场次；
    修复前这里会多出 EX-B 一行。
    """
    _prep(client, auth)
    _make_window(client, auth, "SW-A", "EX-A", "2026-03-20T08:00:00+00:00", "2026-03-20T12:00:00+00:00")
    assert _open(client, auth, "EX-A", "SW-A").status_code == 200
    _make_window(client, auth, "SW-B", "EX-B", "2026-03-20T10:00:00+00:00", "2026-03-20T14:00:00+00:00")
    return {"before": _db_counts(), "second": _open(client, auth, "EX-B", "SW-B")}


def test_fixture_overlap_still_inserts_formal_session(overlap_fixture, client, auth):
    """夹具自检：重叠请求确实被拒，且正式场次区零新增。"""
    assert overlap_fixture["second"].status_code in (400, 409)
    assert _db_counts() == overlap_fixture["before"]


def test_shift_overlap_must_not_insert_formal_session(client, auth):
    """班次重叠仍插入正式场次 → 必须拒写，且正式场次区零新增。"""
    _prep(client, auth)
    _make_window(client, auth, "SW-A", "EX-A", "2026-03-20T08:00:00+00:00", "2026-03-20T12:00:00+00:00")

    first = _open(client, auth, "EX-A", "SW-A")
    assert first.status_code == 200, first.text
    before = _db_counts()

    # 第二班次窗与第一窗重叠（10:00–14:00 压 08:00–12:00）
    _make_window(client, auth, "SW-B", "EX-B", "2026-03-20T10:00:00+00:00", "2026-03-20T14:00:00+00:00")
    second = _open(client, auth, "EX-B", "SW-B")

    assert second.status_code in (400, 409), second.text
    after = _db_counts()
    assert after == before, f"重叠请求仍落正式场次：{before} -> {after}"
    rows = client.get("/api/sessions", headers=auth).json()
    codes = {row["session_code"] for row in rows}
    assert "EX-B" not in codes
    assert sum(1 for row in rows if row["colony_id"] == COLONY) == 1


def test_overlap_failure_keeps_supers_untouched(client, auth):
    """同事务回滚：继箱状态与场次-继箱关联不得被重叠请求改动。"""
    _prep(client, auth)
    _make_window(client, auth, "SW-A2", "EX-A2", "2026-03-21T08:00:00+00:00", "2026-03-21T12:00:00+00:00")
    assert _open(client, auth, "EX-A2", "SW-A2").status_code == 200

    path = os.environ["HIVEPRESS_DB"]
    c = sqlite3.connect(path)
    status_before = c.execute("SELECT status FROM supers WHERE id=?", (SUPER,)).fetchone()[0]
    links_before = c.execute("SELECT COUNT(*) FROM session_super_links").fetchone()[0]
    c.close()

    _make_window(client, auth, "SW-B2", "EX-B2", "2026-03-21T11:00:00+00:00", "2026-03-21T15:00:00+00:00")
    assert _open(client, auth, "EX-B2", "SW-B2").status_code in (400, 409)

    c = sqlite3.connect(path)
    status_after = c.execute("SELECT status FROM supers WHERE id=?", (SUPER,)).fetchone()[0]
    links_after = c.execute("SELECT COUNT(*) FROM session_super_links").fetchone()[0]
    c.close()
    assert status_after == status_before == "摇取中"
    assert links_after == links_before


def test_shift_window_session_code_mismatch_rejected(client, auth):
    """班次窗与场次号错位：窗载 EX-M1，却拿 EX-M2 开场 → 拒写零新增。"""
    _prep(client, auth)
    _make_window(client, auth, "SW-M", "EX-M1", "2026-03-22T08:00:00+00:00", "2026-03-22T12:00:00+00:00")
    before = _db_counts()
    bad = _open(client, auth, "EX-M2", "SW-M")
    assert bad.status_code == 400
    assert "错位" in bad.json()["detail"]
    assert _db_counts() == before


def test_window_managed_colony_rejects_side_door_session(client, auth):
    """当轮锁死旁门：该蜂群已有班次窗后，不挂班次窗的正式场次一律拒写。"""
    _prep(client, auth)
    _make_window(client, auth, "SW-S", "EX-S1", "2026-03-23T08:00:00+00:00", "2026-03-23T12:00:00+00:00")
    before = _db_counts()
    r = client.post(
        "/api/sessions",
        headers=auth,
        json={
            "session_code": "EX-SIDE",
            "colony_id": COLONY,
            "super_ids": [SUPER],
            "note": "",
        },
    )
    assert r.status_code == 400
    assert "班次窗" in r.json()["detail"]
    assert _db_counts() == before
