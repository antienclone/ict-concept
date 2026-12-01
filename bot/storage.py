"""SQLite: lưu mọi tín hiệu + kết quả để forward test và chống gửi trùng khi khởi động lại."""
from __future__ import annotations

import sqlite3
import threading
from typing import Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (
    id TEXT PRIMARY KEY,            -- {symbol}-{dir}-{created_ms}
    symbol TEXT, dir TEXT, created_ms INTEGER,
    entry REAL, sl REAL, tp REAL, rr REAL, risk_pct REAL,
    fvg_top REAL, fvg_bottom REAL, sweep_level REAL, sweep_extreme REAL, choch_level REAL,
    status TEXT,                    -- pending | filled | tp | sl | expired | missed | replaced
    filled_ms INTEGER, fill_price REAL, closed_ms INTEGER, exit_price REAL, r REAL,
    msg_id INTEGER
);
"""
FINAL = ("tp", "sl", "expired", "missed", "replaced")


class Store:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.db.executescript(SCHEMA)

    @staticmethod
    def sid(symbol: str, setup) -> str:
        return f"{symbol}-{setup.dir}-{setup.created_t}"

    def get(self, sid: str) -> Optional[sqlite3.Row]:
        with self.lock:
            return self.db.execute("SELECT * FROM signals WHERE id=?", (sid,)).fetchone()

    def insert_setup(self, symbol: str, s, msg_id: Optional[int]) -> None:
        rr = abs(s.tp - s.entry) / s.risk
        with self.lock, self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO signals (id,symbol,dir,created_ms,entry,sl,tp,rr,risk_pct,fvg_top,fvg_bottom,"
                "sweep_level,sweep_extreme,choch_level,status,msg_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (self.sid(symbol, s), symbol, s.dir, s.created_t, s.entry, s.sl, s.tp, rr, s.risk / s.entry * 100,
                 s.fvg_top, s.fvg_bottom, s.sweep_level, s.sweep_extreme, s.choch_level, "pending", msg_id))

    def update(self, sid: str, **fields) -> None:
        if not fields:
            return
        cols = ", ".join(f"{k}=?" for k in fields)
        with self.lock, self.db:
            self.db.execute(f"UPDATE signals SET {cols} WHERE id=?", (*fields.values(), sid))

    def recent(self, limit: int = 50) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute(
                "SELECT * FROM signals ORDER BY created_ms DESC LIMIT ?", (limit,))]

    def stats(self) -> dict:
        with self.lock:
            rows = [dict(r) for r in self.db.execute("SELECT symbol, status, r FROM signals")]
        closed = [r for r in rows if r["status"] in ("tp", "sl")]
        by_sym: dict = {}
        for r in closed:
            d = by_sym.setdefault(r["symbol"], {"trades": 0, "wins": 0, "total_R": 0.0})
            d["trades"] += 1
            d["wins"] += r["status"] == "tp"
            d["total_R"] += r["r"] or 0
        n = len(closed)
        tot = sum(r["r"] or 0 for r in closed)
        return {
            "signals": len(rows),
            "pending_or_open": sum(r["status"] in ("pending", "filled") for r in rows),
            "closed": n, "win_rate": (sum(r["status"] == "tp" for r in closed) / n) if n else None,
            "total_R_nofee": tot, "avg_R_nofee": (tot / n) if n else None,
            "not_filled": sum(r["status"] in ("expired", "missed", "replaced") for r in rows),
            "by_symbol": by_sym,
        }
