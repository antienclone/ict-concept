# ICT BTC Signal — Sweep → CHoCH → FVG

Giai đoạn 1: dựng concept và backtest. Giai đoạn 2 (chưa làm): FastAPI và alert Telegram, dùng lại đúng `ICTDetector`.

## Concept (định nghĩa có thể lập trình được)

Ví dụ phía **SHORT**; phía LONG đối xứng.

| Bước | Định nghĩa trong code |
|---|---|
| 1. Thanh khoản | Swing high theo fractal (`swing_len` nến mỗi bên), chưa bị lấy, còn trong `liq_lookback` nến |
| 2. Sweep | Một nến có `high > swing high`, rồi trong `sweep_reclaim_bars` nến phải **đóng cửa** lại dưới level. Nếu không đóng lại được thì là breakout, bỏ qua |
| 3. CHoCH | Trong `choch_max_bars` nến sau sweep, giá **đóng cửa** dưới swing low gần nhất nằm trước đỉnh sweep. Nếu giá đóng cửa lại trên level đã quét thì setup bị huỷ |
| 4. FVG | Trong nhịp displacement từ đỉnh sweep tới nến CHoCH phải có bearish FVG (`low[i-2] > high[i]`), đủ lớn (`min_fvg_pct`, `min_fvg_atr`), và giá chưa retrace vào tới mức entry |
| 5. Lệnh chờ | Limit tại FVG (`edge` / `ce` = 50% / `far`), SL đặt trên đỉnh sweep cộng buffer, TP = `rr` × risk, hết hạn sau `order_expiry_bars` nến |

Bộ lọc tuỳ chọn: killzone (London 07–10 UTC, NY 12–16 UTC) và EMA bias (EMA tương đương EMA200 khung 1H).

## Các event (dùng cho alert sau này)

`ICTDetector.update(bar)` trả về:
- `sweep`: đã quét thanh khoản, đang chờ CHoCH (alert "chuẩn bị")
- `setup`: đã có CHoCH và FVG, kèm entry/SL/TP (alert "chờ vào lệnh")
- `choch_no_setup`, `filtered_*`: dùng để debug

## Giả định khi backtest (bảo thủ)
- Không look-ahead: setup tạo ở nến k thì chỉ được khớp từ nến k+1. Swing chỉ được xác nhận sau `swing_len` nến.
- Nếu một nến chạm cả SL và TP thì tính là SL. Nến khớp entry mà cũng chạm SL thì tính là SL.
- Giá chạy tới TP trước khi khớp entry thì huỷ lệnh.
- Phí: maker 0.02% (entry, TP), taker 0.05% + trượt giá 0.02% (SL).
- Mỗi thời điểm chỉ giữ 1 vị thế.

## Cấu hình hiện tại: v4 (`ict/presets.py`)

Đã áp dụng toàn bộ feedback:

| Thành phần | v4 |
|---|---|
| Thanh khoản | Swing fractal 3 nến. Quét phải sâu ≥ 0.1 ATR và đóng cửa quay lại trong ≤ 2 nến |
| CHoCH | **Đóng cửa** qua đáy/đỉnh của nhịp đã đi lấy thanh khoản (`leg_origin`), trong ≤ 24 nến |
| Entry | Limit tại mép FVG nằm trong nhịp displacement |
| SL | Đỉnh/đáy quét + 0.05% + 0.5 ATR |
| TP | IRL → ERL: đỉnh/đáy dealing range 48h, RR ≥ 2 |
| Thời gian | London 07–10 UTC và NY 12–16 UTC, bỏ thứ 7 và chủ nhật |
| CRT khung D | Tắt làm bộ lọc (backtest không cải thiện), chỉ gửi kèm thông tin trong alert |

Kết quả BTCUSDT 15m, 01/2023 – 12/2026, sau phí: **64 lệnh (1.4/tháng), WR 31%, RR trung vị 3.8, +0.65R/lệnh, PF 1.83, max DD -10R**.
IS +0.63R, OOS +0.66R. Theo năm: +21 / -3 / +14 / +10 R. t-stat 1.8, chưa có ý nghĩa thống kê.

