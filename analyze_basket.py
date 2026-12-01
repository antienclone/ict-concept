"""
Phân tích lệnh thua của rổ BTC + EURUSD, GBPUSD, AUDUSD, NZDUSD (preset v4_ny).
  python3 analyze_basket.py            # phân tích + chart lệnh thua (mặc định v4_ny)
  python3 analyze_basket.py --preset v5
  python3 analyze_basket.py --mgmt     # thêm test quản lý lệnh (BE / chốt 1 phần / time stop)
Một yếu tố chỉ được coi là "thật" nếu cùng chiều ở BTC & FX, và ở IS (2023-24) & OOS (2025-26).
"""
from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

from ict.backtest import Mgmt
from ict.plot import plot_trade
from ict.presets import WATCHLIST
from multi_pair import get_df, med_range, run_symbol

pd.set_option("display.width", 250)
PRESET = sys.argv[sys.argv.index("--preset") + 1] if "--preset" in sys.argv else "v4_ny"
TF = "15m"
SPLIT = pd.Timestamp("2025-01-01", tz="UTC")
OUT = Path(f"results/basket_losses_{PRESET}")


def atr(seg):
    H, L, C = seg.h.to_numpy(), seg.l.to_numpy(), seg.c.to_numpy()
    tr = np.r_[np.nan, np.maximum(H[1:] - L[1:], np.maximum(abs(H[1:] - C[:-1]), abs(L[1:] - C[:-1])))]
    return pd.Series(tr).ewm(alpha=1 / 14).mean().to_numpy()


def enrich(seg: pd.DataFrame, t: pd.DataFrame) -> pd.DataFrame:
    """Đặc điểm lúc setup (không look-ahead) + chẩn đoán sau lệnh (MFE...)."""
    O, H, L, C = (seg[c].to_numpy() for c in ("o", "h", "l", "c"))
    A = atr(seg)
    A_med = pd.Series(A).rolling(96 * 20, min_periods=96).median().to_numpy()
    t = t.copy()
    k = t.setup_idx.astype(int).to_numpy()
    f = t.fill_idx.astype(int).to_numpy()
    e = t.exit_idx.astype(int).to_numpy()
    sgn = np.where(t.dir == "long", 1, -1)
    risk = (t.entry - t.sl).abs().to_numpy()
    lo = np.array([L[max(0, i - 192): i + 1].min() for i in k])
    hi = np.array([H[max(0, i - 192): i + 1].max() for i in k])
    pos = (t.entry.to_numpy() - lo) / np.where(hi > lo, hi - lo, np.nan)
    t["PD (0=discount đúng hướng)"] = np.where(sgn == 1, pos, 1 - pos)
    t["xu hướng 4 ngày"] = np.where(sgn * (C[k] - C[np.maximum(k - 384, 0)]) > 0, "cùng hướng", "ngược hướng")
    t["xu hướng 24h"] = np.where(sgn * (C[k] - C[np.maximum(k - 96, 0)]) > 0, "cùng hướng", "ngược hướng")
    t["displacement (thân nến CHoCH/ATR)"] = np.abs(C[k] - O[k]) / A[k]
    t["độ sâu quét/ATR"] = (t.sweep_extreme - t.sweep_level).abs().to_numpy() / A[k]
    t["FVG/ATR"] = (t.fvg_top - t.fvg_bottom).to_numpy() / A[k]
    t["biến động (ATR/ATR 20 ngày)"] = A[k] / A_med[k]
    t["RR kế hoạch"] = (t.tp - t.entry).abs().to_numpy() / risk
    t["SL/ATR"] = risk / A[k]
    t["số nến chờ khớp"] = f - k
    t["số nến quét→CHoCH"] = k - t.sweep_extreme_idx.astype(int).to_numpy()
    ny = t.setup_time.dt.tz_convert("America/New_York")
    t["phiên"] = np.where(ny.dt.hour < 7, "London", "NY AM")
    t["thứ"] = t.setup_time.dt.day_name().str[:3]
    # chẩn đoán sau lệnh
    mfe, tp_after = [], []
    for i in range(len(t)):
        seg_f = slice(f[i] + 1, e[i] + 1)
        if e[i] > f[i]:
            fav = (H[seg_f].max() - t.entry.iat[i]) if sgn[i] == 1 else (t.entry.iat[i] - L[seg_f].min())
        else:
            fav = 0.0
        mfe.append(max(fav, 0) / risk[i])
        post = slice(e[i] + 1, e[i] + 193)
        tp_after.append(bool((H[post].max() >= t.tp.iat[i]) if sgn[i] == 1 else (L[post].min() <= t.tp.iat[i])) if e[i] + 1 < len(H) else False)
    t["mfe_R"] = mfe
    t["tp_sau_sl_48h"] = tp_after
    t["nhom"] = np.where(t.symbol == "BTCUSDT", "BTC", "FX")
    t["giai_doan"] = np.where(t.setup_time < SPLIT, "IS", "OOS")
    t["thang"] = t.r_net > 0
    return t


