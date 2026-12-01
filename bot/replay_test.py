"""
Kiểm chứng bot live khớp backtest: chạy LiveRunner nến-từng-nến trên dữ liệu lịch sử
và so với ict.backtest.run (cùng config). Phải khớp 100% setup, entry, kết quả, R (không phí).
  python3 -m bot.replay_test
"""
from __future__ import annotations

import sys

import pandas as pd

from bot.engine import LiveRunner
from ict.backtest import Fees, run, trades_df
from ict.detector import Bar
from ict.presets import WATCHLIST, symbol_config
from multi_pair import get_df, segments


def replay(name: str, preset: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    df = get_df(name, "15m", refresh=False)
    cfg = symbol_config(name, preset)
    live_rows, bt_parts = [], []
    for seg in segments(df):
        r = LiveRunner(name, cfg)
        for row in seg.itertuples(index=False):
            for ev in r.step(Bar(int(row.t), row.o, row.h, row.l, row.c, row.v)):
                if ev["kind"] in ("tp", "sl"):
                    s = ev["setup"]
                    live_rows.append({"id": s.id, "dir": s.dir, "entry": s.entry, "sl": s.sl, "tp": s.tp,
                                      "result": ev["kind"], "r": round(ev["r"], 6)})
        tr, _ = run(seg, cfg, Fees())
        t = trades_df(tr, seg)
        if not t.empty:
            t = t[t.result.isin(["tp", "sl"])]
            bt_parts.append(pd.DataFrame({
                "id": [f"{d}-{int(x.timestamp() * 1000)}" for d, x in zip(t.dir, t.setup_time)],
                "dir": t.dir, "entry": [x.setup.entry for x in tr if x.result in ("tp", "sl")],
                "sl": t.sl, "tp": t.tp, "result": t.result, "r": t.r_nofee.round(6)}))
    return pd.DataFrame(live_rows), pd.concat(bt_parts, ignore_index=True)


if __name__ == "__main__":
    preset = sys.argv[1] if len(sys.argv) > 1 else "v5"
    ok = True
    for name in WATCHLIST:
        live, bt = replay(name, preset)
        same = len(live) == len(bt) and (live.reset_index(drop=True)[["id", "result", "r"]]
                                          .equals(bt.reset_index(drop=True)[["id", "result", "r"]]))
        ok &= same
        print(f"{name:8s} live={len(live):3d} backtest={len(bt):3d} "
              f"R live={live.r.sum():+.2f} backtest={bt.r.sum():+.2f}  {'KHỚP' if same else 'LỆCH'}")
        if not same:
            m = live.merge(bt, on="id", how="outer", suffixes=("_live", "_bt"), indicator=True)
            print(m[m._merge != "both"].head(10).to_string())
    print("=> TẤT CẢ KHỚP" if ok else "=> CÓ LỆCH")
    sys.exit(0 if ok else 1)