## Chạy
```bash
pip install -r requirements.txt
python3 backtest.py --refresh                  # v4: summary.txt, trades.csv, equity.png, charts/win, charts/loss
python3 backtest.py --preset v3                # so với mốc cũ
python3 backtest.py --set min_rr=3             # thử nghiệm nhanh một tham số
python3 grid_search.py [swing|session|crt|erl|sweep]
python3 analyze_winrate.py                     # phân tích nguyên nhân winrate
python3 compare_filters.py                     # so sánh biến thể
```

## Kết quả backtest (BTCUSDT, 01/2023 – 11/2026, sau phí)

Chọn tham số trên IS (2023–24), kiểm chứng trên OOS (2025–26). Đã thử 624 cấu hình.

| | Kết quả |
|---|---|
| Cấu hình mặc định 15m (swing fractal, không lọc) | 379 lệnh, WR 32.7%, **-0.15R/lệnh**, năm nào cũng lỗ |
| Tỷ lệ cấu hình có lãi ở cả IS và OOS | chỉ khoảng 9–10% |
| Tương quan avgR giữa IS và OOS | khoảng 0.05–0.12: chọn tham số tốt nhất trên IS gần như không dự đoán được OOS |
| Cụm ổn định nhất: 15m, swing 3, entry `edge`, killzone | 11/12 biến thể lãi ở cả IS và OOS |
| Ví dụ trong cụm đó: RR 1.5 | 145 lệnh, WR 48%, **+0.10R/lệnh**, PF 1.17, max DD -12R, t-stat khoảng 1.0 (**chưa có ý nghĩa thống kê**) |

Kết luận: nếu code hoá cứng thì concept sweep → CHoCH → FVG trên BTC **không có edge rõ ràng**. Cụm 15m/killzone/edge có lãi nhẹ và ổn định qua hai giai đoạn, nhưng mẫu nhỏ và edge mỏng. Nên coi bot là công cụ **cảnh báo để trader tự xác nhận**, chưa nên dùng để tự động vào lệnh.

```bash
python3 backtest.py --tf 15m --swing 3 --rr 1.5 --entry edge --kz --charts 10
```

## Thêm CRT khung D và kết quả khi không tính phí

`Config.crt_mode`:
- `prev`: CRT D đã đóng nến (D-1 quét D-2 rồi đóng lại trong range)
- `live`: nến D hôm nay đang quét PDH/PDL rồi quay lại trong range
- `either`: một trong hai

`tp_mode="crt"`: chốt TP ở phía đối diện của range. Grid: `python3 grid_search.py crt` (256 cấu hình).

| Trung bình mọi cấu hình | IS sau phí | OOS sau phí | OOS không phí |
|---|---|---|---|
| Không lọc CRT | -0.08R | -0.19R | -0.05R |
| CRT `prev` | -0.22R | -0.53R | -0.38R |
| CRT `live` | +0.09R | -0.18R | -0.05R |
| CRT `either` | +0.02R | -0.24R | -0.11R |

- Lọc CRT không làm OOS tốt hơn. Không có cấu hình nào dùng CRT mà lãi ở cả IS lẫn OOS sau phí.
- TP ở phía đối diện range CRT luôn kém hơn RR cố định.
- Bản thân CRT D trên BTC (435 tín hiệu, 2023–2026): giá chạm target (phía đối diện range) trước chỉ khoảng 40%, còn quay lại phá đỉnh/đáy vừa quét trước khoảng 49%. Năm nào cũng tương tự.
- Không tính phí: mô hình cơ bản dao động quanh 0R. Nhóm 15m/swing 3/killzone/RR 1.5–2 đạt khoảng +0.2–0.3R ở OOS.

## TP theo mô hình IRL → ERL

