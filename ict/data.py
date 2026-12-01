"""Tải nến BTCUSDT từ Binance public API, cache ra CSV."""
from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

BASE = "https://api.binance.com/api/v3/klines"
DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def _ms(s: str) -> int:
    return int(datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp() * 1000)


def fetch_klines(symbol: str, interval: str, start: str, end: str | None = None) -> pd.DataFrame:
    start_ms = _ms(start)
    end_ms = _ms(end) if end else int(time.time() * 1000)
    rows = []
    cur = start_ms
    while cur < end_ms:
        r = requests.get(BASE, params={"symbol": symbol, "interval": interval,
                                       "startTime": cur, "endTime": end_ms, "limit": 1000}, timeout=20)
        r.raise_for_status()
        chunk = r.json()
        if not chunk:
            break
        rows += chunk
        cur = chunk[-1][0] + 1
        time.sleep(0.1)
    df = pd.DataFrame(rows, columns=["t", "o", "h", "l", "c", "v", "ct", "qv", "n", "tb", "tq", "ig"])
    df = df[["t", "o", "h", "l", "c", "v", "ct"]].astype({"o": float, "h": float, "l": float, "c": float, "v": float})
    df = df.drop_duplicates("t").sort_values("t").reset_index(drop=True)
    # bỏ nến chưa đóng
    now = int(time.time() * 1000)
    return df[df["ct"] < now].drop(columns="ct").reset_index(drop=True)


def _validate(df: pd.DataFrame, start: str) -> pd.DataFrame:
    df = df.dropna().astype({"t": "int64"})
    df = df[df["t"] >= _ms(start)].drop_duplicates("t").sort_values("t").reset_index(drop=True)
    assert df["t"].is_monotonic_increasing and len(df) > 0
    return df


def _atomic_write(df: pd.DataFrame, path: Path) -> None:
    tmp = path.with_suffix(f".tmp{os.getpid()}")
    df.to_csv(tmp, index=False)
    os.replace(tmp, path)


def load(symbol: str = "BTCUSDT", interval: str = "15m", start: str = "2023-01-01",
         refresh: bool = True) -> pd.DataFrame:
    """refresh=False: chỉ đọc cache (dùng trong worker song song để tránh race khi ghi file)."""
    DATA_DIR.mkdir(exist_ok=True)
    path = DATA_DIR / f"{symbol}_{interval}_{start}.csv"
    if path.exists():
        df = _validate(pd.read_csv(path), start)
        if not refresh:
            return df
        last = int(df["t"].iloc[-1])
        new = fetch_klines(symbol, interval, datetime.fromtimestamp(last / 1000 + 1, tz=timezone.utc)
                           .strftime("%Y-%m-%dT%H:%M:%S"))
        if len(new):
            df = _validate(pd.concat([df, new]), start)
            _atomic_write(df, path)
        return df
    df = _validate(fetch_klines(symbol, interval, start), start)
    _atomic_write(df, path)
    return df
