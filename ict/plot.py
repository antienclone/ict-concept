"""Vẽ 1 trade để kiểm tra bằng mắt: sweep level, đỉnh/đáy sweep, CHoCH, FVG, entry/SL/TP."""
from __future__ import annotations

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
import pandas as pd


def plot_trade(df: pd.DataFrame, row: pd.Series, path: str, pad_left: int = 60, pad_right: int = 25):
    a = max(0, int(row.sweep_extreme_idx) - pad_left)
    b = min(len(df) - 1, int(row.exit_idx) + pad_right)
    seg = df.iloc[a:b + 1]
    fig, ax = plt.subplots(figsize=(14, 6))
    for i, r in zip(range(a, b + 1), seg.itertuples()):
        col = "#26a69a" if r.c >= r.o else "#ef5350"
        ax.vlines(i, r.l, r.h, color=col, lw=0.8)
        ax.add_patch(Rectangle((i - 0.35, min(r.o, r.c)), 0.7, max(abs(r.c - r.o), 1e-6), color=col))
    fi = int(row.fvg_idx)
    ax.add_patch(Rectangle((fi - 2, row.fvg_bottom), int(row.exit_idx) - fi + 2, row.fvg_top - row.fvg_bottom,
                           color="gold", alpha=0.3, label="FVG"))
    ax.hlines(row.sweep_level, a, int(row.sweep_extreme_idx) + 3, colors="purple", linestyles="--", label="liquidity (swept)")
    ax.hlines(row.choch_level, int(row.sweep_extreme_idx) - 10, int(row.setup_idx), colors="blue", linestyles="--", label="CHoCH level")
    ax.scatter([row.sweep_extreme_idx], [row.sweep_extreme], marker="v" if row.dir == "short" else "^", color="purple", s=80, zorder=5)
    ax.axvline(row.setup_idx, color="gray", lw=0.6, ls=":")
    x0, x1 = int(row.fill_idx), int(row.exit_idx)
    ax.hlines(row.entry, x0, x1, colors="black", label="entry")
    ax.hlines(row.sl, x0, x1, colors="red", label="SL")
    ax.hlines(row.tp, x0, x1, colors="green", label="TP")
    ax.set_title(f"{row.dir.upper()} {row.setup_time:%Y-%m-%d %H:%M} UTC  result={row.result}  R={row.r_net:.2f}")
    ax.legend(loc="best", fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=90)
    plt.close(fig)
