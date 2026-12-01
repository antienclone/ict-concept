"""Chart PNG cho alert setup: nến gần nhất + level quét, CHoCH, FVG, entry/SL/TP."""
from __future__ import annotations

import io

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

from ict.detector import Bar, Setup


def setup_chart(bars: list[Bar], s: Setup, title: str, lookback: int = 120, ahead: int = 25) -> bytes:
    n = len(bars)
    a = max(0, min(s.sweep_extreme_idx - 40, n - lookback))
    seg = bars[a:n]
    fig, ax = plt.subplots(figsize=(11, 5.5))
    for i, b in enumerate(seg, start=a):
        col = "#26a69a" if b.c >= b.o else "#ef5350"
        ax.vlines(i, b.l, b.h, color=col, lw=0.8)
        ax.add_patch(Rectangle((i - 0.35, min(b.o, b.c)), 0.7, max(abs(b.c - b.o), 1e-12), color=col))
    x1 = n - 1 + ahead
    ax.add_patch(Rectangle((s.fvg_idx - 2, s.fvg_bottom), x1 - s.fvg_idx + 2, s.fvg_top - s.fvg_bottom,
                           color="gold", alpha=0.3, label="FVG"))
    ax.hlines(s.sweep_level, a, s.sweep_extreme_idx + 3, colors="purple", linestyles="--", label="thanh khoản bị quét")
    ax.hlines(s.choch_level, max(a, s.sweep_extreme_idx - 15), s.created_idx, colors="blue", linestyles="--",
              label="CHoCH")
    ax.scatter([s.sweep_extreme_idx], [s.sweep_extreme], marker="v" if s.dir == "short" else "^",
               color="purple", s=80, zorder=5)
    ax.axvline(s.created_idx, color="gray", lw=0.6, ls=":")
    for y, c, lab in ((s.entry, "black", "entry"), (s.sl, "red", "SL"), (s.tp, "green", "TP (ERL)")):
        ax.hlines(y, s.created_idx, x1, colors=c, label=lab)
    lo = min(min(b.l for b in seg), s.sl, s.tp)
    hi = max(max(b.h for b in seg), s.sl, s.tp)
    pad = (hi - lo) * 0.03
    ax.set_ylim(lo - pad, hi + pad)
    ax.set_xlim(a - 1, x1 + 1)
    ax.set_title(title)
    ax.legend(loc="center left", bbox_to_anchor=(1.01, 0.5), fontsize=8)
    ax.grid(alpha=0.2)
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=85)
    plt.close(fig)
    return buf.getvalue()
