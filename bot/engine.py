"""
LiveRunner: 1 cặp = 1 ICTDetector + bộ theo dõi lệnh chờ / vị thế ẢO (chỉ để alert, không đặt lệnh thật).
Logic từng nến GIỐNG HỆT ict/backtest.run (thứ tự, giả định bảo thủ) -> kiểm chứng bằng bot/replay_test.py.

Event trả về (dict, field "kind"):
  setup     : setup mới (CHoCH + FVG) -> lệnh limit chờ
  filled    : giá chạm entry
  tp / sl   : kết quả (R không tính phí)
  expired   : lệnh chờ hết hạn
  missed    : giá chạy tới TP trước khi khớp -> huỷ
  replaced  : setup mới cùng cặp thay lệnh chờ cũ
  skipped   : có setup mới nhưng đang giữ vị thế -> bỏ qua (giống backtest)
  sweep     : (tuỳ chọn) vừa quét thanh khoản
"""
from __future__ import annotations

from dataclasses import dataclass
from statistics import median
from typing import Optional

from ict.detector import Bar, Config, ICTDetector, Setup


@dataclass
class Position:
    setup: Setup
    fill_idx: int
    fill_price: float


class LiveRunner:
    def __init__(self, name: str, cfg: Config):
        self.name = name
        self.cfg = cfg
        self.det = ICTDetector(cfg)
        self.order: Optional[Setup] = None
        self.pos: Optional[Position] = None
        self.last_t: int = 0

    # ---------------------------------------------------------------- helpers
    @property
    def k(self) -> int:
        return len(self.det.bars)  # index của nến sắp nạp

    def vol_ratio(self) -> Optional[float]:
        h = self.det.atr_hist[-self.cfg.vol_lookback_bars:]
        return (self.det.atr / median(h)) if h and self.det.atr else None

    def _ev(self, kind: str, setup: Setup, bar: Bar, **kw) -> dict:
        return {"kind": kind, "symbol": self.name, "setup": setup, "bar_t": bar.t, **kw}

    def _close(self, kind: str, price: float, bar: Bar) -> dict:
        p = self.pos
        sign = 1 if p.setup.dir == "long" else -1
        r = sign * (price - p.fill_price) / p.setup.risk
        self.pos = None
        return self._ev(kind, p.setup, bar, price=price, r=r)

    # ---------------------------------------------------------------- main
    def step(self, b: Bar) -> list[dict]:
        if b.t <= self.last_t:
            return []
        self.last_t = b.t
        k = self.k
        out: list[dict] = []

        # 1) vị thế: SL kiểm tra trước (bảo thủ)
        if self.pos is not None:
            s = self.pos.setup
            if s.dir == "long":
                if b.l <= s.sl:
                    out.append(self._close("sl", min(s.sl, b.o), b))
                elif b.h >= s.tp:
                    out.append(self._close("tp", s.tp, b))
            else:
                if b.h >= s.sl:
                    out.append(self._close("sl", max(s.sl, b.o), b))
                elif b.l <= s.tp:
                    out.append(self._close("tp", s.tp, b))

        # 2) lệnh chờ
        if self.order is not None and self.pos is None:
            s = self.order
            if k > s.expires_idx:
                out.append(self._ev("expired", s, b)); self.order = None
            elif s.dir == "long":
                if b.l <= s.entry:
                    self.pos = Position(s, k, min(s.entry, b.o)); self.order = None
                    out.append(self._ev("filled", s, b, price=self.pos.fill_price))
                    if b.l <= s.sl:
                        out.append(self._close("sl", s.sl, b))
                elif b.h >= s.tp:
                    out.append(self._ev("missed", s, b)); self.order = None
            else:
                if b.h >= s.entry:
                    self.pos = Position(s, k, max(s.entry, b.o)); self.order = None
                    out.append(self._ev("filled", s, b, price=self.pos.fill_price))
                    if b.h >= s.sl:
                        out.append(self._close("sl", s.sl, b))
                elif b.l <= s.tp:
                    out.append(self._ev("missed", s, b)); self.order = None

        # 3) detector
        for ev in self.det.update(b):
            if ev["type"] == "sweep":
                out.append({"kind": "sweep", "symbol": self.name, "bar_t": b.t, **ev})
            elif ev["type"] == "setup":
                s: Setup = ev["setup"]
                if self.pos is not None:
                    out.append(self._ev("skipped", s, b))
                    continue
                if self.order is not None:
                    out.append(self._ev("replaced", self.order, b, by=s.id))
                self.order = s
                out.append(self._ev("setup", s, b, vol_ratio=self.vol_ratio(), crt=self.det.crt_bias()))
        return out

    def status(self) -> dict:
        def sd(s: Optional[Setup]):
            return None if s is None else {"id": s.id, "dir": s.dir, "entry": s.entry, "sl": s.sl, "tp": s.tp,
                                           "expires_in_bars": s.expires_idx - (self.k - 1)}
        return {
            "symbol": self.name, "bars": self.k, "last_bar_utc": self.last_t,
            "pending_order": sd(self.order),
            "position": None if self.pos is None else {**sd(self.pos.setup), "fill_price": self.pos.fill_price},
            "vol_ratio": self.vol_ratio(), "crt": self.det.crt_bias(),
        }
