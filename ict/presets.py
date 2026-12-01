"""
Các cấu hình đã chốt. Bot live và backtest đều lấy từ đây.

v4 = toàn bộ feedback đã áp dụng:
  - CHoCH: ĐÓNG CỬA qua đáy/đỉnh của nhịp đã đi lấy thanh khoản (leg_origin)
  - Quét phải sâu >= 0.1 ATR (bỏ quét vài chục giá)
  - SL = đỉnh/đáy quét + 0.05% + 0.5 ATR (tránh làm thanh khoản cho thị trường)
  - Entry: limit tại mép FVG
  - TP: IRL -> ERL = đỉnh/đáy dealing range 48h, RR >= 2
  - Chỉ London (07-10 UTC) & New York (12-16 UTC) killzone, bỏ thứ 7/chủ nhật
  - CRT khung D: TẮT làm bộ lọc (backtest không cải thiện), chỉ gửi kèm thông tin trong alert
"""
from .detector import Config

KILLZONES = [(7, 10), (12, 16)]

PRESETS = {
    "v4": dict(
        swing_len=3,
        choch_mode="leg_origin",
        choch_max_bars=24,
        min_sweep_atr=0.1,
        sl_buffer_atr=0.5,
        entry_mode="edge",
        tp_mode="erl_range",
        erl_bars=192,          # 48h trên 15m
        min_rr=2.0,
        killzones=KILLZONES,
        skip_weekend=True,
        crt_mode="none",
    ),
    # v4 nhưng killzone theo giờ New York (DST): London 02-05, NY 07-11 giờ NY
    "v4_ny": None,
    # các mốc trước để so sánh
    "v3": dict(entry_mode="edge", tp_mode="erl_range", erl_bars=192, min_rr=2.0, killzones=KILLZONES,
               min_sweep_atr=0.1, sl_buffer_atr=0.5, skip_weekend=True),
    "v1_erl": dict(entry_mode="edge", tp_mode="erl_range", erl_bars=192, min_rr=2.0, killzones=KILLZONES),
    "v0_rr": dict(entry_mode="edge", rr=1.5, killzones=KILLZONES),
    "baseline": dict(),
}


PRESETS["v4_ny"] = {**PRESETS["v4"], "killzones": [(2, 5), (7, 11)], "killzone_tz": "America/New_York"}
# v5 = v4_ny + bỏ setup khi biến động cao hơn bình thường (ATR14 > 1.15 x ATR trung vị 20 ngày)
PRESETS["v5"] = {**PRESETS["v4_ny"], "max_vol_ratio": 1.15, "vol_lookback_bars": 1920}


# Rổ cặp đề xuất: chọn CHỈ dựa trên giai đoạn 2023-24 (IS avgR > 0.2R) với preset v4_ny
WATCHLIST = ["BTCUSDT", "EURUSD", "GBPUSD", "AUDUSD", "NZDUSD"]


def preset(name: str = "v4", **overrides) -> Config:
    return Config(**{**PRESETS[name], **overrides})


# Hệ số quy đổi các ngưỡng % theo biến động 15m so với BTC (median (h-l)/c, dữ liệu 2023-2026).
# Cố định để bot live dùng đúng config như backtest (multi_pair.py tính cùng công thức).
SCALE = {"BTCUSDT": 1.0, "EURUSD": 0.1958, "GBPUSD": 0.2184, "AUDUSD": 0.2971, "NZDUSD": 0.3072}
PCT_PARAMS = ("min_fvg_pct", "min_risk_pct", "max_risk_pct", "sl_buffer_pct")


def symbol_config(name: str, preset_name: str = "v5", **overrides) -> Config:
    """Config cho 1 cặp: preset + quy đổi ngưỡng % theo SCALE."""
    base = preset(preset_name)
    k = SCALE.get(name, 1.0)
    return preset(preset_name, **{p: getattr(base, p) * k for p in PCT_PARAMS}, **overrides)