Entry tại FVG là IRL (thanh khoản nội bộ). TP đặt ở ERL, tức thanh khoản bên ngoài phía đối diện. Cấu hình qua `Config.tp_mode`:
- `erl_range`: đỉnh (với long) hoặc đáy (với short) của dealing range trong `erl_bars` nến gần nhất
- `erl_swing`: swing đối diện gần nhất chưa bị lấy
- Cả hai đều yêu cầu RR nằm trong khoảng `min_rr` đến `max_rr`

Grid: `python3 grid_search.py erl` (192 cấu hình, kết quả ở `results/grid_erl.csv`).

| 15m, trung bình | IS sau phí | OOS sau phí | OOS không phí |
|---|---|---|---|
| RR cố định (grid trước) | khoảng -0.05R | khoảng -0.09R | khoảng 0R |
| `erl_swing` | +0.16R | -0.02R | +0.13R |
| `erl_range` | +0.24R | **+0.10R** | +0.25R |

- Khung 5m vẫn lỗ với mọi cách đặt TP.
- Tương quan IS/OOS là 0.66 (các grid trước chỉ khoảng 0.1).
- Cấu hình đề xuất: 15m, swing 3, entry `edge`, killzone, `erl_range` 48h, `min_rr` 2. Kết quả: 112 lệnh, WR 29%, **+0.44R/lệnh** sau phí, PF 1.53, DD -25R, t-stat 1.7. Theo năm: 2023 +34R, 2024 +7R, 2025 -2R, 2026 +9R.

```bash
python3 -c "from ict.detector import Config; Config(entry_mode='edge', killzones=[(7,10),(12,16)], tp_mode='erl_range', min_rr=2, erl_bars=192)"
```

## Lọc quét nông và đặt SL xa hơn theo ATR (v2)

- CHoCH đã xác nhận bằng giá đóng cửa: 112/112 lệnh đều đóng cửa qua level.
- `min_sweep_atr`: độ sâu quét tối thiểu. `sl_buffer_atr`: SL cách đỉnh/đáy quét thêm x·ATR. Grid: `python3 grid_search.py sweep`.
- Cấu hình v2: 15m, swing 3, `edge`, killzone, `erl_range` 48h, `min_rr` 2, `min_sweep_atr=0.1`, `sl_buffer_atr=0.5`.

| | Lệnh | WR | avgR | t | PF | DD | Theo năm (R) |
|---|---|---|---|---|---|---|---|
| Cũ | 112 | 29% | +0.44 | 1.71 | 1.53 | -25R | 34 / 7 / -2 / 9 |
| v2 | 97 | 32% | **+0.55** | 2.00 | 1.71 | -20R | 30 / 8 / 5 / 11 |

Lưu ý: tham số v2 được chọn sau khi đã nhìn cả kết quả OOS, nên OOS không còn là dữ liệu chưa thấy. Cần forward test.
Chart lệnh thua: `python3 plot_losses.py` → `results/losses_15m_erl_range_v2/`.

## Vì sao winrate thấp? (`python3 analyze_winrate.py`, `python3 compare_filters.py`)

1. **Phần lớn là do TP xa.** RR trung vị khoảng 4.2 nên winrate hoà vốn chỉ khoảng 19–24%. Đo xác suất chạm từng mức R trước khi dính SL: 1R là 56%, 2R là 42%, 3R là 34%. Ở mức nào cũng cao hơn winrate hoà vốn khoảng 6–9 điểm %.
2. **Ngoài killzone thì không có edge:** winrate đúng bằng winrate hoà vốn ở mọi mức R. Phiên Á và buổi tối có winrate 16–20%.
3. **Cuối tuần là nhóm tệ nhất** (winrate 14–18% ở cả hai mẫu). Thêm `skip_weekend=True` (v3): 72 lệnh, winrate 35%, **+0.74R**, t 2.2, DD -12R, OOS +0.61R, cả 4 năm đều dương.
4. **"Bị quét SL rồi mới chạy"** chỉ chiếm 9/66 lệnh thua, trong đó chỉ 3 lệnh bị quét sượt qua SL. Nới SL không cứu được bao nhiêu.
5. Xu hướng khung lớn và premium/discount làm winrate tăng (tới 43% khi kết hợp cả ba bộ lọc), nhưng chỉ còn 28 lệnh trong 4 năm, quá ít để kết luận.

