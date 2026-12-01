"""
Phân tích nguyên nhân winrate thấp.
  python3 analyze_winrate.py
1) Thang R: xác suất giá chạm xR trước khi chạm SL (trong 48h sau khi khớp) -> winrate nếu đặt TP tại xR.
2) Đặc điểm lúc setup (không look-ahead) -> winrate / avgR theo từng nhóm.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ict.backtest import run, trades_df
from ict.data import load
from ict.detector import Config

pd.set_option("display.width", 220)
KZ = [(7, 10), (12, 16)]
BASE = dict(entry_mode="edge", tp_mode="erl_range", min_rr=2, erl_bars=192, min_sweep_atr=0.1, sl_buffer_atr=0.5)
SAMPLES = {"v2 (killzone)": Config(killzones=KZ, **BASE), "rộng (không killzone)": Config(**BASE)}

df = load("BTCUSDT", "15m", "2023-01-01", refresh=False)
O, H, L, C, T = (df[c].to_numpy() for c in ("o", "h", "l", "c", "t"))
tr_ = np.r_[np.nan, np.maximum(H[1:] - L[1:], np.maximum(abs(H[1:] - C[:-1]), abs(L[1:] - C[:-1])))]
ATR = pd.Series(tr_).ewm(alpha=1 / 14).mean().to_numpy()
ATR_MED = pd.Series(ATR).rolling(96 * 30, min_periods=96).median().to_numpy()  # ATR trung vị 30 ngày
day = pd.to_datetime(T, unit="ms", utc=True).floor("D")
DAY_OPEN = pd.Series(O).groupby(day).transform("first").to_numpy()


def r_ladder(t: pd.DataFrame, horizon=192, levels=(0.5, 1, 1.5, 2, 3, 4, 5)) -> pd.DataFrame:
    """P(chạm xR trước SL) trong `horizon` nến kể từ nến khớp. Nến chạm cả 2 -> tính SL."""
    hit = {x: 0 for x in levels}
    for r in t.itertuples():
        risk = abs(r.entry - r.sl)
        long = r.dir == "long"
        best = 0.0
        for k in range(int(r.fill_idx), min(int(r.fill_idx) + horizon, len(H))):
            sl_hit = L[k] <= r.sl if long else H[k] >= r.sl
            if sl_hit:
                break
            if k > r.fill_idx:  # không tính lãi trong nến khớp (giống engine)
                fav = (H[k] - r.entry) if long else (r.entry - L[k])
                best = max(best, fav / risk)
        for x in levels:
            hit[x] += best >= x
    n = len(t)
    rows = []
    for x in levels:
        p = hit[x] / n
        rows.append({"TP tại": f"{x}R", "winrate": p, "winrate hoà vốn": 1 / (1 + x),
                     "kỳ vọng (R, trước phí)": p * x - (1 - p)})
    return pd.DataFrame(rows)


def features(t: pd.DataFrame) -> pd.DataFrame:
    f = pd.DataFrame(index=t.index)
    sgn = np.where(t.dir == "long", 1, -1)
    k = t.setup_idx.astype(int).to_numpy()
    # premium/discount: vị trí entry trong range 48h (0 = đáy, 1 = đỉnh); quy về "càng nhỏ càng discount" theo hướng lệnh
    lo = np.array([L[max(0, i - 192): i + 1].min() for i in k])
    hi = np.array([H[max(0, i - 192): i + 1].max() for i in k])
    pos = (t.entry.to_numpy() - lo) / (hi - lo)
    f["PD (0=discount đúng hướng, 1=premium sai hướng)"] = np.where(sgn == 1, pos, 1 - pos)
    f["entry so với Daily Open (đúng hướng = discount long / premium short)"] = np.where(
        sgn * (DAY_OPEN[k] - t.entry.to_numpy()) > 0, "đúng (dưới DO khi long)", "sai")
    ret24 = C[k] / C[np.maximum(k - 96, 0)] - 1
    f["xu hướng 24h cùng hướng lệnh"] = np.where(sgn * ret24 > 0, "cùng", "ngược")
    ret4d = C[k] / C[np.maximum(k - 384, 0)] - 1
    f["xu hướng 4 ngày cùng hướng lệnh"] = np.where(sgn * ret4d > 0, "cùng", "ngược")
    body = np.abs(C[k] - O[k]) / ATR[k]
    f["displacement: thân nến CHoCH / ATR"] = body
    f["độ sâu quét / ATR"] = (t.sweep_extreme - t.sweep_level).abs().to_numpy() / ATR[k]
    f["FVG / ATR"] = (t.fvg_top - t.fvg_bottom).to_numpy() / ATR[k]
    f["số nến từ đỉnh quét tới CHoCH"] = k - t.sweep_extreme_idx.astype(int).to_numpy()
    f["biến động: ATR / ATR trung vị 30 ngày"] = ATR[k] / ATR_MED[k]
    f["RR kế hoạch"] = ((t.tp - t.entry).abs() / (t.entry - t.sl).abs()).to_numpy()
    f["risk %"] = t.risk_pct.to_numpy()
    hrs = t.setup_time.dt.hour
    f["phiên"] = np.select([hrs < 7, hrs < 12, hrs < 16], ["Á", "London", "NY"], "chiều/tối")
    f["hướng"] = t.dir.to_numpy()
    f["thứ"] = t.setup_time.dt.day_name().str[:3].to_numpy()
    return f


def bucket_table(t: pd.DataFrame, f: pd.DataFrame, col: str) -> pd.DataFrame:
    x = f[col]
    if x.dtype.kind in "fi" and x.nunique() > 6:
        b = pd.qcut(x, 3, duplicates="drop")
        b = b.cat.rename_categories([f"thấp ({i.left:.2f}-{i.right:.2f})" for i in b.cat.categories][:1] +
                                    [f"giữa ({i.left:.2f}-{i.right:.2f})" for i in b.cat.categories][1:2] +
                                    [f"cao ({i.left:.2f}-{i.right:.2f})" for i in b.cat.categories][2:])
    else:
        b = x
    g = pd.DataFrame({"b": b, "win": t.result.eq("tp"), "r": t.r_net}).groupby("b", observed=True)
    return g.agg(n=("win", "size"), winrate=("win", "mean"), avgR=("r", "mean")).round(2)


if __name__ == "__main__":
    data = {}
    for name, cfg in SAMPLES.items():
        tr, _ = run(df, cfg)
        t = trades_df(tr, df)
        data[name] = (t, features(t))
        print(f"\n######## {name}: {len(t)} lệnh, winrate {t.result.eq('tp').mean():.2f}, avgR {t.r_net.mean():+.2f}")
        print("\n--- Thang R (TP cố định tại xR, giữ tối đa 48h) ---")
        print(r_ladder(t).round(2).to_string(index=False))

    print("\n\n######## Đặc điểm lệnh thắng/thua  [v2 | mẫu rộng]")
    names = list(data)
    for col in data[names[0]][1].columns:
        a = bucket_table(*data[names[0]], col)
        b = bucket_table(*data[names[1]], col)
        print(f"\n--- {col}")
        print(pd.concat({names[0]: a, names[1]: b}, axis=1).to_string())