def collect(mgmt: Mgmt | None = None):
    btc_range = med_range(get_df("BTCUSDT", TF, refresh=False))
    allt, seg_map = [], {}
    for sym in WATCHLIST:
        _, segs, _ = run_symbol(sym, PRESET, TF, btc_range, mgmt)
        for seg, t in segs:
            allt.append(enrich(seg, t))
            seg_map.setdefault(sym, []).append((seg, t))
    return pd.concat(allt, ignore_index=True), seg_map


def feature_table(T: pd.DataFrame, col: str) -> pd.DataFrame:
    x = T[col]
    if x.dtype.kind in "fi" and x.nunique() > 6:
        q = x.quantile([1 / 3, 2 / 3]).to_numpy()
        b = pd.Series(np.select([x <= q[0], x <= q[1]], [f"thấp ≤{q[0]:.2f}", f"giữa ≤{q[1]:.2f}"], f"cao >{q[1]:.2f}"), index=T.index)
    else:
        b = x.astype(str)
    rows = {}
    for lab, m in (("TẤT CẢ", slice(None)), ("BTC", T.nhom == "BTC"), ("FX", T.nhom == "FX"),
                   ("IS", T.giai_doan == "IS"), ("OOS", T.giai_doan == "OOS")):
        sub = T.loc[m]
        g = sub.groupby(b.loc[sub.index])
        rows[lab] = pd.DataFrame({"n": g.size(), "WR": g.thang.mean(), "avgR": g.r_net.mean()})
    return pd.concat(rows, axis=1).round(2)


def mgmt_job(item):
    name, m = item
    T, _ = collect(m)
    r = T.r_net.to_numpy()
    eq = np.cumsum(r[np.argsort(T.exit_time.to_numpy())])
    return dict(cach=name, n=len(r), WR=(r > 0).mean(), avgR=r.mean(), tongR=r.sum(),
                DD=(eq - np.maximum.accumulate(eq)).min(),
                BTC=T[T.nhom == "BTC"].r_net.mean(), FX=T[T.nhom == "FX"].r_net.mean(),
                IS=T[T.giai_doan == "IS"].r_net.mean(), OOS=T[T.giai_doan == "OOS"].r_net.mean())


