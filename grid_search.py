"""
Grid search có tách In-Sample / Out-of-Sample.
  IS  : 2023-01-01 -> 2024-12-31  (chọn tham số)
  OOS : 2025-01-01 -> nay          (kiểm chứng, KHÔNG dùng để chọn)
Chạy: python3 grid_search.py
"""
from __future__ import annotations

import itertools
from concurrent.futures import ProcessPoolExecutor

import pandas as pd

from ict.backtest import run, stats, trades_df
from ict.data import load
from ict.detector import Config

SPLIT = pd.Timestamp("2025-01-01", tz="UTC")
KZ = [(7, 10), (12, 16)]  # London + New York killzone (UTC)
EMA_1H200 = {"5m": 2400, "15m": 800, "1h": 200}

GRID = dict(
    tf=["5m", "15m", "1h"],
    swing_len=[3, 5, 8],
    rr=[1.5, 2.0, 3.0],
    entry_mode=["edge", "ce"],
    kz=[False, True],
    ema=[False, True],
    min_fvg_atr=[0.0, 0.5],
)

GRID_SESSION = dict(
    tf=["5m", "15m"],
    liq_source=["session", "both"],
    swing_len=[3, 5],
    rr=[1.5, 2.0, 3.0],
    entry_mode=["edge", "ce"],
    kz=[False, True],
    ema=[False],
    min_fvg_atr=[0.0, 0.5],
)

GRID_CRT = dict(
    tf=["5m", "15m"],
    liq_source=["swing", "session"],
    swing_len=[3],
    entry_mode=["edge", "ce"],
    kz=[False, True],
    ema=[False],
    min_fvg_atr=[0.0],
    crt_mode=["none", "prev", "live", "either"],
    exit=["rr1.5", "rr2", "rr3", "crt"],
)

BARS_PER_H = {"5m": 12, "15m": 4, "1h": 1}
GRID_ERL = dict(
    tf=["5m", "15m"],
    liq_source=["swing", "session"],
    swing_len=[3],
    entry_mode=["edge", "ce"],
    kz=[False, True],
    ema=[False],
    min_fvg_atr=[0.0],
    exit=["erl_swing", "erl_range"],
    min_rr=[1.5, 2.0, 3.0],
    erl_hours=[24, 48],
)

GRID_SWEEP = dict(
    tf=["15m"],
    liq_source=["swing"],
    swing_len=[3],
    entry_mode=["edge", "ce"],
    kz=[True],
    ema=[False],
    min_fvg_atr=[0.0],
    exit=["erl_range"],
    min_rr=[2.0, 3.0],
    erl_hours=[48],
    min_sweep_atr=[0.0, 0.1, 0.25, 0.5],
    sl_buffer_atr=[0.0, 0.25, 0.5, 1.0],
)

_DATA: dict[str, pd.DataFrame] = {}


def _df(tf):
    if tf not in _DATA:
        _DATA[tf] = load("BTCUSDT", tf, "2023-01-01", refresh=False)
    return _DATA[tf]


def job(p: dict) -> dict:
    df = _df(p["tf"])
    ex = p.get("exit")
    rr = p["rr"] if "rr" in p else (float(ex[2:]) if ex and ex.startswith("rr") else 2.0)
    cfg = Config(swing_len=p["swing_len"], rr=rr, entry_mode=p["entry_mode"],
                 crt_mode=p.get("crt_mode", "none"),
                 tp_mode=ex if ex in ("crt", "erl_swing", "erl_range") else "rr",
                 min_rr=p.get("min_rr", 1.0),
                 min_sweep_atr=p.get("min_sweep_atr", 0.0), sl_buffer_atr=p.get("sl_buffer_atr", 0.0),
                 erl_bars=p.get("erl_hours", 48) * BARS_PER_H[p["tf"]],
                 killzones=KZ if p["kz"] else None,
                 ema_filter_len=EMA_1H200[p["tf"]] if p["ema"] else 0,
                 min_fvg_atr=p["min_fvg_atr"], liq_source=p.get("liq_source", "swing"))
    tr, _ = run(df, cfg)
    t = trades_df(tr, df)
    out = dict(p)
    for name, part in (("is", t[t.setup_time < SPLIT] if len(t) else t),
                       ("oos", t[t.setup_time >= SPLIT] if len(t) else t)):
        st = stats(part)
        for key in ("trades", "win_rate", "avg_R", "total_R", "profit_factor", "max_dd_R"):
            out[f"{name}_{key}"] = st.get(key, 0)
        out[f"{name}_avg_R_nofee"] = stats(part, col="r_nofee").get("avg_R", 0)
    if len(t):
        yr = t.groupby(t.setup_time.dt.year)["r_net"].sum()
        out["years_pos"] = int((yr > 0).sum())
        out["years_pos_nofee"] = int((t.groupby(t.setup_time.dt.year)["r_nofee"].sum() > 0).sum())
    return out


if __name__ == "__main__":
    import sys
    name = sys.argv[1] if len(sys.argv) > 1 else "swing"
    if name == "session":
        GRID = GRID_SESSION
    elif name == "crt":
        GRID = GRID_CRT
    elif name == "erl":
        GRID = GRID_ERL
    elif name == "sweep":
        GRID = GRID_SWEEP
    for tf in GRID["tf"]:
        load("BTCUSDT", tf, "2023-01-01")  # cập nhật cache 1 lần ở process chính
    combos = [dict(zip(GRID, v)) for v in itertools.product(*GRID.values())]
    print(f"{len(combos)} configs")
    with ProcessPoolExecutor(8) as ex:
        res = list(ex.map(job, combos, chunksize=4))
    r = pd.DataFrame(res)
    out = "results/grid.csv" if name == "swing" else f"results/grid_{name}.csv"
    r.to_csv(out, index=False)
    print("saved", out)
