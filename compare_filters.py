"""So sánh biến thể trên cấu hình v3.  python3 compare_filters.py"""
import numpy as np
import pandas as pd
from concurrent.futures import ProcessPoolExecutor

from ict.backtest import run, trades_df
from ict.data import load
from ict.detector import Config

KZ = [(7, 10), (12, 16)]
BASE = dict(entry_mode="edge", killzones=KZ, tp_mode="erl_range", min_rr=2, erl_bars=192,
            min_sweep_atr=0.1, sl_buffer_atr=0.5, skip_weekend=True)
VAR = {
    "leg_origin, CHoCH <= 24 nến": dict(choch_mode="leg_origin"),
    "leg_origin, CHoCH <= 16 nến": dict(choch_mode="leg_origin", choch_max_bars=16),
    "leg_origin, CHoCH <= 12 nến": dict(choch_mode="leg_origin", choch_max_bars=12),
    "leg_origin, CHoCH <= 8 nến": dict(choch_mode="leg_origin", choch_max_bars=8),
    "leg_origin, CHoCH <= 4 nến": dict(choch_mode="leg_origin", choch_max_bars=4),
    "last_swing, CHoCH <= 12 nến": dict(choch_max_bars=12),
    "last_swing, CHoCH <= 8 nến": dict(choch_max_bars=8),
}


def job(item):
    name, kw = item
    df = load("BTCUSDT", "15m", "2023-01-01", refresh=False)
    tr, _ = run(df, Config(**{**BASE, **kw}))
    t = trades_df(tr, df)
    r = t.r_net.to_numpy()
    y = t.setup_time.dt.year
    isr, oos = t[y < 2025].r_net, t[y >= 2025].r_net
    dd = (np.cumsum(r) - np.maximum.accumulate(np.cumsum(r))).min()
    return dict(cfg=name, n=len(r), WR=(r > 0).mean(), avgR=r.mean(),
                t=r.mean() / (r.std(ddof=1) / np.sqrt(len(r))),
                IS_avgR=isr.mean(), OOS_avgR=oos.mean(), OOS_WR=(oos > 0).mean(), DD=dd,
                theo_nam=t.groupby(y).r_net.sum().round(0).astype(int).tolist())


if __name__ == "__main__":
    with ProcessPoolExecutor(8) as ex:
        res = list(ex.map(job, VAR.items()))
    pd.set_option("display.width", 250)
    print(pd.DataFrame(res).round(2).to_string(index=False))
