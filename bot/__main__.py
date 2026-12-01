import os

import uvicorn

import bot.config  # noqa: F401  (nạp .env trước khi đọc HOST/PORT)

if __name__ == "__main__":
    uvicorn.run("bot.main:app", host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "8000")),
                log_level="info")
