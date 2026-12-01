# ICT Alert Bot (FastAPI + Telegram)

Bot chỉ **gửi cảnh báo**, không tự vào lệnh. Mô hình: preset `v5`, khung 15m, rổ BTC + EURUSD, GBPUSD, AUDUSD, NZDUSD.

| Dữ liệu | Nguồn | Ghi chú |
|---|---|---|
| BTC | Binance spot | không cần key, đúng dữ liệu backtest |
| EURUSD, GBPUSD, AUDUSD, NZDUSD | **BingX perpetual** (`NCFXEUR2USD-USDT`...) | không cần key; lịch sử từ 23/08/2026 |

Chạy được trên **macOS, Linux, Windows**, không cần key dữ liệu, không cần mở phần mềm trading nào. Chỉ cần token Telegram.

## Bot gửi gì

| Tin nhắn | Khi nào |
|---|---|
| 🟢/🔴 **SETUP** kèm chart | Có quét thanh khoản → CHoCH đóng cửa → FVG, qua đủ bộ lọc (killzone London/NY, không cuối tuần, biến động bình thường). Kèm entry (limit tại mép FVG), SL, TP (ERL 48h), RR, biến động, trạng thái CRT khung D |
| ✅ Khớp entry | Giá chạm entry (reply vào tin setup) |
| 🎯 TP / 🛑 SL | Kết quả tính bằng R, chưa trừ phí |
| ⌛ / ⏭ / ♻️ | Lệnh chờ hết hạn / giá chạy tới TP trước khi khớp / bị setup mới thay thế |
| ℹ️ | Có setup mới nhưng lệnh trước còn mở, nên bỏ qua (giống backtest) |
| ⚠️ | Lỗi nguồn dữ liệu (mỗi cặp tối đa 1 tin / 30 phút). Bot vẫn chạy và tự thử lại |

Logic từng nến **giống hệt backtest**: `python3 -m bot.replay_test` chạy bot trên dữ liệu lịch sử, kết quả khớp 100% với backtest trên cả 5 cặp.
Kỳ vọng từ backtest: khoảng 3.5 setup/tháng cho cả rổ, WR khoảng 37%, RR khoảng 4. Chuỗi thua 8–10 lệnh liên tiếp là bình thường.

## Cài đặt

1. **Bot Telegram**:
   - Nhắn `@BotFather`, gõ `/newbot`, lấy token.
   - Nhắn một tin bất kỳ cho bot (hoặc thêm bot vào group), rồi mở `https://api.telegram.org/bot<TOKEN>/getUpdates` để lấy `chat.id`.
2. Cài đặt và chạy (macOS/Linux):
   ```bash
   cd ict-concept
   python3 -m venv .venv && source .venv/bin/activate
   pip install -r requirements-bot.txt
   cp .env.example .env      # điền TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
   python3 -m bot
   ```
   Bot nạp 3000 nến mỗi cặp (khoảng 1 tháng) rồi gửi tin "🤖 ICT bot đã chạy". Kiểm tra Telegram bằng `curl -X POST http://127.0.0.1:8000/test-alert`.
3. Chạy 24/7: bot cần chạy liên tục để không bỏ lỡ setup. Nên dùng một VPS Linux nhỏ với `systemd`, ví dụ:
   ```ini
   # /etc/systemd/system/ict-bot.service
   [Service]
   WorkingDirectory=/opt/ict-concept
   ExecStart=/opt/ict-concept/.venv/bin/python -m bot
   Restart=always
   [Install]
   WantedBy=multi-user.target
   ```
   Trên Mac có thể để chạy trong `tmux`/`screen`, nhưng máy ngủ thì bot dừng. Khi bật lại, bot sẽ báo bù (xem phần Lưu ý).

## Deploy lên Render

Repo có sẵn `render.yaml`, cấu hình gồm:
- Web Service gói Starter, region Frankfurt
- Disk 1GB để lưu SQLite
- Có kiểm tra health

