"""Gửi tin Telegram (Bot API). DRY_RUN=true -> chỉ in ra log."""
from __future__ import annotations

import logging
from typing import Optional

import httpx

log = logging.getLogger("bot.telegram")


class Telegram:
    def __init__(self, token: str, chat_id: str, dry_run: bool = False):
        self.token, self.chat_id, self.dry_run = token, chat_id, dry_run or not token or not chat_id
        if self.dry_run:
            log.warning("Telegram DRY_RUN: tin nhắn chỉ in ra log (thiếu token/chat_id hoặc DRY_RUN=true)")
        self.client = httpx.AsyncClient(timeout=30)
        self._fake_id = 0

    def _url(self, method: str) -> str:
        return f"https://api.telegram.org/bot{self.token}/{method}"

    async def send(self, text: str, photo: Optional[bytes] = None, reply_to: Optional[int] = None) -> Optional[int]:
        if self.dry_run:
            self._fake_id += 1
            log.info("[TELEGRAM DRY_RUN]%s%s\n%s", " (kèm chart)" if photo else "",
                     f" reply_to={reply_to}" if reply_to else "", text)
            return self._fake_id
        try:
            data = {"chat_id": self.chat_id, "parse_mode": "HTML"}
            if reply_to:
                data.update(reply_to_message_id=reply_to, allow_sending_without_reply=True)
            if photo is not None and len(text) <= 1024:
                r = await self.client.post(self._url("sendPhoto"), data={**data, "caption": text},
                                           files={"photo": ("chart.png", photo, "image/png")})
            else:
                r = await self.client.post(self._url("sendMessage"),
                                           data={**data, "text": text, "disable_web_page_preview": True})
            j = r.json()
            if not j.get("ok"):
                log.error("Telegram lỗi: %s", j)
                return None
            return j["result"]["message_id"]
        except Exception:  # noqa: BLE001
            log.exception("Telegram gửi lỗi")
            return None

    async def close(self) -> None:
        await self.client.aclose()
