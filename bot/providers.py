"""
Nguồn nến 15m ĐÃ ĐÓNG, thời gian chuẩn hoá về UTC (ms).
- BingXProvider: perpetual swap BingX, REST public, không cần key — nguồn mặc định cho FOREX.
  (BTC mặc định vẫn lấy Binance spot: BTC perp BingX lệch spot đủ nhiều để đổi swing/sweep.)
- BinanceProvider: REST public, không cần key.
- OandaProvider: OANDA v20 REST (forex, giá mid), cần token.
- MT5Provider: thư viện MetaTrader5 (tuỳ chọn; CHỈ chạy trên Windows, terminal MT5 phải đang mở).
Mọi call MT5 phải chạy trên cùng 1 thread -> engine gọi provider qua executor 1 worker.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

import requests

from ict.detector import Bar

log = logging.getLogger("bot.providers")
M15_MS = 15 * 60 * 1000


class RateLimited(RuntimeError):
    """Nguồn dữ liệu báo vượt giới hạn tần suất -> service tạm ngừng gọi cặp này retry_after giây."""
    def __init__(self, msg: str, retry_after: float = 60):
        super().__init__(msg)
        self.retry_after = retry_after


class BinanceProvider:
    name = "binance"
    # data-api.binance.vision: endpoint chỉ dữ liệu thị trường của Binance, cùng dữ liệu với api.binance.com
    BASE = "https://data-api.binance.vision/api/v3/klines"

    def __init__(self):
        self.s = requests.Session()

    def digits(self, ticker: str) -> int:
        return 2

    def closed_bars(self, ticker: str, count: int) -> list[Bar]:
        now = int(time.time() * 1000)
        end = now
        out: list[list] = []
        while len(out) < count + 1:
            limit = min(count + 1 - len(out), 1000)  # poll thường chỉ cần vài nến -> weight thấp nhất
            r = self.s.get(self.BASE, params={"symbol": ticker, "interval": "15m", "endTime": end,
                                              "limit": limit}, timeout=20)
            if r.status_code in (418, 429):
                wait = float(r.headers.get("Retry-After") or 60)
                raise RateLimited(f"Binance {ticker}: HTTP {r.status_code} (giới hạn tần suất), nghỉ {wait:.0f}s", wait)
            r.raise_for_status()
            chunk = r.json()
            if not chunk:
                break
            out = chunk + out
            end = chunk[0][0] - 1
            if len(chunk) < limit:
                break
        bars = [Bar(int(k[0]), float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5]))
                for k in out if int(k[6]) < now]
        dedup = {b.t: b for b in bars}
        return [dedup[t] for t in sorted(dedup)][-count:]


class BingXProvider:
    """
    BingX perpetual swap, REST public (không cần key). Forex: NCFXEUR2USD-USDT, ... ; BTC: BTC-USDT.
    API trả cả nến đang chạy -> chỉ giữ nến đã đóng (t + 15m <= now). Lịch sử forex có từ 23/08/2026.
    """
    name = "bingx"
    BASE = "https://open-api.bingx.com"
    LIMIT = 1000

    def __init__(self):
        self.s = requests.Session()
        self._prec: dict[str, int] = {}

    def digits(self, ticker: str) -> int:
        if not self._prec:
            r = self.s.get(f"{self.BASE}/openApi/swap/v2/quote/contracts", timeout=20).json()
            self._prec = {c["symbol"]: int(c["pricePrecision"]) for c in r.get("data", [])}
        if ticker not in self._prec:
            raise RuntimeError(f"BingX không có contract {ticker}")
        return self._prec[ticker]

    # lỗi tạm thời phía BingX (vd 109500 "quote service unavailable") -> thử lại vài lần
    TRANSIENT = {109500, 100500, 100503}

    def _page(self, ticker: str, end_ms: int | None, limit: int = LIMIT) -> list[dict]:
        params = {"symbol": ticker, "interval": "15m", "limit": limit}
        if end_ms is not None:
            params["endTime"] = end_ms
        for attempt in range(6):
            r = self.s.get(f"{self.BASE}/openApi/swap/v3/quote/klines", params=params, timeout=20)
            j = r.json() if r.headers.get("content-type", "").startswith("application/json") else {"code": r.status_code}
            if j.get("code") == 0:
                time.sleep(0.15)  # giãn request khi phân trang
                return j.get("data") or []
            code = j.get("code")
            if code in (100410, 429) or r.status_code == 429:  # rate limit -> chờ rồi thử lại
                time.sleep(1.0 * (attempt + 1))
                continue
            if (code in self.TRANSIENT or r.status_code >= 500) and attempt < 2:
                time.sleep(2.0 * (attempt + 1))
                continue
            raise RuntimeError(f"BingX {ticker} lỗi {code}: {j.get('msg')}")
        raise RateLimited(f"BingX {ticker}: bị giới hạn tần suất", 60)

    def closed_bars(self, ticker: str, count: int) -> list[Bar]:
        now = int(time.time() * 1000)
        bars: dict[int, Bar] = {}
        end = None
        # Mỗi trang = 1 khoảng thời gian LIMIT x 15m (có thể ít nến hơn do cuối tuần/nghỉ)
        # -> chỉ dừng khi trang rỗng (hết lịch sử) hoặc không lùi được nữa.
        for _ in range(count // 300 + 10):
            if len(bars) >= count + 1:
                break
            # trang đầu chỉ cần count+2 nến (poll thường ~5 nến); BingX trả cả nến đang chạy
            chunk = self._page(ticker, end, min(count + 2, self.LIMIT) if end is None else self.LIMIT)
            if not chunk:
                break
            for k in chunk:
                t = int(k["time"])
                bars[t] = Bar(t, float(k["open"]), float(k["high"]), float(k["low"]), float(k["close"]),
                              float(k["volume"]))
            oldest = min(int(k["time"]) for k in chunk)
            if end is not None and oldest >= end:
                break
            end = oldest - 1
        closed = [bars[t] for t in sorted(bars) if t + M15_MS <= now]
        return closed[-count:]


class OandaProvider:
    """
    OANDA v20 REST API (tài khoản demo miễn phí). Nến M15 giá MID = (bid+ask)/2, giống dữ liệu FXCM dùng khi backtest.
    Chỉ lấy nến complete=true. Thời gian trả về dạng UNIX (UTC).
    """
    name = "oanda"
    HOSTS = {"practice": "https://api-fxpractice.oanda.com", "live": "https://api-fxtrade.oanda.com"}
    MAX_COUNT = 5000

    def __init__(self, token: str, env: str = "practice"):
        if not token:
            raise RuntimeError("Thiếu OANDA_TOKEN trong .env (OANDA -> Manage API Access -> Generate)")
        if env not in self.HOSTS:
            raise RuntimeError(f"OANDA_ENV phải là practice hoặc live, nhận được: {env}")
        self.base = self.HOSTS[env]
        self.s = requests.Session()
        self.s.headers.update({"Authorization": f"Bearer {token}", "Accept-Datetime-Format": "UNIX"})

    def digits(self, ticker: str) -> int:
        return 3 if ticker.endswith("JPY") else 5

    def _get(self, ticker: str, params: dict) -> list[dict]:
        r = self.s.get(f"{self.base}/v3/instruments/{ticker}/candles",
                       params={"granularity": "M15", "price": "M", **params}, timeout=20)
        if r.status_code != 200:
            raise RuntimeError(f"OANDA {ticker} HTTP {r.status_code}: {r.text[:200]}")
        return r.json().get("candles", [])

    def closed_bars(self, ticker: str, count: int) -> list[Bar]:
        candles: list[dict] = []
        to = None
        need = count + 1  # +1 vì nến cuối thường chưa complete
        while need > 0:
            params = {"count": min(need, self.MAX_COUNT)}
            if to is not None:
                params["to"] = to
            chunk = self._get(ticker, params)
            if not chunk:
                break
            candles = chunk + candles
            need -= len(chunk)
            to = chunk[0]["time"]  # trang trước: kết thúc trước nến cũ nhất (to là exclusive)
            if len(chunk) < params["count"]:
                break
        bars = {}
        for c in candles:
            if not c.get("complete"):
                continue
            m = c["mid"]
            t = int(float(c["time"]) * 1000)
            bars[t] = Bar(t, float(m["o"]), float(m["h"]), float(m["l"]), float(m["c"]), float(c.get("volume", 0)))
        return [bars[t] for t in sorted(bars)][-count:]


class MT5Provider:
    name = "mt5"

    def __init__(self, path: str = "", login: str = "", password: str = "", server: str = "", utc_offset: str = ""):
        import MetaTrader5 as mt5  # chỉ có trên Windows
        self.mt5 = mt5
        kw = {}
        if path:
            kw["path"] = path
        if login:
            kw.update(login=int(login), password=password, server=server)
        if not mt5.initialize(**kw):
            raise RuntimeError(f"MT5 initialize() lỗi: {mt5.last_error()}")
        self.fixed_offset = int(utc_offset) if utc_offset.strip() else None
        self.offset_h: int | None = self.fixed_offset
        self._offset_checked = 0.0
        log.info("MT5 connected: %s", mt5.terminal_info())

    def _ensure_symbol(self, ticker: str) -> None:
        if not self.mt5.symbol_select(ticker, True):
            raise RuntimeError(f"MT5 không có symbol {ticker}: {self.mt5.last_error()}")

    def digits(self, ticker: str) -> int:
        self._ensure_symbol(ticker)
        info = self.mt5.symbol_info(ticker)
        return int(info.digits) if info else 5

    def _detect_offset(self, ticker: str) -> None:
        """Giờ server MT5 thường là UTC+2/+3 (đổi theo DST) -> dò lại mỗi 30 phút từ tick mới."""
        if self.fixed_offset is not None or time.time() - self._offset_checked < 1800:
            return
        tick = self.mt5.symbol_info_tick(ticker)
        now = time.time()
        if tick is None:
            return
        diff_h = (tick.time - now) / 3600
        frac = abs(diff_h - round(diff_h))
        if frac < 0.1 and abs(diff_h) <= 14:  # tick mới (thị trường đang mở)
            new = int(round(diff_h))
            if new != self.offset_h:
                log.info("MT5 server UTC offset = %+dh", new)
            self.offset_h = new
            self._offset_checked = now

    def closed_bars(self, ticker: str, count: int) -> list[Bar]:
        self._ensure_symbol(ticker)
        self._detect_offset(ticker)
        if self.offset_h is None:
            raise RuntimeError("Chưa xác định được giờ server MT5 (thị trường đóng?). Đặt MT5_UTC_OFFSET trong .env")
        # start_pos=1: bỏ nến đang chạy (pos 0)
        rates = self.mt5.copy_rates_from_pos(ticker, self.mt5.TIMEFRAME_M15, 1, count)
        if rates is None:
            raise RuntimeError(f"copy_rates_from_pos({ticker}) lỗi: {self.mt5.last_error()}")
        off_ms = self.offset_h * 3600 * 1000
        return [Bar(int(r["time"]) * 1000 - off_ms, float(r["open"]), float(r["high"]), float(r["low"]),
                    float(r["close"]), float(r["tick_volume"])) for r in rates]


def utc_str(t_ms: int) -> str:
    return datetime.fromtimestamp(t_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
