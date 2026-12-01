"""
Chạy NGUYÊN cấu hình preset (mặc định v4, không tối ưu lại) trên nhiều cặp.
  python3 multi_pair.py                     # tải dữ liệu + backtest
  python3 multi_pair.py --preset v4 --pairs ETHUSDT SOLUSDT
Kết quả: results/multi_<preset>/pairs.csv, by_year.csv, portfolio.png
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from ict.backtest import Fees, run, stats, trades_df
from ict.data import load
from ict.data_fx import load_fx
from ict.data_hd import HD_SYMBOLS, load_hd
from ict.presets import preset

PAIRS = ["BTCUSDT", "ETHUSDT",
         "EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD", "EURJPY", "GBPJPY", "EURGBP"]
SPLIT = pd.Timestamp("2025-01-01", tz="UTC")
FX_COMMISSION = 0.000035   # ~3.5$/lot/chiều (ECN)
INDEX_COST = 0.00005       # chỉ số (NQ/ES): ~1 điểm NQ / 0.25 điểm ES mỗi chiều, gồm spread + commission
PCT_PARAMS = ("min_fvg_pct", "min_risk_pct", "max_risk_pct", "sl_buffer_pct")


def is_fx(sym: str) -> bool:
    return not sym.endswith("USDT") and sym not in HD_SYMBOLS


def get_df(sym: str, tf: str, refresh: bool) -> pd.DataFrame:
    if sym in HD_SYMBOLS:
        return load_hd(sym, tf, 2023, refresh=refresh)
    return load_fx(sym, tf, 2023, refresh=refresh) if is_fx(sym) else load(sym, tf, "2023-01-01", refresh=refresh)


def med_range(df: pd.DataFrame) -> float:
    return float(((df.h - df.l) / df.c).median())


def segments(df: pd.DataFrame, max_gap_days: float = 3.0):
    """Chia dữ liệu tại các khoảng trống lớn (thiếu tuần) -> detector chạy lại từ đầu mỗi đoạn."""
    gap = df.t.diff() > max_gap_days * 86400 * 1000
    ids = gap.cumsum()
    return [g.reset_index(drop=True) for _, g in df.groupby(ids) if len(g) > 500]


def prepare(sym: str, pname: str, tf: str, btc_range: float, **over):
    """Dữ liệu + config (ngưỡng % quy đổi theo biến động) + phí cho 1 cặp."""
    df = get_df(sym, tf, refresh=False)
    scale = 1.0 if sym == "BTCUSDT" else med_range(df) / btc_range
    base = preset(pname)
    cfg = preset(pname, **{p: getattr(base, p) * scale for p in PCT_PARAMS}, **over)
    if is_fx(sym):
        c = float((df.spr / df.c).median()) / 2 + FX_COMMISSION
        fees = Fees(maker=c, taker=c, slippage_sl=0.00001)
    elif sym in HD_SYMBOLS:
        fees = Fees(maker=INDEX_COST, taker=INDEX_COST, slippage_sl=0.00002)
    else:
        fees = Fees()
    return df, cfg, fees, scale


def run_symbol(sym: str, pname: str, tf: str, btc_range: float, mgmt=None, **over):
    """Chạy theo từng đoạn dữ liệu liền mạch. Trả về (trades DataFrame, [(seg_df, seg_trades)], info)."""
    from ict.backtest import Mgmt
    df, cfg, fees, scale = prepare(sym, pname, tf, btc_range, **over)
    parts, segs = [], []
    for seg in segments(df):
        tr, _ = run(seg, cfg, fees, mgmt or Mgmt())
        t = trades_df(tr, seg)
        if not t.empty:
            t.insert(0, "symbol", sym)
            parts.append(t)
            segs.append((seg, t))
    t = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
    span_m = (df.t.iloc[-1] - df.t.iloc[0]) / 1000 / 86400 / 30.4
    info = dict(scale=scale, cost_side_pct=fees.maker * 100, span_months=span_m)
    return t, segs, info


def job(args):
    sym, pname, tf, btc_range = args
    t, _, info = run_symbol(sym, pname, tf, btc_range)
    return sym, info, t


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--preset", default="v4")
    ap.add_argument("--tf", default="15m")
    ap.add_argument("--pairs", nargs="*", default=PAIRS)
    ap.add_argument("--tag", default="", help="hậu tố tên thư mục kết quả")
    a = ap.parse_args()

    for s in a.pairs:  # tải / cập nhật dữ liệu tuần tự ở process chính
        df = get_df(s, a.tf, refresh=True)
        print(f"data {s}: {len(df)} nến từ {pd.to_datetime(df.t.iloc[0], unit='ms'):%Y-%m-%d}", flush=True)
    btc_range = med_range(get_df("BTCUSDT", a.tf, refresh=False))

    with ProcessPoolExecutor(8) as ex:
        res = list(ex.map(job, [(s, a.preset, a.tf, btc_range) for s in a.pairs]))

    rows, alltr = [], []
    for sym, info, t in res:
        if t.empty:
            rows.append({"symbol": sym, "trades": 0, **info}); continue
        alltr.append(t)
        r = t.r_net.to_numpy()
        s = stats(t)
        isr, oos = t[t.setup_time < SPLIT].r_net, t[t.setup_time >= SPLIT].r_net
        rows.append({
            "symbol": sym, "trades": len(r), "per_month": len(r) / info["span_months"],
            "scale": info["scale"], "cost_side_pct": info["cost_side_pct"], "WR": s["win_rate"],
            "avgR": s["avg_R"], "avgR_nofee": stats(t, col="r_nofee")["avg_R"], "totalR": s["total_R"],
            "PF": s["profit_factor"], "maxDD_R": s["max_dd_R"],
            "t": r.mean() / (r.std(ddof=1) / np.sqrt(len(r))) if len(r) > 2 else np.nan,
            "IS_n": len(isr), "IS_avgR": isr.mean(), "OOS_n": len(oos), "OOS_avgR": oos.mean(),
            "years_pos": int((t.groupby(t.setup_time.dt.year).r_net.sum() > 0).sum()),
            "years": t.setup_time.dt.year.nunique(),
        })
    P = pd.DataFrame(rows).sort_values("avgR", ascending=False)
    T = pd.concat(alltr).sort_values("exit_time").reset_index(drop=True)

    out = Path("results") / f"multi_{a.preset}_{a.tf}{a.tag}"
    out.mkdir(parents=True, exist_ok=True)
    P.to_csv(out / "pairs.csv", index=False)
    T.to_csv(out / "all_trades.csv", index=False)
    by_year = T.pivot_table(index="symbol", columns=T.setup_time.dt.year, values="r_net", aggfunc="sum").round(1)
    by_year.to_csv(out / "by_year.csv")

    pd.set_option("display.width", 250)
    print("\n=== Từng cặp (sau phí) ===")
    print(P.round(2).to_string(index=False))
    print("\n=== Tổng R theo năm ===")
    print(by_year.to_string())

    # danh mục: mọi cặp, 1R mỗi lệnh, cộng theo thời điểm đóng lệnh
    r = T.r_net.to_numpy()
    eq = np.cumsum(r)
    dd = (eq - np.maximum.accumulate(eq)).min()
    print(f"\n=== Danh mục tất cả cặp: {len(T)} lệnh ({len(T) / 47:.1f}/tháng), WR {(r > 0).mean():.1%}, "
          f"avgR {r.mean():+.3f}, tổng {r.sum():+.1f}R, maxDD {dd:.1f}R, t {r.mean() / (r.std(ddof=1) / np.sqrt(len(r))):.2f}")
    for lab, m in (("IS ", T.setup_time < SPLIT), ("OOS", T.setup_time >= SPLIT)):
        print(f"    {lab}: {m.sum()} lệnh, avgR {T.r_net[m].mean():+.3f}")
    # lệnh trùng thời gian (tương quan)
    ev = sorted([(x, 1) for x in T.fill_time] + [(x, -1) for x in T.exit_time])
    cur = mx = 0
    for _, d in ev:
        cur += d; mx = max(mx, cur)
    same = T.groupby(T.setup_time.dt.floor("h")).size()
    print(f"    Số lệnh mở cùng lúc tối đa: {mx} | số giờ có >= 2 setup cùng lúc: {(same >= 2).sum()}")

    fig, ax = plt.subplots(figsize=(13, 5))
    ax.plot(T.exit_time, eq, lw=2, color="black", label=f"Tất cả ({len(T)} lệnh)")
    for sym in P.symbol[:16]:
        x = T[T.symbol == sym]
        if len(x):
            ax.plot(x.exit_time, x.r_net.cumsum(), lw=0.8, alpha=0.7, label=sym.replace("USDT", ""))
    ax.axvline(SPLIT, color="gray", ls=":")
    ax.set_title(f"Equity (R, sau phí) — preset {a.preset}, {a.tf}"); ax.grid(alpha=.3)
    ax.legend(ncol=3, fontsize=7)
    fig.tight_layout(); fig.savefig(out / "portfolio.png", dpi=90)
    print("saved ->", out)
