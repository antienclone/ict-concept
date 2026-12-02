"""
Vòng lặp chính: lấy nến đã đóng -> LiveRunner -> format alert -> Telegram + SQLite.
- Khởi động: nạp WARMUP_BARS nến lịch sử để dựng lại trạng thái detector (không gửi alert),
  sau đó: báo setup còn hiệu lực mà chưa từng gửi, và cập nhật kết quả các tín hiệu cũ diễn ra lúc bot tắt.
- Mọi call tới provider chạy trên 1 thread riêng (an toàn cho cả MetaTrader5 vốn không thread-safe).
"""
from __future__ import annotations

import asyncio
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from bot.charts import setup_chart
from bot.config import Settings, SymbolSpec
from bot.engine import LiveRunner
from bot.providers import BinanceProvider, BingXProvider, MT5Provider, OandaProvider, RateLimited
from bot.storage import FINAL, Store
from bot.telegram import Telegram
from ict.detector import Setup
from ict.presets import symbol_config

log = logging.getLogger("bot.service")
NY = ZoneInfo("America/New_York")
M15 = 15 * 60 * 1000


class SymbolState:
    def __init__(self, spec: SymbolSpec, runner: LiveRunner, digits: int):
        self.spec, self.runner, self.digits = spec, runner, digits
        self.last_error: Optional[str] = None
        self.last_error_sent = 0.0
        self.next_poll = 0.0                 # chưa tới giờ có nến mới -> không gọi API
        self.fail_since: Optional[float] = None  # lỗi liên tục từ lúc nào (chỉ báo Telegram khi kéo dài)
        self.fail_alerted = False