if __name__ == "__main__":
    T, seg_map = collect()
    L = T[~T.thang]
    print(f"Rổ {WATCHLIST}: {len(T)} lệnh, thắng {T.thang.sum()}, thua {len(L)}, avgR {T.r_net.mean():+.3f}\n")

    print("=== 1) Kiểu thua ===")
    cats = pd.DataFrame({
        "SL ngay nến khớp": L.bars_held.eq(0),
        "đi ngược ngay (MFE<0.5R)": L.mfe_R < 0.5,
        "đã lời >=1R rồi quay đầu": L.mfe_R >= 1,
        "đã lời >=2R rồi quay đầu": L.mfe_R >= 2,
        "bị quét SL rồi chạy tới TP (48h)": L.tp_sau_sl_48h,
    })
    print(pd.concat({"BTC": cats[L.nhom == "BTC"].sum(), "FX": cats[L.nhom == "FX"].sum(),
                     "tổng": cats.sum(), "% lệnh thua": (cats.mean() * 100).round(0)}, axis=1).to_string())

    print("\n=== 2) Thang R: winrate nếu TP cố định tại xR (giữ tới khi SL) ===")
    for x in (1, 1.5, 2, 3):
        p = (T.mfe_R >= x) | (T.thang & (T["RR kế hoạch"] >= x))
        print(f"  {x}R: WR {p.mean():.0%} (hoà vốn {1 / (1 + x):.0%}) -> kỳ vọng trước phí {p.mean() * x - (1 - p.mean()):+.2f}R")

    print("\n=== 3) Đặc điểm lệnh (avgR theo nhóm; tin khi BTC/FX/IS/OOS cùng chiều) ===")
    feats = ["phiên", "dir", "thứ", "xu hướng 4 ngày", "xu hướng 24h", "PD (0=discount đúng hướng)",
             "displacement (thân nến CHoCH/ATR)", "độ sâu quét/ATR", "FVG/ATR", "biến động (ATR/ATR 20 ngày)",
             "RR kế hoạch", "SL/ATR", "số nến chờ khớp", "số nến quét→CHoCH"]
    for c in feats:
        print(f"\n--- {c}")
        print(feature_table(T, c).to_string())

    # chart lệnh thua
    for sym, lst in seg_map.items():
        d = OUT / "charts" / sym
        d.mkdir(parents=True, exist_ok=True)
        for f in d.glob("*.png"):
            f.unlink()
        for seg, t in lst:
            tt = enrich(seg, t)
            for _, row in tt[tt.r_net <= 0].iterrows():
                tag = "_quetSL" if row.tp_sau_sl_48h else ""
                fn = f"{row.setup_time:%Y%m%d_%H%M}_{row.dir}_mfe{row.mfe_R:.1f}R{tag}.png"
                plot_trade(seg, row, str(d / fn), pad_left=150, pad_right=60)
    T.to_csv(OUT / "trades_features.csv", index=False)
    print(f"\nChart lệnh thua -> {OUT / 'charts'}")

    if "--mgmt" in sys.argv:
        V = {
            "giữ tới SL/TP (hiện tại)": Mgmt(),
            "BE khi đạt 1R": Mgmt(be_at_r=1),
            "BE khi đạt 1.5R": Mgmt(be_at_r=1.5),
            "BE khi đạt 2R": Mgmt(be_at_r=2),
            "BE+0.1R khi đạt 2R": Mgmt(be_at_r=2, be_offset_r=0.1),
            "SL về +1R khi đạt 3R": Mgmt(be_at_r=3, be_offset_r=1.0),
            "chốt 50% @1.5R + BE": Mgmt(partial_at_r=1.5, be_at_r=1.5),
            "chốt 50% @2R + BE": Mgmt(partial_at_r=2, be_at_r=2),
            "chốt 50% @2R, không BE": Mgmt(partial_at_r=2),
            "chốt 30% @2R + BE": Mgmt(partial_at_r=2, partial_frac=0.3, be_at_r=2),
            "time stop 24h": Mgmt(max_hold_bars=96),
            "time stop 48h": Mgmt(max_hold_bars=192),
        }
        with ProcessPoolExecutor(6) as ex:
            res = list(ex.map(mgmt_job, V.items()))
        print("\n=== 4) Quản lý lệnh (rổ 5 cặp, sau phí) ===")
        print(pd.DataFrame(res).round(3).to_string(index=False))
