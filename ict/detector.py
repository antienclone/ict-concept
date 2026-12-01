"""
ICT setup detector — Liquidity Sweep -> CHoCH -> FVG -> chờ entry.

Thiết kế dạng STREAMING: gọi `update(bar)` cho từng nến ĐÃ ĐÓNG.
Backtest và bot live (FastAPI + Telegram) dùng chung class này,
nên logic giống hệt nhau và không có look-ahead.

Concept (ví dụ phía SHORT, LONG là đối xứng):
  1. Swing high được xác nhận bằng fractal (swing_len nến mỗi bên).
     Swing high chưa bị lấy = thanh khoản (buy-side liquidity) nằm phía trên.
  2. SWEEP: giá wick lên trên swing high đó nhưng trong tối đa
     `sweep_reclaim_bars` nến phải ĐÓNG CỬA quay lại dưới level
     -> quét thanh khoản (nếu không đóng lại được thì là breakout, bỏ).
  3. CHoCH: sau sweep, giá ĐÓNG CỬA dưới swing low gần nhất trước đỉnh sweep
     (swing low tạo ra nhịp đẩy lên lấy thanh khoản) trong `choch_max_bars` nến.
  4. FVG: trong nhịp displacement từ đỉnh sweep tới nến CHoCH phải có
     bearish FVG (low[i-2] > high[i]) chưa bị lấp -> đó là vùng chờ entry.
  5. SETUP: đặt lệnh limit tại FVG (edge / CE 50% / far),
     SL trên đỉnh sweep + buffer, TP = RR cố định.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Optional


@dataclass
class Bar:
    t: int  # open time, ms UTC
    o: float
    h: float
    l: float
    c: float
    v: float = 0.0

    @property
    def dt(self) -> datetime:
        return datetime.fromtimestamp(self.t / 1000, tz=timezone.utc)


@dataclass
class Config:
    swing_len: int = 3              # fractal: số nến mỗi bên để xác nhận swing
    liq_lookback: int = 96          # swing còn được coi là thanh khoản trong bao nhiêu nến
    sweep_reclaim_bars: int = 2     # số nến tối đa để đóng cửa quay lại sau khi wick qua level
    choch_max_bars: int = 24        # sau sweep phải có CHoCH trong bao nhiêu nến
    min_fvg_pct: float = 0.0005     # FVG tối thiểu (0.05% giá)
    min_fvg_atr: float = 0.0        # FVG tối thiểu theo ATR14 (displacement thật), 0 = tắt
    fvg_pick: str = "last"          # last | first | largest
    entry_mode: str = "ce"          # edge | ce | far
    sl_buffer_pct: float = 0.0005   # buffer SL ngoài đỉnh/đáy sweep
    sl_buffer_atr: float = 0.0      # cộng thêm buffer SL = x * ATR14 (tránh bị quét SL)
    min_sweep_atr: float = 0.0      # độ sâu quét tối thiểu: |đỉnh sweep - level| >= x * ATR14
    # Cách xác định level CHoCH (ví dụ setup short):
    #   "last_swing" : swing low nhỏ gần nhất trước đỉnh quét (cấu trúc nội bộ, dễ phá)
    #   "leg_origin" : đáy thấp nhất từ lúc hình thành level thanh khoản tới đỉnh quét
    #                  = đáy của nhịp đã đẩy giá lên lấy thanh khoản
    #   "major_swing": swing low fractal `major_swing_len` gần nhất trước đỉnh quét
    #   "strict"     : phải đóng cửa qua CẢ last_swing và leg_origin (lấy level xa hơn)
    choch_mode: str = "last_swing"
    major_swing_len: int = 8
    max_vol_ratio: float = 0.0      # >0: bỏ setup khi ATR14 / ATR14 trung vị `vol_lookback_bars` > ngưỡng
    vol_lookback_bars: int = 1920   # 15m: 1920 nến = 20 ngày
    skip_weekend: bool = False      # bỏ setup thứ 7, chủ nhật (UTC)
    htf_trend_bars: int = 0         # >0: chỉ vào lệnh cùng hướng giá N nến gần nhất (15m: 384 = 4 ngày)
    max_pd: float = 1.0             # vị trí entry trong range erl_bars: long phải <= max_pd (discount),
                                    # short phải >= 1 - max_pd (premium). 1.0 = tắt
    rr: float = 2.0
    min_risk_pct: float = 0.002     # bỏ setup có SL quá sát (nhiễu/phí ăn hết)
    max_risk_pct: float = 0.03      # bỏ setup có SL quá xa
    order_expiry_bars: int = 20     # lệnh chờ hết hạn sau N nến
    killzones: Optional[list] = None  # [(start_h, end_h), ...] giờ UTC, None = không lọc
    killzone_tz: Optional[str] = None # vd "America/New_York": killzones tính theo giờ địa phương (tự xử lý DST)
    ema_filter_len: int = 0         # >0: long chỉ khi close > EMA, short khi close < EMA
    directions: tuple = ("long", "short")
    # nguồn thanh khoản: "swing" (fractal), "session" (PDH/PDL + Asia range 00-06 UTC), "both"
    liq_source: str = "swing"
    session_liq_hours: int = 24     # level session còn hiệu lực bao nhiêu giờ
    # CRT khung D (Candle Range Theory) làm bias:
    #   "none"  : không lọc
    #   "prev"  : nến D hôm qua quét đỉnh/đáy nến D hôm kia và đóng cửa lại trong range -> bias cho hôm nay
    #   "live"  : nến D hôm nay đã quét PDL/PDH (chỉ 1 phía) và giá đã quay lại trong range hôm qua
    #   "either": prev hoặc live
    crt_mode: str = "none"
    # TP:
    #   "rr"        : RR cố định
    #   "crt"       : phía đối diện range CRT khung D
    #   "erl_swing" : IRL -> ERL, TP tại swing đối diện gần nhất CHƯA bị lấy, có RR >= min_rr
    #   "erl_range" : IRL -> ERL, TP tại đỉnh/đáy của dealing range trong erl_bars nến gần nhất
    tp_mode: str = "rr"
    min_rr: float = 1.0             # TP theo cấu trúc: bỏ setup có RR tới target < min_rr
    max_rr: float = 10.0            # TP theo cấu trúc: bỏ target quá xa
    erl_bars: int = 192             # cửa sổ tìm ERL (15m: 192 nến = 2 ngày)


@dataclass
class Swing:
    idx: int
    price: float
    kind: str  # "H" | "L"
    taken: bool = False


@dataclass
class Probe:
    """Giá vừa wick qua 1 level thanh khoản, đang chờ xem có đóng cửa quay lại không."""
    dir: str          # "short" (quét đỉnh) | "long" (quét đáy)
    level: float
    swing_idx: int
    start_idx: int
    extreme: float
    extreme_idx: int


@dataclass
class PendingChoch:
    dir: str
    level: float          # level thanh khoản đã bị quét
    swing_idx: int
    sweep_idx: int        # nến xác nhận sweep
    extreme: float
    extreme_idx: int
    choch_level: float
    choch_swing_idx: int


@dataclass
class Setup:
    id: str
    dir: str
    created_idx: int
    created_t: int
    sweep_level: float
    sweep_extreme: float
    sweep_extreme_idx: int
    choch_level: float
    fvg_top: float
    fvg_bottom: float
    fvg_idx: int
    entry: float
    sl: float
    tp: float
    expires_idx: int

    @property
    def risk(self) -> float:
        return abs(self.entry - self.sl)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["created_time"] = datetime.fromtimestamp(self.created_t / 1000, tz=timezone.utc).isoformat()
        return d


class ICTDetector:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.bars: list[Bar] = []
        self.swing_highs: list[Swing] = []
        self.swing_lows: list[Swing] = []
        self.probes: list[Probe] = []
        self.pending: dict[str, Optional[PendingChoch]] = {"long": None, "short": None}
        self.ema: Optional[float] = None
        self._ema_k = 2 / (cfg.ema_filter_len + 1) if cfg.ema_filter_len > 0 else 0.0
        self.atr: Optional[float] = None
        self.atr_hist: list[float] = []
        # thanh khoản session: list Swing (idx = nến tạo level), hết hạn theo thời gian
        self.ext_highs: list[Swing] = []
        self.ext_lows: list[Swing] = []
        self._day = None
        self.daily: list[tuple] = []          # nến D đã đóng: (o, h, l, c)
        self._cur_day = None                  # ngày hiện tại
        self._cur_ohlc = None                 # (o, h, l, c) nến D đang chạy (tới nến LTF vừa đóng)
        self._day_hl = None     # (h, l) của ngày hiện tại
        self._asia_hl = None

    # ------------------------------------------------------------------ helpers
    def _context_filter(self, k: int, d: str, setup: "Setup") -> Optional[str]:
        """Bộ lọc ngữ cảnh: cuối tuần, xu hướng khung lớn, premium/discount. Trả về lý do nếu bị loại."""
        cfg, B = self.cfg, self.bars
        sgn = 1 if d == "long" else -1
        if cfg.skip_weekend and B[k].dt.weekday() >= 5:
            return "weekend"
        if cfg.max_vol_ratio > 0:
            hist = self.atr_hist[-cfg.vol_lookback_bars:]
            if len(hist) < 96:
                return "volatility"
            med = sorted(hist)[len(hist) // 2]
            if self.atr / med > cfg.max_vol_ratio:
                return "volatility"
        if cfg.htf_trend_bars > 0:
            if k < cfg.htf_trend_bars or sgn * (B[k].c - B[k - cfg.htf_trend_bars].c) <= 0:
                return "htf_trend"
        if cfg.max_pd < 1.0:
            lo_i = max(0, k - cfg.erl_bars)
            hi = max(b.h for b in B[lo_i:k + 1])
            lo = min(b.l for b in B[lo_i:k + 1])
            pos = (setup.entry - lo) / (hi - lo) if hi > lo else 0.5
            if (pos if d == "long" else 1 - pos) > cfg.max_pd:
                return "premium_discount"
        return None

    def _in_killzone(self, bar: Bar) -> bool:
        if not self.cfg.killzones:
            return True
        dt = bar.dt
        if self.cfg.killzone_tz:
            from zoneinfo import ZoneInfo
            dt = dt.astimezone(ZoneInfo(self.cfg.killzone_tz))
        hh = dt.hour
        return any(s <= hh < e for s, e in self.cfg.killzones)

    def _confirm_swings(self, k: int) -> None:
        n = self.cfg.swing_len
        i = k - n
        if i < n:
            return
        win = self.bars[i - n: k + 1]
        b = self.bars[i]
        if all(b.h > x.h for j, x in enumerate(win) if j != n):
            self.swing_highs.append(Swing(i, b.h, "H"))
        if all(b.l < x.l for j, x in enumerate(win) if j != n):
            self.swing_lows.append(Swing(i, b.l, "L"))
        # dọn swing quá cũ
        cut = k - max(self.cfg.liq_lookback, self.cfg.erl_bars) * 2
        if len(self.swing_highs) > 400:
            self.swing_highs = [s for s in self.swing_highs if s.idx >= cut]
        if len(self.swing_lows) > 400:
            self.swing_lows = [s for s in self.swing_lows if s.idx >= cut]

    def _last_swing_before(self, swings: list[Swing], before_idx: int, k: int) -> Optional[Swing]:
        for s in reversed(swings):
            if s.idx < before_idx and k - s.idx <= self.cfg.liq_lookback:
                return s
            if k - s.idx > self.cfg.liq_lookback:
                break
        return None

    # ------------------------------------------------------------------ main
    def update(self, bar: Bar) -> list[dict]:
        """Nạp 1 nến đã đóng. Trả về list event: sweep / choch_fail / setup."""
        self.bars.append(bar)
        k = len(self.bars) - 1
        events: list[dict] = []
        cfg = self.cfg

        if cfg.ema_filter_len > 0:
            self.ema = bar.c if self.ema is None else self.ema + self._ema_k * (bar.c - self.ema)
        if k > 0:
            pc_ = self.bars[k - 1].c
            tr = max(bar.h - bar.l, abs(bar.h - pc_), abs(bar.l - pc_))
            self.atr = tr if self.atr is None else self.atr + (tr - self.atr) / 14
            if cfg.max_vol_ratio > 0:
                self.atr_hist.append(self.atr)
                if len(self.atr_hist) > cfg.vol_lookback_bars * 2:
                    del self.atr_hist[: cfg.vol_lookback_bars]

        self._update_daily(bar)
        if cfg.liq_source in ("session", "both"):
            self._update_session_levels(k, bar)
        # 1) Phát hiện giá wick qua thanh khoản (dùng swing đã xác nhận TRƯỚC nến này)
        self._detect_probes(k, bar)
        # 2) Probe -> sweep (đóng cửa quay lại) hoặc chết (breakout)
        events += self._resolve_probes(k, bar)
        # 3) Pending sweep -> CHoCH + FVG -> Setup
        events += self._check_choch(k, bar)
        # 4) Xác nhận swing mới (fractal cần swing_len nến bên phải -> trễ swing_len nến)
        self._confirm_swings(k)
        return events

    def _update_daily(self, bar: Bar) -> None:
        """Ghép nến D (00:00 UTC, giống Binance) từ nến LTF đã đóng."""
        day = bar.dt.date()
        if self._cur_day != day:
            if self._cur_ohlc is not None:
                self.daily.append(self._cur_ohlc)
                if len(self.daily) > 10:
                    self.daily = self.daily[-10:]
            self._cur_day, self._cur_ohlc = day, (bar.o, bar.h, bar.l, bar.c)
        else:
            o, h, l, _ = self._cur_ohlc
            self._cur_ohlc = (o, max(h, bar.h), min(l, bar.l), bar.c)

    def crt_bias(self) -> dict:
        """Trả về {"prev": (dir, target) | None, "live": (dir, target) | None} tại nến vừa đóng."""
        out = {"prev": None, "live": None}
        D = self.daily
        if len(D) >= 2:
            (_, h1, l1, _), (_, h2, l2, c2) = D[-2], D[-1]
            swept_low, swept_high = l2 < l1, h2 > h1
            inside = l1 < c2 < h1
            if inside and swept_low and not swept_high:
                out["prev"] = ("long", h1)
            elif inside and swept_high and not swept_low:
                out["prev"] = ("short", l1)
        if len(D) >= 1 and self._cur_ohlc is not None:
            (_, ph, pl, _) = D[-1]
            (_, h, l, c) = self._cur_ohlc
            if l < pl and h <= ph and pl < c < ph:
                out["live"] = ("long", ph)
            elif h > ph and l >= pl and pl < c < ph:
                out["live"] = ("short", pl)
        return out

    def _crt_target(self, d: str) -> tuple[bool, Optional[float]]:
        """(cho phép?, target) theo crt_mode."""
        mode = self.cfg.crt_mode
        if mode == "none" and self.cfg.tp_mode != "crt":
            return True, None
        b = self.crt_bias()
        keys = {"none": ("live", "prev"), "prev": ("prev",), "live": ("live",), "either": ("live", "prev")}[mode]
        for key in keys:
            if b[key] and b[key][0] == d:
                return True, b[key][1]
        return (mode == "none"), None

    def _update_session_levels(self, k: int, bar: Bar) -> None:
        """Tạo level PDH/PDL lúc sang ngày mới và Asia high/low lúc 06:00 UTC (chỉ dùng nến đã đóng)."""
        dt = bar.dt
        day = dt.date()
        if self._day != day:
            if self._day_hl is not None:
                h, l = self._day_hl
                self.ext_highs.append(Swing(k, h, "H"))
                self.ext_lows.append(Swing(k, l, "L"))
            self._day, self._day_hl, self._asia_hl = day, None, None
        if dt.hour >= 6 and self._asia_hl is not None and self._asia_hl[0] is not None:
            h, l = self._asia_hl
            self.ext_highs.append(Swing(k, h, "H"))
            self.ext_lows.append(Swing(k, l, "L"))
            self._asia_hl = (None, None)  # đã phát hành trong ngày
        if dt.hour < 6:
            ah = self._asia_hl
            self._asia_hl = (bar.h, bar.l) if ah is None else (max(ah[0], bar.h), min(ah[1], bar.l))
        dh = self._day_hl
        self._day_hl = (bar.h, bar.l) if dh is None else (max(dh[0], bar.h), min(dh[1], bar.l))
        ttl = self.cfg.session_liq_hours * 3600 * 1000
        self.ext_highs = [s for s in self.ext_highs if not s.taken and bar.t - self.bars[s.idx].t <= ttl]
        self.ext_lows = [s for s in self.ext_lows if not s.taken and bar.t - self.bars[s.idx].t <= ttl]

    def _liq_pools(self, k: int):
        lb = self.cfg.liq_lookback
        src = self.cfg.liq_source
        highs, lows = [], []
        if src in ("swing", "both"):
            highs += [s for s in self.swing_highs if not s.taken and k - s.idx <= lb]
            lows += [s for s in self.swing_lows if not s.taken and k - s.idx <= lb]
        if src in ("session", "both"):
            highs += [s for s in self.ext_highs if not s.taken and s.idx < k]
            lows += [s for s in self.ext_lows if not s.taken and s.idx < k]
        return highs, lows

    def _detect_probes(self, k: int, bar: Bar) -> None:
        highs, lows = self._liq_pools(k)
        taken_h = [s for s in highs if bar.h > s.price]
        if taken_h:
            for s in taken_h:
                s.taken = True
            top = max(taken_h, key=lambda s: s.price)
            self.probes.append(Probe("short", top.price, top.idx, k, bar.h, k))
        taken_l = [s for s in lows if bar.l < s.price]
        if taken_l:
            for s in taken_l:
                s.taken = True
            bot = min(taken_l, key=lambda s: s.price)
            self.probes.append(Probe("long", bot.price, bot.idx, k, bar.l, k))

    def _resolve_probes(self, k: int, bar: Bar) -> list[dict]:
        events = []
        alive = []
        for p in self.probes:
            if p.dir == "short":
                if bar.h > p.extreme:
                    p.extreme, p.extreme_idx = bar.h, k
                reclaimed = bar.c < p.level
            else:
                if bar.l < p.extreme:
                    p.extreme, p.extreme_idx = bar.l, k
                reclaimed = bar.c > p.level
            if reclaimed:
                ev = self._on_sweep(k, p)
                if ev:
                    events.append(ev)
            elif k - p.start_idx + 1 < self.cfg.sweep_reclaim_bars:
                alive.append(p)
            # else: không đóng lại kịp -> breakout thật, bỏ
        self.probes = alive
        return events

    def _choch_level(self, k: int, p: Probe) -> Optional[tuple[float, int]]:
        """Level CHoCH (giá, idx) cho sweep p, chỉ dùng nến <= k."""
        mode, B = self.cfg.choch_mode, self.bars
        short = p.dir == "short"
        if mode == "strict":
            cands = [x for x in (self._choch_level_mode(k, p, "last_swing"), self._choch_level_mode(k, p, "leg_origin")) if x]
            if not cands:
                return None
            return min(cands) if short else max(cands)
        return self._choch_level_mode(k, p, mode)

    def _choch_level_mode(self, k: int, p: Probe, mode: str) -> Optional[tuple[float, int]]:
        B = self.bars
        short = p.dir == "short"
        if mode == "leg_origin":
            a, b = p.swing_idx + 1, p.extreme_idx
            if b - a < 1:
                return None
            seg = range(a, b)
            i = min(seg, key=lambda j: B[j].l) if short else max(seg, key=lambda j: B[j].h)
            return (B[i].l if short else B[i].h), i
        if mode == "major_swing":
            n = self.cfg.major_swing_len
            for i in range(p.extreme_idx - 1, max(n, k - self.cfg.liq_lookback) - 1, -1):
                if i + n > k:
                    continue
                win = B[i - n: i + n + 1]
                if short and all(B[i].l < x.l for j, x in enumerate(win) if j != n):
                    return B[i].l, i
                if not short and all(B[i].h > x.h for j, x in enumerate(win) if j != n):
                    return B[i].h, i
            return None
        sw = self._last_swing_before(self.swing_lows if short else self.swing_highs, p.extreme_idx, k)
        return (sw.price, sw.idx) if sw else None

    def _on_sweep(self, k: int, p: Probe) -> Optional[dict]:
        if p.dir not in self.cfg.directions:
            return None
        lvl = self._choch_level(k, p)
        if lvl is None:
            return None
        price, idx = lvl
        if (p.dir == "short" and price >= p.level) or (p.dir == "long" and price <= p.level):
            return None
        sw = Swing(idx, price, "L" if p.dir == "short" else "H")
        pc = PendingChoch(p.dir, p.level, p.swing_idx, k, p.extreme, p.extreme_idx, sw.price, sw.idx)
        self.pending[p.dir] = pc  # sweep mới thay sweep cũ cùng chiều
        return {"type": "sweep", "dir": p.dir, "idx": k, "t": self.bars[k].t,
                "level": p.level, "extreme": p.extreme, "choch_level": sw.price}

    def _check_choch(self, k: int, bar: Bar) -> list[dict]:
        events = []
        cfg = self.cfg
        for d in ("short", "long"):
            pc = self.pending[d]
            if pc is None or pc.sweep_idx > k:
                continue
            if d == "short":
                if bar.h > pc.extreme:
                    pc.extreme, pc.extreme_idx = bar.h, k
                invalid = bar.c > pc.level
                choch = bar.c < pc.choch_level
            else:
                if bar.l < pc.extreme:
                    pc.extreme, pc.extreme_idx = bar.l, k
                invalid = bar.c < pc.level
                choch = bar.c > pc.choch_level

            if invalid or k - pc.sweep_idx > cfg.choch_max_bars:
                self.pending[d] = None
                continue
            if not choch:
                continue

            self.pending[d] = None
            ok, target = self._crt_target(d)
            if not ok:
                events.append({"type": "filtered_crt", "dir": d, "idx": k, "t": bar.t})
                continue
            setup = self._build_setup(k, pc, target)
            if setup is None:
                events.append({"type": "choch_no_setup", "dir": d, "idx": k, "t": bar.t})
                continue
            if not self._in_killzone(bar):
                events.append({"type": "filtered_killzone", "dir": d, "idx": k, "t": bar.t})
                continue
            reason = self._context_filter(k, d, setup)
            if reason:
                events.append({"type": "filtered_" + reason, "dir": d, "idx": k, "t": bar.t})
                continue
            if cfg.ema_filter_len > 0 and self.ema is not None and k >= cfg.ema_filter_len:
                if (d == "long" and bar.c < self.ema) or (d == "short" and bar.c > self.ema):
                    events.append({"type": "filtered_ema", "dir": d, "idx": k, "t": bar.t})
                    continue
            events.append({"type": "setup", "dir": d, "idx": k, "t": bar.t, "setup": setup})
        return events

    def _find_fvg(self, k: int, pc: PendingChoch) -> Optional[tuple]:
        """Tìm FVG trong nhịp displacement (extreme_idx .. k) và chưa bị lấp tới nến k."""
        B = self.bars
        cands = []
        for i in range(pc.extreme_idx + 2, k + 1):
            a, c = B[i - 2], B[i]
            if pc.dir == "short" and a.l > c.h:
                top, bot = a.l, c.h
            elif pc.dir == "long" and a.h < c.l:
                top, bot = c.l, a.h
            else:
                continue
            if (top - bot) / c.c < self.cfg.min_fvg_pct:
                continue
            if self.cfg.min_fvg_atr > 0 and self.atr and (top - bot) < self.cfg.min_fvg_atr * self.atr:
                continue
            cands.append((i, top, bot))
        # loại FVG mà giá đã retrace vào tới mức entry trước khi CHoCH xác nhận
        valid = []
        for i, top, bot in cands:
            entry = self._entry_price(pc.dir, top, bot)
            after = B[i + 1: k + 1]
            if pc.dir == "short" and any(x.h >= entry for x in after):
                continue
            if pc.dir == "long" and any(x.l <= entry for x in after):
                continue
            valid.append((i, top, bot))
        if not valid:
            return None
        if self.cfg.fvg_pick == "first":
            return valid[0]
        if self.cfg.fvg_pick == "largest":
            return max(valid, key=lambda x: x[1] - x[2])
        return valid[-1]

    def _entry_price(self, d: str, top: float, bot: float) -> float:
        m = self.cfg.entry_mode
        if m == "ce":
            return (top + bot) / 2
        if d == "short":
            return bot if m == "edge" else top
        return top if m == "edge" else bot

    def _erl_target(self, k: int, d: str, entry: float, risk: float) -> Optional[float]:
        """IRL (FVG) -> ERL: thanh khoản bên ngoài phía đối diện, chưa bị lấy tính tới nến k."""
        cfg, B = self.cfg, self.bars
        lo = max(0, k - cfg.erl_bars)

        def rr_ok(px):
            rr = (px - entry) / risk if d == "long" else (entry - px) / risk
            return cfg.min_rr <= rr <= cfg.max_rr

        if cfg.tp_mode == "erl_range":
            px = max(b.h for b in B[lo:k + 1]) if d == "long" else min(b.l for b in B[lo:k + 1])
            return px if rr_ok(px) else None

        swings = self.swing_highs if d == "long" else self.swing_lows
        cands = []
        for s in swings:
            if s.idx < lo or s.idx >= k:
                continue
            after = B[s.idx + 1: k + 1]
            if d == "long" and s.price > entry and all(b.h < s.price for b in after):
                cands.append(s.price)
            elif d == "short" and s.price < entry and all(b.l > s.price for b in after):
                cands.append(s.price)
        # gần nhất trước, lấy ERL đầu tiên đạt min_rr
        cands.sort(key=lambda px: abs(px - entry))
        for px in cands:
            if rr_ok(px):
                return px
        return None

    def _build_setup(self, k: int, pc: PendingChoch, crt_target: Optional[float] = None) -> Optional[Setup]:
        cfg = self.cfg
        fvg = self._find_fvg(k, pc)
        if fvg is None:
            return None
        i, top, bot = fvg
        entry = self._entry_price(pc.dir, top, bot)
        atr = self.atr or 0.0
        if cfg.min_sweep_atr > 0 and abs(pc.extreme - pc.level) < cfg.min_sweep_atr * atr:
            return None
        buf = cfg.sl_buffer_atr * atr
        if pc.dir == "short":
            sl = pc.extreme * (1 + cfg.sl_buffer_pct) + buf
            risk = sl - entry
            tp = entry - cfg.rr * risk
        else:
            sl = pc.extreme * (1 - cfg.sl_buffer_pct) - buf
            risk = entry - sl
            tp = entry + cfg.rr * risk
        if risk <= 0:
            return None
        if cfg.tp_mode == "crt":
            if crt_target is None:
                return None
            tp = crt_target
            if abs(tp - entry) / risk < cfg.min_rr or (pc.dir == "long") != (tp > entry):
                return None
        if cfg.tp_mode in ("erl_swing", "erl_range"):
            tp = self._erl_target(k, pc.dir, entry, risk)
            if tp is None:
                return None
        rp = risk / entry
        if rp < cfg.min_risk_pct or rp > cfg.max_risk_pct:
            return None
        bar = self.bars[k]
        return Setup(
            id=f"{pc.dir}-{bar.t}", dir=pc.dir, created_idx=k, created_t=bar.t,
            sweep_level=pc.level, sweep_extreme=pc.extreme, sweep_extreme_idx=pc.extreme_idx,
            choch_level=pc.choch_level, fvg_top=top, fvg_bottom=bot, fvg_idx=i,
            entry=entry, sl=sl, tp=tp, expires_idx=k + cfg.order_expiry_bars,
        )
