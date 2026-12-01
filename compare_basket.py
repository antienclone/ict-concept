"""So sánh biến thể config trên rổ WATCHLIST (preset v4_ny).  python3 compare_basket.py"""
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

from ict.presets import WATCHLIST
from multi_pair import get_df, med_range, run_symbol

SPLIT = pd.Timestamp("2025-01-01", tz="UTC")
VAR = {
    "v4_ny (hiện tại)": {},
    "biến động <= 1.0": dict(max_vol_ratio=1.0),
    "biến động <= 1.15": dict(max_vol_ratio=1.15),
    "biến động <= 1.3": dict(max_vol_ratio=1.3),
    "biến động <= 1.5": dict(max_vol_ratio=1.5),
    "biến động <= 2.0": dict(max_vol_ratio=2.0),
}


def job(item):
    name, over = item
    btc_range = med_range(get_df("BTCUSDT", "15m", refresh=False))
    T = pd.concat([run_symbol(s, "v4_ny", "15m", btc_range, **over)[0] for s in WATCHLIST], ignore_index=True)
    T = T.sort_values("exit_time")
    r = T.r_net.to_numpy()
    eq = np.cumsum(r)
    yr = T.groupby(T.setup_time.dt.year).r_net.sum().round(0).astype(int).tolist()
    g = lambda m: T.loc[m, "r_net"].mean()
    return dict(cfg=name, n=len(r), per_m=len(r) / 47, WR=(r > 0).mean(), avgR=r.mean(), tongR=r.sum(),
                DD=(eq - np.maximum.accumulate(eq)).min(), t=r.mean() / (r.std(ddof=1) / np.sqrt(len(r))),
                BTC=g(T.symbol == "BTCUSDT"), FX=g(T.symbol != "BTCUSDT"),
                IS=g(T.setup_time < SPLIT), OOS=g(T.setup_time >= SPLIT), theo_nam=yr)


if __name__ == "__main__":
    with ProcessPoolExecutor(6) as ex:
        res = list(ex.map(job, VAR.items()))
    pd.set_option("display.width", 250)
    print(pd.DataFrame(res).round(2).to_string(index=False))
