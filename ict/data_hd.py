"""
Dữ liệu chỉ số từ HistData.com (M1 ASCII, giá bid). NSXUSD = Nasdaq 100, SPXUSD = S&P 500, XAUUSD = vàng.
Giờ trong file là EST cố định (UTC-5, KHÔNG có DST) -> cộng 5h ra UTC.
Năm cũ: 1 file/năm. Năm hiện tại: 1 file/tháng.
"""
from __future__ import annotations

import io
import os
import re
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
RAW_DIR = DATA_DIR / "histdata"
PAGE = "https://www.histdata.com/download-free-forex-historical-data/?/ascii/1-minute-bar-quotes/{sym}/{period}"
HEADERS = {"User-Agent": "Mozilla/5.0"}
HD_SYMBOLS = {"NSXUSD", "SPXUSD", "XAUUSD"}


def _download(sym: str, year: int, month: int | None, force: bool = False) -> Path | None:
    tag = f"{year}" if month is None else f"{year}{month:02d}"
    path = RAW_DIR / sym / f"{tag}.zip"
    if path.exists() and not force:
        return path
    period = f"{year}" if month is None else f"{year}/{month}"
    s = requests.Session()
    page = PAGE.format(sym=sym.lower(), period=period)
    r = s.get(page, headers=HEADERS, timeout=30)
    tk = re.search(r'id="tk" value="([^"]+)"', r.text)
    if r.status_code != 200 or not tk:
        return None
    data = {"tk": tk.group(1), "date": str(year), "datemonth": tag, "platform": "ASCII",
            "timeframe": "M1", "fxpair": sym}
    g = s.post("https://www.histdata.com/get.php", data=data, headers={**HEADERS, "Referer": page}, timeout=120)
    if g.status_code != 200 or not g.content.startswith(b"PK"):
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".tmp{os.getpid()}")
    tmp.write_bytes(g.content)
    os.replace(tmp, path)
    time.sleep(1)
    return path


def _read(path: Path) -> pd.DataFrame:
    with zipfile.ZipFile(path) as z:
        name = next(n for n in z.namelist() if n.endswith(".csv"))
        df = pd.read_csv(io.BytesIO(z.read(name)), sep=";", header=None, names=["ts", "o", "h", "l", "c", "v"])
    df["dt"] = pd.to_datetime(df["ts"], format="%Y%m%d %H%M%S").dt.tz_localize("UTC") + pd.Timedelta(hours=5)
    return df.drop(columns="ts")


def load_hd(sym: str, tf: str = "15m", start_year: int = 2023, refresh: bool = True) -> pd.DataFrame:
    out = DATA_DIR / f"{sym}_{tf}_hd_{start_year}.csv"
    if out.exists() and not refresh:
        return pd.read_csv(out)
    now = datetime.now(timezone.utc)
    paths = []
    for y in range(start_year, now.year + 1):
        if y < now.year:
            p = _download(sym, y, None)
            if p is None:  # năm vừa qua có thể vẫn ở dạng file tháng
                paths += [_download(sym, y, m) for m in range(1, 13)]
            else:
                paths.append(p)
        else:
            for m in range(1, now.month + 1):
                paths.append(_download(sym, y, m, force=(m >= now.month - 1)))
    m1 = pd.concat([_read(p) for p in paths if p is not None]).drop_duplicates("dt").sort_values("dt").set_index("dt")
    rule = {"15m": "15min", "5m": "5min", "1h": "1h"}[tf]
    bars = m1.resample(rule, label="left", closed="left").agg({"o": "first", "h": "max", "l": "min", "c": "last"})
    bars["v"] = m1["c"].resample(rule, label="left", closed="left").count()
    bars = bars.dropna(subset=["o"])
    bars = bars[bars.index + pd.Timedelta(rule) <= pd.Timestamp(now)]
    bars.insert(0, "t", (bars.index.astype("int64") // 10**6).astype("int64"))
    bars = bars.reset_index(drop=True)[["t", "o", "h", "l", "c", "v"]]
    tmp = out.with_suffix(f".tmp{os.getpid()}")
    bars.to_csv(tmp, index=False)
    os.replace(tmp, out)
    return bars
