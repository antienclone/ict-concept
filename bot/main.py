"""
FastAPI app: chạy vòng lặp alert nền + API xem trạng thái.
  python -m bot                       # mặc định 127.0.0.1:8000
  GET  /health      bot còn sống? (503 nếu vòng lặp chết; healthy/issues: dữ liệu từng cặp)
  GET  /status      trạng thái từng cặp (nến cuối, lệnh chờ, vị thế ảo, biến động, CRT)
  GET  /signals     tín hiệu gần nhất (SQLite)
  GET  /stats       thống kê forward test (R chưa trừ phí)
  POST /test-alert  gửi tin thử lên Telegram
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

import os
import secrets

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse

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


@app.api_route("/health", methods=["GET", "HEAD"])
async def health():
    # 200 khi bot còn chạy (kể cả lúc warmup / 1 nguồn dữ liệu lỗi -> xem "healthy" và "issues").
    # 503 khi vòng lặp nền chết hoặc treo -> Render health check sẽ restart service.
    alive, body = service.health()
    return JSONResponse(body, status_code=200 if alive else 503)


@app.get("/status")
async def status():
    return service.status()


@app.get("/signals")
async def signals(limit: int = 50):
    return service.store.recent(limit)


@app.get("/stats")
async def stats():
    return service.store.stats()


ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "")


@app.post("/test-alert")
async def test_alert(x_admin_token: str = Header(default="")):
    # Khi chạy public (Render), bắt buộc đặt ADMIN_TOKEN để người lạ không spam channel được.
    if ADMIN_TOKEN and not secrets.compare_digest(x_admin_token, ADMIN_TOKEN):
        raise HTTPException(status_code=401, detail="Sai hoặc thiếu header X-Admin-Token")
    mid = await service.tg.send("🧪 Test alert từ ICT bot — kết nối Telegram OK.")
    return {"sent": mid is not None, "message_id": mid, "dry_run": service.tg.dry_run}
