"""
Backtest cấu hình đã chốt (mặc định v4) + báo cáo đầy đủ.
  python3 backtest.py                       # v4, BTCUSDT 15m
  python3 backtest.py --preset v3           # so với mốc cũ
  python3 backtest.py --set min_rr=3 --set choch_max_bars=16   # thử nghiệm nhanh
  python3 backtest.py --no-charts
Kết quả: results/<preset>/  (summary.txt, trades.csv, equity.png, charts/win, charts/loss)
"""
from __future__ import annotations

import argparse
import ast
import io
from contextlib import redirect_stdout
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from ict.backtest import run, stats, trades_df
from ict.data import load
from ict.plot import plot_trade
from ict.presets import PRESETS, preset

ap = argparse.ArgumentParser()
ap.add_argument("--preset", default="v4", choices=list(PRESETS))
ap.add_argument("--symbol", default="BTCUSDT")
ap.add_argument("--tf", default="15m")
ap.add_argument("--start", default="2023-01-01")
ap.add_argument("--split", default="2025-01-01", help="mốc chia IS/OOS")
ap.add_argument("--set", action="append", default=[], help="ghi đè tham số, vd min_rr=3")
ap.add_argument("--no-charts", action="store_true")
ap.add_argument("--refresh", action="store_true", help="tải thêm nến mới từ Binance")
a = ap.parse_args()

over = {}
for kv in a.set:
    k, v = kv.split("=", 1)
    try:
        over[k] = ast.literal_eval(v)
    except (ValueError, SyntaxError):
        over[k] = v
cfg = preset(a.preset, **over)
df = load(a.symbol, a.tf, a.start, refresh=a.refresh)
trades, counts = run(df, cfg)
t = trades_df(trades, df)

name = a.preset + ("_" + "_".join(f"{k}{v}" for k, v in over.items()) if over else "")
out = Path("results") / f"{a.symbol}_{a.tf}_{name}"
out.mkdir(parents=True, exist_ok=True)
t.to_csv(out / "trades.csv", index=False)

buf = io.StringIO()
with redirect_stdout(buf):
    print(f"=== {a.symbol} {a.tf} preset={a.preset} {over or ''}")
    print(f"Dữ liệu: {pd.to_datetime(df.t.iloc[0], unit='ms'):%Y-%m-%d} -> {pd.to_datetime(df.t.iloc[-1], unit='ms'):%Y-%m-%d}, {len(df)} nến")
    print("Config:", {k: v for k, v in cfg.__dict__.items()})
    print("\nPhễu tín hiệu:")
    for k, v in counts.items():
        if v:
            print(f"  {k:28s} {v}")
    if t.empty:
        print("Không có lệnh.")
    else:
        t["rr_planned"] = (t.tp - t.entry).abs() / (t.entry - t.sl).abs()
        r = t.r_net.to_numpy()
        s, s0 = stats(t), stats(t, col="r_nofee")
        months = (df.t.iloc[-1] - df.t.iloc[0]) / 1000 / 86400 / 30.4
        print(f"\nTổng: {s['trades']} lệnh ({s['trades'] / months:.1f}/tháng), WR {s['win_rate']:.1%}, "
              f"RR kế hoạch trung vị {t.rr_planned.median():.2f}")
        print(f"  avgR sau phí {s['avg_R']:+.3f} | không phí {s0['avg_R']:+.3f} | tổng {s['total_R']:+.1f}R")
        print(f"  PF {s['profit_factor']:.2f} | max DD {s['max_dd_R']:.1f}R | chuỗi thua dài nhất {s['max_losing_streak']}")
        print(f"  t-stat {r.mean() / (r.std(ddof=1) / np.sqrt(len(r))):.2f} | lợi nhuận nếu risk 1%/lệnh (kép): {s['return_1pct_risk']:+.1%}")
        print(f"  long {s['long_n']} lệnh avgR {s['long_avgR']:+.2f} | short {s['short_n']} lệnh avgR {s['short_avgR']:+.2f}")
        sp = pd.Timestamp(a.split, tz="UTC")
        for lab, part in (("IS ", t[t.setup_time < sp]), ("OOS", t[t.setup_time >= sp])):
            if len(part):
                ps = stats(part)
                print(f"  {lab}: {ps['trades']} lệnh, WR {ps['win_rate']:.1%}, avgR {ps['avg_R']:+.3f}, PF {ps['profit_factor']:.2f}")
        print("\nTheo năm:")
        print(t.groupby(t.setup_time.dt.year).agg(lenh=("r_net", "size"), WR=("r_net", lambda x: (x > 0).mean()),
                                                  avgR=("r_net", "mean"), tongR=("r_net", "sum")).round(2).to_string())
        print("\nTheo phiên:")
        ses = np.where(t.setup_time.dt.hour < 12, "London", "NY")
        print(t.groupby(ses).agg(lenh=("r_net", "size"), WR=("r_net", lambda x: (x > 0).mean()),
                                 avgR=("r_net", "mean")).round(2).to_string())
summary = buf.getvalue()
print(summary)
(out / "summary.txt").write_text(summary)

if not t.empty:
    fig, ax = plt.subplots(figsize=(12, 4))
    ax.plot(t.exit_time, t.r_net.cumsum(), label="sau phí")
    ax.plot(t.exit_time, t.r_nofee.cumsum(), alpha=.5, label="không phí")
    ax.axvline(pd.Timestamp(a.split, tz="UTC"), color="gray", ls=":", label="IS | OOS")
    ax.set_title(f"Equity (R) — {a.symbol} {a.tf} {name}")
    ax.legend(); ax.grid(alpha=.3)
    fig.tight_layout(); fig.savefig(out / "equity.png", dpi=90); plt.close(fig)

    if not a.no_charts:
        for sub in ("win", "loss"):
            d = out / "charts" / sub
            d.mkdir(parents=True, exist_ok=True)
            for f in d.glob("*.png"):
                f.unlink()
        for n, (_, row) in enumerate(t.iterrows()):
            sub = "win" if row.r_net > 0 else "loss"
            fn = f"{n:03d}_{row.setup_time:%Y%m%d_%H%M}_{row.dir}_{row.result}_{row.r_net:+.1f}R.png"
            plot_trade(df, row, str(out / "charts" / sub / fn), pad_left=150, pad_right=60)
print("saved ->", out)
