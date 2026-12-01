"""
Liệt kê các chat/channel mà bot đã nhận được tin (đọc TELEGRAM_BOT_TOKEN trong .env).
  python3 -m bot.find_chat
Trước khi chạy: thêm bot làm ADMIN của channel, rồi đăng 1 bài bất kỳ trong channel.
"""
import httpx

from bot.config import settings

if not settings.telegram_token:
    raise SystemExit("Chưa có TELEGRAM_BOT_TOKEN trong .env")

r = httpx.get(f"https://api.telegram.org/bot{settings.telegram_token}/getUpdates", timeout=20).json()
if not r.get("ok"):
    raise SystemExit(f"Lỗi Telegram: {r}")

chats = {}
for u in r["result"]:
    for key in ("message", "channel_post", "my_chat_member", "edited_channel_post"):
        if key in u:
            c = u[key]["chat"]
            chats[c["id"]] = (c.get("type"), c.get("title") or c.get("username") or c.get("first_name"))

if not chats:
    print("Chưa thấy chat nào. Hãy thêm bot làm admin channel rồi đăng 1 bài trong channel, sau đó chạy lại.")
for cid, (typ, name) in chats.items():
    print(f"{typ:10s} {name!s:30s} TELEGRAM_CHAT_ID={cid}")