Các bước:
1. Render Dashboard → **New → Blueprint** → kết nối GitHub → chọn repo `ict-concept`.
2. Render sẽ hỏi `TELEGRAM_BOT_TOKEN` và `TELEGRAM_CHAT_ID`, điền giống `.env`. `ADMIN_TOKEN` được tạo tự động.
3. Bấm **Apply**. Build xong, bot nạp dữ liệu khoảng 1–2 phút rồi gửi "🤖 ICT bot đã chạy" lên channel.
4. Kiểm tra:
   - Mở `https://<tên-service>.onrender.com/health`. Bình thường sẽ thấy `"healthy": true, "issues": []`.
   - Theo dõi 24/7: dùng UptimeRobot (miễn phí), loại Keyword, URL `/health`, báo động khi **không** có chữ `"healthy":true`.
   - Gửi tin thử: `curl -X POST -H "X-Admin-Token: <ADMIN_TOKEN>" https://<tên-service>.onrender.com/test-alert`.
     Lấy `ADMIN_TOKEN` ở tab Environment của service.

Lưu ý:
- **Không dùng region Mỹ**: Binance chặn IP Mỹ (HTTP 451), bot sẽ không lấy được nến BTC.
- **Gói Free không phù hợp**:
  - Service ngủ sau 15 phút không có request, nên bot sẽ bỏ lỡ setup.
  - Free không có disk, nên mỗi lần restart sẽ mất lịch sử và có thể gửi lại setup đang còn hiệu lực.
- Chỉ chạy **1 instance**. Nếu chạy 2 instance, mỗi tin sẽ bị gửi 2 lần.
- `/status`, `/signals`, `/stats` để public chỉ đọc, không lộ token. `/test-alert` bắt buộc có `ADMIN_TOKEN`.

## API

| Endpoint | Nội dung |
|---|---|
| `GET /health` | `ok`: vòng lặp còn chạy (nếu chết/treo trả **HTTP 503**, Render tự restart). `healthy`: mọi cặp có dữ liệu mới, nếu không thì xem `issues` (forex nghỉ cuối tuần không tính là lỗi) |
| `GET /status` | từng cặp: nến cuối, độ trễ dữ liệu, lệnh chờ / vị thế ảo, biến động, CRT, lỗi gần nhất |
| `GET /signals?limit=50` | các tín hiệu gần nhất (lưu trong `bot_signals.sqlite`) |
| `GET /stats` | thống kê forward test: WR, tổng R, theo từng cặp |
| `POST /test-alert` | gửi tin thử |

Mặc định bot chỉ nghe `127.0.0.1`. Khi chạy public (Render), `HOST=0.0.0.0` và nên đặt `ADMIN_TOKEN`.

## Lưu ý

- **Khởi động lại / máy ngủ**: bot dựng lại trạng thái từ lịch sử. Setup đã gửi sẽ không gửi lại. Kết quả của các lệnh diễn ra lúc bot tắt được báo kèm chú thích. Setup xuất hiện lúc bot tắt mà vẫn còn hiệu lực sẽ được gửi kèm "(phát hiện khi khởi động)".
- **Dữ liệu BingX khác dữ liệu backtest (FXCM)**: giá chỉ lệch khoảng 0.3 pip (6–8% biên độ nến 15m), nhưng đủ để swing hoặc cú quét xuất hiện hay biến mất.
  Trên giai đoạn chung 05/10–27/11/2026: BingX cho **3 setup**, dữ liệu backtest cho **11 setup**. Cả 3 setup BingX đều trùng với dữ liệu backtest (cùng thời điểm, cùng kết quả), nhưng BingX bỏ sót 8 setup (chủ yếu AUDUSD/NZDUSD).
  Vì vậy số tín hiệu thực tế có thể ít hơn backtest. Theo dõi `/stats` để đánh giá.
- R trong tin nhắn **chưa trừ phí/spread**.
- Đây là công cụ cảnh báo cho forward test. Edge từ backtest (t-stat khoảng 3.5, nhưng có chọn tham số sau khi đã xem dữ liệu) chưa được chứng minh trên dữ liệu thật.
- Nguồn thay thế: **OANDA** (`EURUSD:oanda:EUR_USD`, cần `OANDA_TOKEN` demo) hoặc **MT5** (chỉ Windows, `pip install MetaTrader5`, `EURUSD:mt5:EURUSD`).

## Test (không cần token)

```bash
python3 -m bot.replay_test        # bot live khớp backtest trên 5 cặp
python3 -m bot.sim_test           # mô phỏng live + tắt/bật lại bot (BTC), in tin nhắn
DRY_RUN=true SYMBOLS=BTCUSDT:binance:BTCUSDT python3 -m bot   # chạy thật với BTC, tin nhắn in ra log
```
