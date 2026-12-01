"""
Mô phỏng bot chạy thật trên dữ liệu lịch sử (BTC, dữ liệu Binance đã cache), không cần mạng/Telegram:
  1. Bot warmup tới thời điểm A, sau đó nhận từng nến mới -> ghi lại mọi tin nhắn.
  2. "Tắt" bot ở thời điểm B, "bật lại" ở C (cùng DB) -> kiểm tra không gửi trùng
     và có báo kết quả của các lệnh diễn ra lúc bot tắt.
  python3 -m bot.sim_test [số_ngày_live]
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

from bot.config import Settings, SymbolSpec
from bot.service import Service
from ict.data import load
from ict.detector import Bar

OUT = Path("results/bot_sim")


class FakeProvider:
    def __init__(self, bars: list[Bar], cursor: int):
        self.bars, self.cursor = bars, cursor

    def digits(self, ticker):
        return 2

    def closed_bars(self, ticker, count):
        return self.bars[max(0, self.cursor - count): self.cursor]


def make_service(db: str, prov: FakeProvider, log: list):
    st = Settings()
    st.dry_run, st.db_path, st.preset, st.warmup_bars = True, db, "v5", 3000
    st.symbols = [SymbolSpec("BTCUSDT", "fake", "BTCUSDT")]
    svc = Service(st)
    svc.providers["fake"] = prov

    async def send(text, photo=None, reply_to=None):
        log.append({"text": text, "photo": photo, "reply_to": reply_to})
        if photo:
            OUT.mkdir(parents=True, exist_ok=True)
            (OUT / f"alert_{len(log):03d}.png").write_bytes(photo)
        return len(log)
    svc.tg.send = send
    return svc


async def live_steps(svc: Service, prov: FakeProvider, n: int):
    ss = svc.syms["BTCUSDT"]
    for _ in range(n):
        prov.cursor += 1
        await svc._poll_symbol(ss)


def find_setups(bars, a, b):
    """Chạy nhanh LiveRunner để biết setup nào xuất hiện ở đâu (chọn điểm tắt/bật bot)."""
    from bot.engine import LiveRunner
    from ict.presets import symbol_config
    r = LiveRunner("BTCUSDT", symbol_config("BTCUSDT", "v5"))
    out = []
    for i in range(a - 3000, b):
        for ev in r.step(bars[i]):
            if ev["kind"] == "setup" and i >= a:
                out.append(i)
    return out


def show(title, lg):
    print(f"\n================ {title}: {len(lg)} tin nhắn ================")
    for m in lg:
        tag = " [chart]" if m["photo"] else ""
        rep = f" [reply #{m['reply_to']}]" if m["reply_to"] else ""
        first = m["text"].splitlines()
        body = "\n".join(first if not m["photo"] else first[:2] + ["   ..."] + first[6:11])
        print(f"---{tag}{rep}\n{body}")


async def scenario(bars, db, stop_at, restart_at, end, title):
    log1, log2 = [], []
    prov = FakeProvider(bars, stop_at - 400)
    svc = make_service(db, prov, log1)
    await svc._warmup(svc.st.symbols[0])
    await live_steps(svc, prov, stop_at - prov.cursor)
    prov2 = FakeProvider(bars, restart_at)
    svc2 = make_service(db, prov2, log2)
    await svc2._warmup(svc2.st.symbols[0])
    await live_steps(svc2, prov2, end - restart_at)
    print(f"\n########## {title}")
    show("trước khi tắt", log1)
    show("sau khi bật lại", log2)
    ids = [r["id"] for r in svc2.store.recent(1000)]
    print("DB:", len(ids), "tín hiệu, trùng id:", len(ids) - len(set(ids)),
          "| trạng thái:", [(r["id"][-13:], r["status"]) for r in svc2.store.recent(10)])


async def main(days: int):
    df = load("BTCUSDT", "15m", "2023-01-01", refresh=False)
    bars = [Bar(int(r.t), r.o, r.h, r.l, r.c, r.v) for r in df.itertuples(index=False)]
    a = len(bars) - days * 96
    st = find_setups(bars, a, len(bars))
    print("setup tại các index:", st)
    s1, s2 = st[0], st[1]
    # 1) tắt ngay sau setup s1, bật lại sau 2 ngày -> phải báo kết quả "lúc bot tắt"
    await scenario(bars, tempfile.mktemp(suffix=".sqlite"), s1 + 1, s1 + 192, s1 + 300, "KỊCH BẢN 1: tắt ngay sau khi gửi setup")
    # 2) tắt trước setup s2, bật lại ngay sau khi s2 xuất hiện -> phải gửi setup kèm "(phát hiện khi khởi động)"
    await scenario(bars, tempfile.mktemp(suffix=".sqlite"), s2 - 20, s2 + 2, s2 + 300, "KỊCH BẢN 2: setup xuất hiện lúc bot tắt")


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 240))
