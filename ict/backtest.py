"""
Backtest engine bar-by-bar, không look-ahead.

Thứ tự xử lý tại nến k:
  1. Quản lý lệnh đang mở bằng OHLC nến k (SL/TP).
  2. Kiểm tra lệnh limit đang chờ có khớp ở nến k không.
  3. Đưa nến k (đã đóng) vào detector -> setup mới chỉ có hiệu lực từ nến k+1.

Giả định bảo thủ:
  - Nến chạm cả SL và TP -> tính SL.
  - Nến khớp entry mà cũng chạm SL -> tính SL; TP không tính trong nến khớp.
  - Giá chạy tới TP trước khi khớp -> huỷ lệnh (missed).
  - Mỗi thời điểm chỉ 1 vị thế; setup mới thay lệnh chờ cũ.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np
import pandas as pd

from .detector import Bar, Config, ICTDetector, Setup


@dataclass
class Fees:
    maker: float = 0.0002   # entry limit + TP limit
    taker: float = 0.0005   # SL stop-market
    slippage_sl: float = 0.0002


@dataclass
class Mgmt:
    """Quản lý lệnh sau khi khớp (mặc định: tắt hết = giữ tới SL/TP)."""
    be_at_r: float = 0.0        # giá đạt xR -> dời SL về entry + be_offset_r (có hiệu lực từ nến sau)
    be_offset_r: float = 0.0
    partial_at_r: float = 0.0   # chốt partial_frac vị thế tại xR (limit)
    partial_frac: float = 0.5
    max_hold_bars: int = 0      # giữ quá N nến -> đóng theo giá close


@dataclass
class Trade:
    setup: Setup
    fill_idx: int
    fill_price: float
    exit_idx: int = -1
    exit_price: float = 0.0
    result: str = ""     # tp | sl | be | time | eod
    r_gross: float = 0.0
    r_net: float = 0.0
    r_nofee: float = 0.0   # không phí, không trượt giá
    cur_sl: Optional[float] = None
    rem: float = 1.0       # phần vị thế còn lại
    be_done: bool = False
    partial_done: bool = False


def run(df: pd.DataFrame, cfg: Config, fees: Fees = Fees(), mgmt: Mgmt = Mgmt()) -> tuple[list[Trade], dict]:
    det = ICTDetector(cfg)
    bars = [Bar(int(r.t), r.o, r.h, r.l, r.c, r.v) for r in df.itertuples(index=False)]
    order: Optional[Setup] = None
    pos: Optional[Trade] = None
    trades: list[Trade] = []
    counts = {"sweep": 0, "setup": 0, "filtered_crt": 0, "filtered_weekend": 0, "filtered_htf_trend": 0,
              "filtered_premium_discount": 0, "filtered_volatility": 0, "choch_no_setup": 0, "filtered_killzone": 0,
              "filtered_ema": 0, "missed": 0, "expired": 0, "replaced": 0, "skipped_in_pos": 0}

    def book(tr: Trade, raw: float, res: str, frac: float):
        """Ghi nhận R cho một phần vị thế."""
        s = tr.setup
        sign = 1 if s.dir == "long" else -1
        risk = s.risk
        slip = fees.slippage_sl if res in ("sl", "be") else 0.0
        px = raw * (1 - sign * slip)
        exit_fee = fees.maker if res in ("tp", "partial") else fees.taker
        fee = tr.fill_price * fees.maker + px * exit_fee
        tr.r_nofee += frac * sign * (raw - tr.fill_price) / risk
        tr.r_gross += frac * sign * (px - tr.fill_price) / risk
        tr.r_net += frac * (sign * (px - tr.fill_price) - fee) / risk
        tr.rem -= frac
        return px

    def close(tr: Trade, k: int, raw: float, res: str):
        px = book(tr, raw, res, tr.rem)
        tr.exit_idx, tr.exit_price, tr.result = k, px, res
        trades.append(tr)

    for k, b in enumerate(bars):
        # 1) quản lý vị thế (SL kiểm tra trước = bảo thủ)
        if pos is not None:
            s = pos.setup
            sl = pos.cur_sl if pos.cur_sl is not None else s.sl
            sl_tag = "be" if pos.be_done else "sl"
            sign = 1 if s.dir == "long" else -1
            risk = s.risk
            fav = (b.h - pos.fill_price) if sign == 1 else (pos.fill_price - b.l)
            hit_sl = (b.l <= sl) if sign == 1 else (b.h >= sl)
            hit_tp = (b.h >= s.tp) if sign == 1 else (b.l <= s.tp)
            if hit_sl:
                close(pos, k, min(sl, b.o) if sign == 1 else max(sl, b.o), sl_tag); pos = None
            else:
                if mgmt.partial_at_r > 0 and not pos.partial_done and fav >= mgmt.partial_at_r * risk and not hit_tp:
                    book(pos, pos.fill_price + sign * mgmt.partial_at_r * risk, "partial", mgmt.partial_frac)
                    pos.partial_done = True
                if hit_tp:
                    close(pos, k, s.tp, "tp"); pos = None
                else:
                    if mgmt.be_at_r > 0 and not pos.be_done and fav >= mgmt.be_at_r * risk:
                        pos.cur_sl = pos.fill_price + sign * mgmt.be_offset_r * risk
                        pos.be_done = True
                    if mgmt.max_hold_bars > 0 and k - pos.fill_idx >= mgmt.max_hold_bars:
                        close(pos, k, b.c, "time"); pos = None

        # 2) lệnh chờ
        if order is not None and pos is None:
            s = order
            if k > s.expires_idx:
                counts["expired"] += 1; order = None
            elif s.dir == "long":
                if b.l <= s.entry:
                    px = min(s.entry, b.o)
                    pos = Trade(s, k, px); order = None
                    if b.l <= s.sl:
                        close(pos, k, s.sl, "sl"); pos = None
                elif b.h >= s.tp:
                    counts["missed"] += 1; order = None
            else:
                if b.h >= s.entry:
                    px = max(s.entry, b.o)
                    pos = Trade(s, k, px); order = None
                    if b.h >= s.sl:
                        close(pos, k, s.sl, "sl"); pos = None
                elif b.l <= s.tp:
                    counts["missed"] += 1; order = None

        # 3) detector
        for ev in det.update(b):
            t = ev["type"]
            if t in counts:
                counts[t] += 1
            if t == "setup":
                if pos is not None:
                    counts["skipped_in_pos"] += 1
                    continue
                if order is not None:
                    counts["replaced"] += 1
                order = ev["setup"]

    if pos is not None:
        close(pos, len(bars) - 1, bars[-1].c, "eod")
    return trades, counts


def trades_df(trades: list[Trade], df: pd.DataFrame) -> pd.DataFrame:
    if not trades:
        return pd.DataFrame()
    ts = df["t"].to_numpy()
    rows = []
    for tr in trades:
        s = tr.setup
        rows.append({
            "dir": s.dir,
            "setup_time": pd.to_datetime(s.created_t, unit="ms", utc=True),
            "fill_time": pd.to_datetime(ts[tr.fill_idx], unit="ms", utc=True),
            "exit_time": pd.to_datetime(ts[tr.exit_idx], unit="ms", utc=True),
            "sweep_level": s.sweep_level, "sweep_extreme": s.sweep_extreme, "choch_level": s.choch_level,
            "fvg_top": s.fvg_top, "fvg_bottom": s.fvg_bottom,
            "entry": tr.fill_price, "sl": s.sl, "tp": s.tp, "exit": tr.exit_price,
            "risk_pct": s.risk / s.entry * 100, "result": tr.result, "partial": tr.partial_done,
            "r_gross": tr.r_gross, "r_net": tr.r_net, "r_nofee": tr.r_nofee,
            "bars_held": tr.exit_idx - tr.fill_idx,
            "setup_idx": s.created_idx, "fill_idx": tr.fill_idx, "exit_idx": tr.exit_idx,
            "sweep_extreme_idx": s.sweep_extreme_idx, "fvg_idx": s.fvg_idx,
        })
    return pd.DataFrame(rows)


def stats(tdf: pd.DataFrame, risk_per_trade: float = 0.01, col: str = "r_net") -> dict:
    if tdf.empty:
        return {"trades": 0}
    r = tdf[col].to_numpy()
    eq = np.cumsum(r)
    dd = eq - np.maximum.accumulate(np.concatenate([[0], eq]))[1:]
    wins = r[r > 0].sum()
    losses = -r[r < 0].sum()
    streak = mx = 0
    for x in r:
        streak = streak + 1 if x < 0 else 0
        mx = max(mx, streak)
    comp = float(np.prod(1 + r * risk_per_trade) - 1)
    return {
        "trades": len(r),
        "win_rate": float((r > 0).mean()),
        "avg_R": float(r.mean()),
        "total_R": float(r.sum()),
        "profit_factor": float(wins / losses) if losses > 0 else float("inf"),
        "max_dd_R": float(dd.min()),
        "max_losing_streak": mx,
        "return_1pct_risk": comp,
        "long_n": int((tdf["dir"] == "long").sum()),
        "long_avgR": float(tdf.loc[tdf["dir"] == "long", col].mean()) if (tdf["dir"] == "long").any() else 0.0,
        "short_n": int((tdf["dir"] == "short").sum()),
        "short_avgR": float(tdf.loc[tdf["dir"] == "short", col].mean()) if (tdf["dir"] == "short").any() else 0.0,
    }