class Service:
    def __init__(self, st: Settings):
        self.st = st
        self.store = Store(st.db_path)
        self.tg = Telegram(st.telegram_token, st.telegram_chat_id, st.dry_run)
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="provider")
        self.providers: dict = {}
        self.syms: dict[str, SymbolState] = {}
        self.started_at = time.time()
        self.last_loop = 0.0  # lần cuối vòng lặp poll chạy xong -> /health biết bot còn chạy không
        self.ready = False
        self._task: Optional[asyncio.Task] = None
        self._err_sent: dict[str, float] = {}
        self.warmup_errors: dict[str, str] = {}
        self._warmup_fail_since: dict[str, float] = {}
        self._warmup_next: dict[str, float] = {}

    # ------------------------------------------------------------ provider
    async def _call(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self.pool, fn, *args)

    async def _provider(self, source: str):
        if source not in self.providers:
            if source == "bingx":
                self.providers[source] = BingXProvider()
            elif source == "binance":
                self.providers[source] = BinanceProvider()
            elif source == "oanda":
                self.providers[source] = OandaProvider(self.st.oanda_token, self.st.oanda_env)
            elif source == "mt5":
                st = self.st
                self.providers[source] = await self._call(
                    lambda: MT5Provider(st.mt5_path, st.mt5_login, st.mt5_password, st.mt5_server, st.mt5_utc_offset))
            else:
                raise ValueError(f"source không hỗ trợ: {source}")
        return self.providers[source]

    # ------------------------------------------------------------ format
    def _px(self, ss: SymbolState, x: float) -> str:
        return f"{x:,.{ss.digits}f}"

    def _dist(self, ss: SymbolState, a: float, b: float) -> str:
        d = abs(a - b)
        if ss.spec.name.endswith("USDT"):
            return f"{d:,.{ss.digits}f}$"
        pip = 0.01 if ss.digits in (2, 3) else 0.0001
        return f"{d / pip:.1f} pips"

    @staticmethod
    def _t(ms: int) -> str:
        dt = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
        return f"{dt:%Y-%m-%d %H:%M} UTC · {dt.astimezone(NY):%H:%M} NY"

    def _crt_text(self, crt: dict, d: str, ss: SymbolState) -> str:
        parts = []
        for key, lab in (("prev", "D hôm qua"), ("live", "D hôm nay")):
            v = crt.get(key) if crt else None
            if v:
                mark = "✅ cùng hướng" if v[0] == d else "⚠️ ngược hướng"
                parts.append(f"{lab}: bias {v[0].upper()} → {self._px(ss, v[1])} ({mark})")
        return " | ".join(parts) if parts else "không có tín hiệu CRT"

    def _setup_text(self, ss: SymbolState, s: Setup, ev: dict, note: str = "") -> str:
        r = ss.runner
        icon = "🟢" if s.dir == "long" else "🔴"
        ny_h = datetime.fromtimestamp(s.created_t / 1000, tz=timezone.utc).astimezone(NY).hour
        sess = "London" if ny_h < 7 else "NY AM"
        bars_left = s.expires_idx - s.created_idx
        exp_t = s.created_t + (bars_left + 1) * M15
        rr = abs(s.tp - s.entry) / s.risk
        vr = ev.get("vol_ratio")
        lines = [
            f"{icon} <b>{s.dir.upper()} SETUP · {ss.spec.name}</b> (15m, {self.st.preset}){note}",
            f"⏰ {self._t(s.created_t)} · phiên {sess}",
            f"💧 Quét thanh khoản: <code>{self._px(ss, s.sweep_level)}</code> → "
            f"{'đỉnh' if s.dir == 'short' else 'đáy'} quét <code>{self._px(ss, s.sweep_extreme)}</code>",
            f"🔄 CHoCH đóng cửa qua: <code>{self._px(ss, s.choch_level)}</code>",
            f"📦 FVG: <code>{self._px(ss, s.fvg_bottom)} – {self._px(ss, s.fvg_top)}</code>",
            "",
            f"🎯 Entry (limit, mép FVG): <code>{self._px(ss, s.entry)}</code>",
            f"🛑 SL: <code>{self._px(ss, s.sl)}</code> ({self._dist(ss, s.entry, s.sl)} · {s.risk / s.entry * 100:.2f}%)",
            f"✅ TP (ERL 48h): <code>{self._px(ss, s.tp)}</code> ({self._dist(ss, s.entry, s.tp)})",
            f"📐 RR: <b>{rr:.2f}</b>",
            "",
        ]
        if vr:
            lines.append(f"📊 Biến động ATR/ATR 20 ngày: {vr:.2f}")
        lines += [
            f"🕯 CRT: {self._crt_text(ev.get('crt') or r.det.crt_bias(), s.dir, ss)}",
            f"⌛ Lệnh chờ hết hạn sau {bars_left} nến (tới ~"
            f"{datetime.fromtimestamp(exp_t / 1000, tz=timezone.utc):%H:%M} UTC)",
            "<i>Chỉ là cảnh báo theo mô hình — tự xác nhận trên chart trước khi vào lệnh.</i>",
        ]
        return "\n".join(lines)

    def _follow_text(self, ss: SymbolState, ev: dict, note: str = "") -> Optional[str]:
        s: Setup = ev["setup"]
        tag = f"{ss.spec.name} {s.dir.upper()}"
        k = ev["kind"]
        if k == "filled":
            return f"✅ <b>Khớp entry</b> · {tag} @ <code>{self._px(ss, ev['price'])}</code>{note}"
        if k == "tp":
            return f"🎯 <b>TP</b> · {tag} @ <code>{self._px(ss, ev['price'])}</code> · <b>{ev['r']:+.2f}R</b> (chưa trừ phí){note}"
        if k == "sl":
            return f"🛑 <b>SL</b> · {tag} @ <code>{self._px(ss, ev['price'])}</code> · <b>{ev['r']:+.2f}R</b>{note}"
        if k == "expired":
            return f"⌛ Hết hạn · {tag}: lệnh chờ không khớp{note}"
        if k == "missed":
            return f"⏭ Huỷ · {tag}: giá chạy tới TP trước khi khớp entry{note}"
        if k == "replaced":
            return f"♻️ Huỷ · {tag}: có setup mới cùng cặp thay thế{note}"
        return None

    # ------------------------------------------------------------ handle events
    def _store_outcome(self, sid: str, ev: dict) -> None:
        k = ev["kind"]
        if k == "filled":
            self.store.update(sid, status="filled", filled_ms=ev["bar_t"], fill_price=ev["price"])
        elif k in ("tp", "sl"):
            self.store.update(sid, status=k, closed_ms=ev["bar_t"], exit_price=ev["price"], r=ev["r"])
        elif k in ("expired", "missed", "replaced"):
            self.store.update(sid, status=k, closed_ms=ev["bar_t"])

    async def _send_setup(self, ss: SymbolState, ev: dict, note: str = "") -> None:
        s: Setup = ev["setup"]
        text = self._setup_text(ss, s, ev, note)
        photo = None
        if self.st.send_charts:
            try:
                photo = await asyncio.get_running_loop().run_in_executor(
                    None, setup_chart, ss.runner.det.bars, s, f"{ss.spec.name} {s.dir.upper()} · {self._t(s.created_t)}")
            except Exception:  # noqa: BLE001
                log.exception("vẽ chart lỗi")
        msg_id = await self.tg.send(text, photo)
        self.store.insert_setup(ss.spec.name, s, msg_id)

    async def _handle_live(self, ss: SymbolState, events: list[dict]) -> None:
        for ev in events:
            k = ev["kind"]
            if k == "sweep":
                if self.st.send_sweep_alerts:
                    await self.tg.send(f"💧 Quét thanh khoản · {ss.spec.name} {ev['dir'].upper()} side · level "
                                       f"<code>{self._px(ss, ev['level'])}</code> · chờ CHoCH dưới/trên "
                                       f"<code>{self._px(ss, ev['choch_level'])}</code>")
                continue
            if k == "setup":
                await self._send_setup(ss, ev)
                continue
            if k == "skipped":
                s = ev["setup"]
                await self.tg.send(f"ℹ️ {ss.spec.name}: có setup {s.dir.upper()} mới nhưng đang giữ vị thế → bỏ qua "
                                   f"(giống backtest)")
                continue
            sid = Store.sid(ss.spec.name, ev["setup"])
            row = self.store.get(sid)
            self._store_outcome(sid, ev)
            text = self._follow_text(ss, ev)
            if text:
                await self.tg.send(text, reply_to=row["msg_id"] if row else None)

    # ------------------------------------------------------------ warmup
    async def _warmup(self, spec: SymbolSpec) -> None:
        prov = await self._provider(spec.source)
        digits = await self._call(prov.digits, spec.ticker)
        bars = await self._call(prov.closed_bars, spec.ticker, self.st.warmup_bars)
        runner = LiveRunner(spec.name, symbol_config(spec.name, self.st.preset))
        ss = SymbolState(spec, runner, digits)
        catchup: list = []  # (event, row trong DB)
        for b in bars:
            for ev in runner.step(b):
                if ev["kind"] in ("setup", "sweep", "skipped"):
                    continue
                sid = Store.sid(spec.name, ev["setup"])
                row = self.store.get(sid)
                if row and row["status"] not in FINAL:
                    self._store_outcome(sid, ev)
                    catchup.append((ev, row))
        self.syms[spec.name] = ss
        log.info("%s warmup %d nến, nến cuối %s", spec.name, len(bars), self._t(runner.last_t) if bars else "-")
        for ev, row in catchup:
            text = self._follow_text(ss, ev, note=" <i>(diễn ra lúc bot tắt)</i>")
            if text:
                await self.tg.send(text, reply_to=row["msg_id"])
        # setup còn hiệu lực nhưng chưa từng gửi (xuất hiện lúc bot tắt)
        active = runner.order or (runner.pos.setup if runner.pos else None)
        if active is not None and self.store.get(Store.sid(spec.name, active)) is None:
            age_min = (time.time() * 1000 - active.created_t) / 60000 - 15
            lim = self.st.startup_resend_max_min
            if lim > 0 and age_min > lim:
                # nhiều khả năng đã gửi trước khi restart (DB bị mất) -> chỉ ghi DB để theo dõi tiếp, không gửi lại
                log.info("%s: setup %s cũ %.0f phút > %d -> không gửi lại", spec.name, active.dir, age_min, lim)
                self.store.insert_setup(spec.name, active, None)
                if runner.pos is not None:
                    self.store.update(Store.sid(spec.name, active), status="filled",
                                      fill_price=runner.pos.fill_price)
                return
            await self._send_setup(ss, {"setup": active, "vol_ratio": None, "crt": None},
                                   note=" <i>(phát hiện khi khởi động)</i>")
            if runner.pos is not None:
                sid = Store.sid(spec.name, active)
                self.store.update(sid, status="filled", fill_price=runner.pos.fill_price)
                await self.tg.send(f"✅ {spec.name}: setup trên ĐÃ khớp entry @ "
                                   f"<code>{self._px(ss, runner.pos.fill_price)}</code>",
                                   reply_to=self.store.get(sid)["msg_id"])

    # ------------------------------------------------------------ loop
    async def _poll_symbol(self, ss: SymbolState) -> None:
        """
        Chỉ gọi API khi có thể đã có nến mới: nến [last_t, last_t+15m) đã xử lý -> nến kế tiếp đóng lúc last_t+30m.
        Trước đây gọi mỗi 10s (≈90 lần / nến) -> Binance 429 trên IP dùng chung của Render.
        """
        now = time.time()
        if now < ss.next_poll:
            return
        due = (ss.runner.last_t + 2 * M15) / 1000 + 3  # +3s chờ sàn chốt nến
        if now < due:
            ss.next_poll = due
            return
        prov = await self._provider(ss.spec.source)
        behind = int((now * 1000 - ss.runner.last_t) / M15) + 3
        n = min(max(behind, 5), self.st.warmup_bars)
        bars = await self._call(prov.closed_bars, ss.spec.ticker, n)
        new = [b for b in bars if b.t > ss.runner.last_t]
        for b in new:
            await self._handle_live(ss, ss.runner.step(b))
        if not new:
            # sàn chưa có nến mới: vài phút đầu hỏi lại mỗi 15s; lâu hơn (nghỉ cuối tuần/lễ) thì thưa dần
            late = now - due
            ss.next_poll = now + (15 if late < 300 else 60 if late < 3600 else 300)

    async def _report_error(self, name: str, ss: Optional[SymbolState], e: Exception) -> None:
        """
        Log mọi lỗi. Chỉ báo Telegram khi lỗi KÉO DÀI >= ERROR_ALERT_MIN phút (lỗi chập chờn của sàn tự hết thì im lặng),
        và mỗi cặp tối đa 1 tin / 30 phút. Hết lỗi sau khi đã báo -> gửi tin ✅.
        """
        msg = f"{type(e).__name__}: {e}"
        log.error("%s lỗi: %s", name, msg)
        now = time.time()
        if isinstance(e, RateLimited) and ss is not None:
            ss.next_poll = now + e.retry_after
        if ss is not None:
            ss.last_error = msg
            ss.fail_since = ss.fail_since or now
            since = ss.fail_since
        else:
            self.warmup_errors[name] = msg
            since = self._warmup_fail_since.setdefault(name, now)
        if now - since < self.st.error_alert_min * 60:
            return
        if now - self._err_sent.get(name, 0) < 1800:
            return
        self._err_sent[name] = now
        if ss is not None:
            ss.fail_alerted = True
        mins = int((now - since) / 60)
        await self.tg.send(f"⚠️ Bot lỗi ({name}, đã {mins} phút): <code>{msg[:300]}</code>\n"
                           f"<i>Bot vẫn chạy và tự thử lại.</i>")

    async def _poll_ok(self, ss: SymbolState) -> None:
        if ss.fail_alerted:
            await self.tg.send(f"✅ {ss.spec.name}: nguồn dữ liệu đã hoạt động lại.")
        ss.last_error, ss.fail_since, ss.fail_alerted = None, None, False

    async def run(self) -> None:
        names = ", ".join(f"{s.name}({s.source})" for s in self.st.symbols)
        for spec in self.st.symbols:
            try:
                await self._warmup(spec)
            except Exception as e:  # noqa: BLE001
                await self._report_error(spec.name, None, e)
        self.ready = True
        await self.tg.send(f"🤖 ICT bot đã chạy · preset <b>{self.st.preset}</b> · {names}\n"
                           f"Warmup xong: {', '.join(self.syms) or 'không cặp nào'}")
        while True:
            for spec in self.st.symbols:
                ss = self.syms.get(spec.name)
                try:
                    if ss is None:  # warmup lỗi trước đó -> thử lại (warmup tải 3000 nến -> giãn 2 phút / lần)
                        if time.time() < self._warmup_next.get(spec.name, 0):
                            continue
                        self._warmup_next[spec.name] = time.time() + 120
                        await self._warmup(spec)
                        self.warmup_errors.pop(spec.name, None)
                        self._warmup_fail_since.pop(spec.name, None)
                        await self.tg.send(f"✅ {spec.name}: đã kết nối lại nguồn dữ liệu, bắt đầu theo dõi.")
                        continue
                    await self._poll_symbol(ss)
                    await self._poll_ok(ss)
                except Exception as e:  # noqa: BLE001
                    await self._report_error(spec.name, ss, e)
            self.last_loop = time.time()
            await asyncio.sleep(self.st.poll_seconds)

    def start(self) -> None:
        self._task = asyncio.create_task(self.run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
        await self.tg.close()
        self.pool.shutdown(wait=False)

    @staticmethod
    def _market_open(name: str, now: datetime) -> bool:
        """BTC chạy 24/7. Forex nghỉ khoảng Thứ 6 21:00 UTC tới Chủ nhật 22:00 UTC (nới rộng để khỏi báo nhầm)."""
        if name == "BTCUSDT":
            return True
        wd, h = now.weekday(), now.hour
        if wd == 5 or (wd == 4 and h >= 21) or (wd == 6 and h < 23):
            return False
        return True

    def health(self) -> tuple[bool, dict]:
        """
        alive   = vòng lặp nền còn chạy (False -> HTTP 503, Render sẽ tự restart).
        healthy = alive + mọi cặp có dữ liệu mới (thị trường mở mà trễ > 30 phút, hoặc đang lỗi -> issues).
        """
        now = time.time()
        task_ok = self._task is not None and not self._task.done()
        loop_age = now - self.last_loop if self.last_loop else None
        stuck = self.ready and loop_age is not None and loop_age > max(300, self.st.poll_seconds * 20)
        alive = task_ok and not stuck
        issues: list[str] = []
        if not task_ok:
            issues.append("vòng lặp nền đã dừng")
        elif stuck:
            issues.append(f"vòng lặp không chạy {int(loop_age)}s")
        if not self.ready:
            issues.append("đang warmup")
        dt = datetime.now(timezone.utc)
        syms = {}
        for spec in self.st.symbols:
            ss = self.syms.get(spec.name)
            if ss is None:
                err = self.warmup_errors.get(spec.name)
                syms[spec.name] = {"ok": False, "error": err}
                if self.ready:
                    issues.append(f"{spec.name}: chưa warmup được ({(err or '')[:80]})")
                continue
            delay = round((now * 1000 - ss.runner.last_t) / 60000 - 15, 1) if ss.runner.last_t else None
            open_ = self._market_open(spec.name, dt)
            ok = ss.last_error is None and (not open_ or delay is None or delay <= 30)
            syms[spec.name] = {"ok": ok, "data_delay_min": delay, "market_open": open_, "error": ss.last_error}
            if ss.last_error:
                issues.append(f"{spec.name}: {ss.last_error[:80]}")
            elif not ok:
                issues.append(f"{spec.name}: dữ liệu trễ {delay} phút")
        body = {"ok": alive, "healthy": alive and self.ready and not issues, "ready": self.ready,
                "uptime_s": int(now - self.started_at),
                "last_loop_s_ago": round(loop_age, 1) if loop_age is not None else None,
                "issues": issues, "symbols": syms}
        return alive, body

    def status(self) -> dict:
        out = {"ready": self.ready, "preset": self.st.preset, "uptime_s": int(time.time() - self.started_at),
               "dry_run": self.tg.dry_run, "symbols": {}}
        for name, ss in self.syms.items():
            st = ss.runner.status()
            st["last_bar_utc"] = self._t(st["last_bar_utc"]) if st["last_bar_utc"] else None
            st["source"] = f"{ss.spec.source}:{ss.spec.ticker}"
            st["last_error"] = ss.last_error
            age_min = (time.time() * 1000 - ss.runner.last_t) / 60000 - 15
            st["data_delay_min"] = round(age_min, 1)
            out["symbols"][name] = st
        for name, err in self.warmup_errors.items():
            out["symbols"].setdefault(name, {"symbol": name, "ready": False, "last_error": err})
        return out
