"""
FastAPI app: chạy vòng lặp alert nền + API xem trạng thái.
  python -m bot                       # mặc định 127.0.0.1:8000
  GET  /health      bot còn sống?
  GET  /status      trạng thái từng cặp (nến cuối, lệnh chờ, vị thế ảo, biến động, CRT)
  GET  /signals     tín hiệu gần nhất (SQLite)
  GET  /stats       thống kê forward test (R chưa trừ phí)
  POST /test-alert  gửi tin thử lên Telegram
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from bot.config import settings
from bot.service import Service

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
service = Service(settings)


@asynccontextmanager
async def lifespan(app: FastAPI):
    service.start()
    yield
    await service.stop()


app = FastAPI(title="ICT Sweep→CHoCH→FVG alert bot", lifespan=lifespan)


@app.get("/health")
async def health():
    return {"ok": True, "ready": service.ready}


@app.get("/status")
async def status():
    return service.status()


@app.get("/signals")
async def signals(limit: int = 50):
    return service.store.recent(limit)


@app.get("/stats")
async def stats():
    return service.store.stats()


@app.post("/test-alert")
async def test_alert():
    mid = await service.tg.send("🧪 Test alert từ ICT bot — kết nối Telegram OK.")
    return {"sent": mid is not None, "message_id": mid, "dry_run": service.tg.dry_run}