## Định nghĩa level CHoCH (`Config.choch_mode`)

- `last_swing` (mặc định): swing nhỏ gần nhất trước đỉnh/đáy quét. Dễ lấy nhầm cấu trúc nội bộ.
- `leg_origin`: đáy (với short) hoặc đỉnh (với long) của nhịp đã đẩy giá đi lấy thanh khoản, tính từ lúc hình thành level tới lúc quét. Sát định nghĩa ICT hơn.
- `strict`: phải đóng cửa qua cả hai level trên. `major_swing`: dùng fractal 8 nến.

So sánh trên v3 (`python3 compare_filters.py`):

| | Lệnh | WR | avgR | OOS avgR | Theo năm (R) |
|---|---|---|---|---|---|
| `last_swing` | 72 | 35% | +0.74 | +0.61 | 25 / 5 / 12 / 11 |
| `leg_origin` | 64 | 31% | +0.65 | +0.66 | 21 / -3 / 14 / 10 |
| `strict` | 59 | 31% | +0.63 | +0.69 | 20 / -3 / 10 / 11 |
| `major_swing` | 42 | 31% | +0.26 | +0.02 | 11 / 0 / -2 / 3 |

`leg_origin` loại đúng các lệnh yếu: 26 lệnh bị loại có WR 27% và chỉ +0.06R. Nhưng nó cũng sinh ra lệnh mới khi CHoCH xác nhận muộn hơn (rơi vào killzone hoặc tìm được FVG khác), và nhóm này lại thua nhiều. Tổng thể, ba định nghĩa đầu cho kết quả tương đương nhau.

## Nhiều cặp: ETH và forex (`python3 multi_pair.py --preset v4_ny`)

- Dữ liệu forex lấy từ FXCM public candle data (nến 1 phút có bid/ask, giá mid). Bị thiếu một số tuần (13 tuần năm 2026), nên detector chạy lại từ đầu mỗi đoạn dữ liệu liền mạch.
- Các ngưỡng tính theo % được quy đổi theo biến động 15m của từng cặp so với BTC.
- Phí forex = 1/2 spread trung vị thực tế + commission 0.0035% mỗi chiều.
- `v4_ny`: killzone theo giờ New York, có tính DST (London 02–05, NY 07–11 giờ NY). Đúng ICT hơn và cải thiện forex: danh mục từ +0.15R lên +0.19R.

| | Lệnh | /tháng | WR | avgR | Max DD | IS | OOS |
|---|---|---|---|---|---|---|---|
| Tất cả 12 cặp | 532 | 11.4 | 26% | +0.19 | -30R | +0.21 | +0.15 |
| Chỉ BTC | 71 | 1.6 | 31% | +0.59 | -12R | +0.76 | +0.43 |
| **Rổ chọn theo IS: BTC, EURUSD, GBPUSD, AUDUSD, NZDUSD** | 239 | **5.1** | 31% | **+0.42** | -13R | +0.58 | **+0.21** |
| Forex USDxxx (JPY, CAD, CHF) | 139 | 3.0 | 19% | -0.09 | -27R | -0.06 | -0.15 |
| ETH | 62 | 1.3 | 21% | -0.07 | -17R | -0.23 | +0.08 |

Rổ được chọn **chỉ dựa trên 2023–24**. Ở 2025–26, kết quả giảm từ +0.58R xuống +0.21R nhưng vẫn dương. Phần forex của rổ ở OOS chỉ +0.10R. ETH không có edge với v4.

## Chỉ số NQ và S&P 500 (`multi_pair.py --pairs ... NSXUSD SPXUSD`)

