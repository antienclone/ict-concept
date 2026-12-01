"""
Dữ liệu forex 15m từ FXCM public candle data (nến 1 phút, có bid & ask, giờ UTC).
  https://candledata.fxcorporate.com/m1/{SYMBOL}/{YEAR}/{WEEK}.csv.gz
- Nến dùng giá MID = (bid + ask) / 2.
- Cột `spr` = spread trung bình (ask - bid) của các phút trong nến -> dùng để tính phí thực tế.
"""
from __future__ import annotations

import gzip
import io
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

BASE = "https://candledata.fxcorporate.com/m1/{sym}/{year}/{week}.csv.gz"
DATA_DIR = Path(__file__).resolve().parent.parent / "data"
RAW_DIR = DATA_DIR / "fxcm"
HEADERS = {"User-Agent": "Mozilla/5.0"}


def _fetch_week(sym: str, year: int, week: int, force: bool = False) -> Path | None:
    path = RAW_DIR / sym / f"{year}_{week:02d}.csv.gz"
    if path.exists() and not force:
        return path
    r = requests.get(BASE.format(sym=sym, year=year, week=week), headers=HEADERS, timeout=30)
    if r.status_code != 200 or not r.content:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".tmp{os.getpid()}")
    tmp.write_bytes(r.content)
    os.replace(tmp, path)
    return path


def _read_week(path: Path) -> pd.DataFrame:
    raw = gzip.decompress(path.read_bytes())
    enc = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8"
    df = pd.read_csv(io.StringIO(raw.decode(enc, errors="ignore")))
    df["dt"] = pd.to_datetime(df["DateTime"], format="%m/%d/%Y %H:%M:%S.%f", utc=True)
    return df


def load_fx(sym: str, tf: str = "15m", start_year: int = 2023, refresh: bool = True) -> pd.DataFrame:
    out = DATA_DIR / f"{sym}_{tf}_fx_{start_year}.csv"
    if out.exists() and not refresh:
        return pd.read_csv(out)
    now = datetime.now(timezone.utc)
    jobs = []
    for y in range(start_year, now.year + 1):
        last_w = 53 if y < now.year else now.isocalendar().week + 1
        for w in range(1, last_w + 1):
            recent = y == now.year and w >= now.isocalendar().week - 1
            jobs.append((sym, y, w, recent))
    with ThreadPoolExecutor(6) as ex:
        paths = list(ex.map(lambda j: _fetch_week(j[0], j[1], j[2], force=j[3]), jobs))
    frames = [_read_week(p) for p in paths if p is not None]
    m = pd.concat(frames).drop_duplicates("dt").sort_values("dt").set_index("dt")
    mid = pd.DataFrame({
        "o": (m.BidOpen + m.AskOpen) / 2, "h": (m.BidHigh + m.AskHigh) / 2,
        "l": (m.BidLow + m.AskLow) / 2, "c": (m.BidClose + m.AskClose) / 2,
        "spr": (m.AskClose - m.BidClose),
    })
    rule = {"15m": "15min", "5m": "5min", "1h": "1h"}[tf]
    bars = mid.resample(rule, label="left", closed="left").agg(
        {"o": "first", "h": "max", "l": "min", "c": "last", "spr": "mean"})
    bars["v"] = mid["c"].resample(rule, label="left", closed="left").count()
    bars = bars.dropna(subset=["o"])
    bars = bars[bars.index >= pd.Timestamp(f"{start_year}-01-01", tz="UTC")]
    # bỏ nến chưa đóng
    bars = bars[bars.index + pd.Timedelta(rule) <= pd.Timestamp(now)]
    bars.insert(0, "t", (bars.index.astype("int64") // 10**6).astype("int64"))
    bars = bars.reset_index(drop=True)[["t", "o", "h", "l", "c", "v", "spr"]]
    tmp = out.with_suffix(f".tmp{os.getpid()}")
    bars.to_csv(tmp, index=False)
    os.replace(tmp, out)
    return bars
