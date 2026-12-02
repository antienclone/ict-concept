"""Cấu hình bot đọc từ biến môi trường / file .env (đặt cạnh thư mục bot hoặc ở thư mục gốc)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv(ROOT / ".env")


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


@dataclass
class SymbolSpec:
    name: str        # tên nội bộ = khoá trong ict.presets.SCALE (BTCUSDT, EURUSD, ...)
    source: str      # "bingx" | "binance" | "oanda" | "mt5"
    ticker: str      # tên symbol trên nguồn (BingX: NCFXEUR2USD-USDT, OANDA: EUR_USD, MT5: EURUSD.m ...)


def _parse_symbols(raw: str) -> list[SymbolSpec]:
    out = []
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        parts = item.split(":")
        name = parts[0]
        source = parts[1] if len(parts) > 1 else "bingx"
        ticker = parts[2] if len(parts) > 2 else name
        out.append(SymbolSpec(name, source, ticker))
    return out


@dataclass
class Settings:
    telegram_token: str = field(default_factory=lambda: os.getenv("TELEGRAM_BOT_TOKEN", ""))
    telegram_chat_id: str = field(default_factory=lambda: os.getenv("TELEGRAM_CHAT_ID", ""))
    dry_run: bool = field(default_factory=lambda: _bool("DRY_RUN", False))
    preset: str = field(default_factory=lambda: os.getenv("PRESET", "v5"))
    symbols: list[SymbolSpec] = field(default_factory=lambda: _parse_symbols(os.getenv(
        "SYMBOLS",
        "BTCUSDT:binance:BTCUSDT,EURUSD:bingx:NCFXEUR2USD-USDT,GBPUSD:bingx:NCFXGBP2USD-USDT,"
        "AUDUSD:bingx:NCFXAUD2USD-USDT,NZDUSD:bingx:NCFXNZD2USD-USDT")))
    poll_seconds: int = field(default_factory=lambda: int(os.getenv("POLL_SECONDS", "10")))
    warmup_bars: int = field(default_factory=lambda: int(os.getenv("WARMUP_BARS", "3000")))
    send_charts: bool = field(default_factory=lambda: _bool("SEND_CHARTS", True))
    send_sweep_alerts: bool = field(default_factory=lambda: _bool("SEND_SWEEP_ALERTS", False))
    # Khi khởi động: setup còn hiệu lực mà DB chưa có -> chỉ gửi nếu xuất hiện trong N phút gần đây.
    # 0 = luôn gửi (server có disk). Render Free (không disk, DB mất mỗi lần restart) nên đặt ~30
    # để không gửi lại setup đã gửi trước khi restart.
    startup_resend_max_min: int = field(default_factory=lambda: int(os.getenv("STARTUP_RESEND_MAX_MIN", "0") or 0))
    # chỉ báo lỗi nguồn dữ liệu lên Telegram khi lỗi liên tục >= N phút (lỗi chập chờn của sàn thì bỏ qua)
    error_alert_min: int = field(default_factory=lambda: int(os.getenv("ERROR_ALERT_MIN", "10") or 10))
    db_path: str = field(default_factory=lambda: os.getenv("DB_PATH", str(ROOT / "bot_signals.sqlite")))
    # OANDA v20 API (tuỳ chọn, thay cho BingX)
    oanda_token: str = field(default_factory=lambda: os.getenv("OANDA_TOKEN", ""))
    oanda_env: str = field(default_factory=lambda: os.getenv("OANDA_ENV", "practice"))
    # MT5 (tuỳ chọn, chỉ Windows: nếu terminal đã đăng nhập sẵn thì để trống login/password/server)
    mt5_path: str = field(default_factory=lambda: os.getenv("MT5_PATH", ""))
    mt5_login: str = field(default_factory=lambda: os.getenv("MT5_LOGIN", ""))
    mt5_password: str = field(default_factory=lambda: os.getenv("MT5_PASSWORD", ""))
    mt5_server: str = field(default_factory=lambda: os.getenv("MT5_SERVER", ""))
    # giờ server broker lệch UTC bao nhiêu giờ. Trống = tự dò từ tick mới nhất
    mt5_utc_offset: str = field(default_factory=lambda: os.getenv("MT5_UTC_OFFSET", ""))


settings = Settings()