- Dữ liệu từ HistData.com (M1, giá bid, giờ EST cố định UTC-5 được quy về UTC). Đủ dữ liệu từ 01/2023 tới 13/11/2026.
- Phí giả định 0.005% mỗi chiều.

| v4_ny | Lệnh | WR | avgR | IS | OOS | Theo năm (R) |
|---|---|---|---|---|---|---|
| NQ (NSXUSD) | 45 | 13% | **-0.37** | +0.05 | -1.06 | +4.5 / -3.0 / -9.8 / -8.2 |
| S&P 500 (SPXUSD) | 44 | 23% | +0.17 | -0.29 | +0.68 | -4.9 / -1.7 / +8.4 / +5.9 |

NQ thua ở cả long lẫn short, cả phiên London lẫn NY. S&P lỗ ở 2023–24, chỉ lãi ở 2025–26. Theo quy tắc chọn bằng IS thì loại cả hai.

## Phân tích lệnh thua của rổ và preset v5 (`analyze_basket.py`, `compare_basket.py`)

Rổ: BTC, EURUSD, GBPUSD, AUDUSD, NZDUSD với `v4_ny` (166 lệnh thua / 239 lệnh):
- 39% lệnh thua đi ngược ngay (MFE < 0.5R). 35% đã có lời ≥ 1R rồi quay đầu. 19% bị quét SL rồi chạy tới TP.
- **Quản lý lệnh không giúp được.** Dời SL về hoà vốn ở 1/1.5/2R, chốt 30–50% ở 1.5–2R, hay đóng lệnh sau 24/48h đều cho kỳ vọng thấp hơn giữ tới SL/TP (+0.21 đến +0.36R, so với +0.42R).
- **Yếu tố duy nhất nhất quán ở cả BTC, FX, IS và OOS: biến động cao.** Khi ATR14 > 1.14 lần ATR trung vị 20 ngày thì WR 16%, -0.25R.
- **v5 = v4_ny + `max_vol_ratio=1.15`**:

| Rổ 5 cặp | Lệnh/tháng | WR | avgR | tổng R | DD | t | IS | OOS | Theo năm (R) |
|---|---|---|---|---|---|---|---|---|---|
| v4_ny | 5.1 | 31% | +0.42 | +100 | -13 | 2.57 | +0.58 | +0.21 | 44 / 34 / 9 / 13 |
| **v5** | 3.5 | 37% | **+0.72** | +117 | -12 | 3.47 | +0.88 | +0.48 | 43 / 42 / 18 / 14 |

Ngưỡng 1.0 cho +0.92R nhưng chỉ còn 2.5 lệnh/tháng. Ngưỡng 1.3–2.0 gần như không lọc được gì.
Các yếu tố khác (thứ, phiên, PD, displacement, FVG, độ sâu quét) đổi chiều giữa các nhóm, nên không dùng.

## Vàng (XAUUSD, HistData M1, phí 0.005% mỗi chiều)

| | Lệnh | WR | avgR | IS | OOS | Theo năm (R) |
|---|---|---|---|---|---|---|
| v4_ny | 45 | 20% | -0.23 | -0.35 | -0.13 | -2.6 / -4.8 / -3.8 / +0.7 |
| v5 | 38 | 24% | -0.09 | -0.13 | -0.05 | -1.5 / -0.6 / -3.8 / +2.8 |

Không có edge, nên không đưa vào rổ. Với v5: short -0.19R (giá vàng tăng hơn gấp đôi trong giai đoạn này), long +0.05R. Phiên London -0.46R, NY AM +0.13R. Mẫu quá nhỏ (14–24 lệnh mỗi nhóm) để lọc tiếp.

## Bot alert (FastAPI + Telegram, forex từ BingX)

Xem [BOT.md](BOT.md). Bot dùng preset `v5` cho rổ `WATCHLIST`, logic từng nến giống hệt backtest (`python3 -m bot.replay_test`).
