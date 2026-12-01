"""
Vẽ chart toàn bộ lệnh thua của cấu hình đề xuất (15m, edge, killzone, erl_range 48h, min_rr 2)
và xuất bảng phân tích lệnh thua.
  python3 plot_losses.py            # cấu hình v3 (lọc quét nông + SL buffer ATR + bỏ cuối tuần)
  python3 plot_losses.py --old      # cấu hình cũ
"""
from __future__ import annotations

import sys

from pathlib import Path

import numpy as np
import pandas as pd

from ict.backtest import run, trades_df
from ict.data import load
from ict.detector import Config
from ict.plot import plot_trade

KZ = [(7, 10), (12, 16)]
OLD = "--old" in sys.argv
cfg = Config(entry_mode="edge", killzones=KZ, tp_mode="erl_range", min_rr=2, erl_bars=192,
             min_sweep_atr=0.0 if OLD else 0.1, sl_buffer_atr=0.0 if OLD else 0.5,
             skip_weekend=not OLD)
df = load("BTCUSDT", "15m", "2023-01-01", refresh=False)
trades, _ = run(df, cfg)
t = trades_df(trades, df)

H, L = df["h"].to_numpy(), df["l"].to_numpy()
rows = []
for i, r in t.iterrows():
    risk = abs(r.entry - r.sl)
    seg = slice(int(r.fill_idx), int(r.exit_idx) + 1)
    long = r.dir == "long"
    # MFE: giá đi được bao nhiêu R về phía TP trước khi dính SL
    mfe = ((H[seg].max() - r.entry) if long else (r.entry - L[seg].min())) / risk
    # sau khi dính SL, giá có chạm TP trong 48h (192 nến) không -> SL bị quét rồi chạy đúng hướng
    post = slice(int(r.exit_idx) + 1, int(r.exit_idx) + 193)
    tp_after = (H[post].max() >= r.tp) if long else (L[post].min() <= r.tp)
    rows.append({"mfe_R": mfe, "tp_hit_after_sl_48h": bool(tp_after),
                 "sl_same_bar_as_fill": r.exit_idx == r.fill_idx})
t = pd.concat([t, pd.DataFrame(rows, index=t.index)], axis=1)
t["rr_planned"] = (t.tp - t.entry).abs() / (t.entry - t.sl).abs()
loss = t[t.result == "sl"].copy()

out = Path("results/losses_15m_erl_range" if OLD else "results/losses_15m_erl_range_v3")
(out / "charts").mkdir(parents=True, exist_ok=True)
for f in (out / "charts").glob("*.png"):
    f.unlink()
for n, (i, r) in enumerate(loss.iterrows()):
    tag = "SLcungnen" if r.sl_same_bar_as_fill else ("quetSL_roiveTP" if r.tp_hit_after_sl_48h else "")
    name = f"{n:03d}_{r.setup_time:%Y%m%d_%H%M}_{r.dir}_mfe{r.mfe_R:.1f}R{'_' + tag if tag else ''}.png"
    plot_trade(df, r, str(out / "charts" / name), pad_left=150, pad_right=60)

cols = ["setup_time", "dir", "entry", "sl", "tp", "rr_planned", "risk_pct", "bars_held", "mfe_R",
        "sl_same_bar_as_fill", "tp_hit_after_sl_48h", "r_net"]
loss[cols].to_csv(out / "losses.csv", index=False)

print(f"Tổng {len(t)} lệnh, thua {len(loss)}")
print(f"  SL ngay trong nến khớp lệnh       : {loss.sl_same_bar_as_fill.sum()}")
print(f"  MFE < 0.5R (đi ngược gần như ngay): {(loss.mfe_R < 0.5).sum()}")
print(f"  MFE >= 1R (đã lãi 1R rồi quay đầu): {(loss.mfe_R >= 1).sum()}")
print(f"  MFE >= 2R                          : {(loss.mfe_R >= 2).sum()}")
print(f"  Bị quét SL rồi giá chạy tới TP 48h: {loss.tp_hit_after_sl_48h.sum()}")
print(f"  Thời gian giữ lệnh (nến 15m) trung vị: {loss.bars_held.median():.0f}")
print("  Theo hướng:", loss.dir.value_counts().to_dict(), "| Theo năm:", loss.setup_time.dt.year.value_counts().sort_index().to_dict())
print("  Giờ setup (UTC):", loss.setup_time.dt.hour.value_counts().sort_index().to_dict())
w = t[t.result == "tp"]
print(f"So sánh thắng/thua: risk% TB {w.risk_pct.mean():.2f} / {loss.risk_pct.mean():.2f}, RR kế hoạch TB {w.rr_planned.mean():.2f} / {loss.rr_planned.mean():.2f}")
r_ = t.r_net.to_numpy()
yr = t.groupby(t.setup_time.dt.year).r_net.agg(["count", "sum"]).round(1)
print(f"TỔNG: n={len(r_)} WR={(r_>0).mean():.2f} avgR={r_.mean():+.3f} t={r_.mean()/(r_.std(ddof=1)/np.sqrt(len(r_))):.2f} "
      f"PF={r_[r_>0].sum()/-r_[r_<0].sum():.2f} DD={(np.cumsum(r_)-np.maximum.accumulate(np.cumsum(r_))).min():.1f}R")
print("Theo năm:", {y: (int(a), b) for y, (a, b) in yr.iterrows()})
print("saved ->", out)
