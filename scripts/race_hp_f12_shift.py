#!/usr/bin/env python3
"""race_hp_f12_shift · 并发双请求压测：两个重叠班次窗同时开正式场次。

用法：
    python3.11 scripts/race_hp_f12_shift.py --db /tmp/race_hp12.db

判据：仅一笔正式场次落库；败方零新增行。返回码 0 = 闸有效，1 = 漏库。
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

COLONY = 2
SUPER = 3
WINDOWS = (
    ("SW-A", "EX-A", "2026-03-20T08:00:00+00:00", "2026-03-20T12:00:00+00:00"),
    ("SW-B", "EX-B", "2026-03-20T10:00:00+00:00", "2026-03-20T14:00:00+00:00"),
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True, help="独立临时库路径，须不存在或为空库")
    args = ap.parse_args()
    db_path = Path(args.db)
    if db_path.exists():
        db_path.unlink()
    os.environ["HIVEPRESS_DB"] = str(db_path)

    from backend import shift_flow, store
    from backend import extract_flow

    boot = store.bootstrap(db_path)
    boot.execute("UPDATE stub_hygrometer SET linked=1, last_rh=52 WHERE id=1")
    boot.commit()
    for code, sess, a, b in WINDOWS:
        shift_flow.create_window(
            boot,
            shift_code=code,
            colony_id=COLONY,
            session_code=sess,
            starts_at=a,
            ends_at=b,
            note="",
            actor="keeper",
        )
    boot.close()

    barrier = threading.Barrier(2)
    outcomes: list[tuple[str, str]] = []

    def worker(session_code, shift_code):
        conn = store.open_db(db_path)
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
            except Exception as exc:
                outcomes.append((shift_code, f"lost:{type(exc).__name__}:{exc}"))
        finally:
            conn.close()

    threads = [
        threading.Thread(target=worker, args=("EX-A", "SW-A")),
        threading.Thread(target=worker, args=("EX-B", "SW-B")),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    c = sqlite3.connect(str(db_path))
    rows = c.execute(
        "SELECT session_code, shift_code FROM extract_sessions WHERE colony_id=?",
        (COLONY,),
    ).fetchall()
    c.close()

    wins = sum(1 for _, o in outcomes if o == "won")
    print("outcomes:")
    for code, out in sorted(outcomes):
        print(f"  {code}: {out}")
    print(f"landed rows: {rows}")
    ok = wins == 1 and len(rows) == 1
    print("PASS · 班次重叠仅一笔正式场次落库" if ok else "FAIL · 重叠漏库")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
