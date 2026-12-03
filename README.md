# othello-ws-bot

Bot Othello (gamevh.net qua bridge game8) tự động:
- **Chủ bàn**: tài khoản chính tạo bàn 15k ngồi chờ, thắng các guest -> gom xu.
- **Fleet guest**: N nick guest farm ở 300 xu (bot game vào) tới ~16k, rồi vào bàn chủ
  đứng im (thua) để chuyển toàn bộ xu về chủ; hết xu tự tạo nick mới.

> Repo PRIVATE vì chứa tài khoản game và logic farm/transfer.

## Thành phần

```
bot/
  othello_bot.py        # WS client + luật Othello + engine edax; chủ bàn và guest
  run_othello_game8.py  # guest: bridge game8 (Playwright) -> session -> bot
  fleet.py              # giám sát N guest (farm -> transfer -> đổi nick)
  gamevh_ws.py          # frame protocol WS gamevh
  gamevh_access.py      # login web + DNS-over-HTTPS patch
  edax/                 # engine edax (lEdax + data/eval.dat)
run_fleet.sh            # chạy chủ + fleet trong tmux
```

## Chạy nhanh (một máy: Cloud Shell / VPS)

Yêu cầu: Python 3.10+, tmux, Playwright Chromium.

```bash
pip install -r requirements.txt
python -m playwright install --with-deps chromium

# chủ bàn (mặc định nguyen066, bet 15k) + 15 guest
SLOTS=15 ./run_fleet.sh

tmux attach -t othello   # log chủ (hoặc /tmp/othello.log)
tmux attach -t fleet     # log fleet (hoặc /tmp/fleet.log)
```

Đổi tài khoản chủ:

```bash
GAMEVH_USER=... GAMEVH_PASS=... ./run_fleet.sh
```

## Cơ chế chuyển xu

1. Guest farm ở 300 xu — bot của game tự vào bàn (mức cược cao hơn bot game không vào).
2. Đạt `--target` (16.000) -> guest vào bàn 15k của chủ (`--join-log` đọc id bàn mới nhất
   từ log chủ), gửi `SET_CLIENT_MODE` ngồi vào ghế rồi **không đi nước nào** -> hết giờ,
   thua -> chủ +~14.400.
3. Guest < `--stop-below` (5.000) -> xoá profile + session, bridge nick mới (2000 xu).
4. Chờ đối thủ > `--no-opp` (120s): >= 15.000 -> chuyển xu luôn; hết bot sau khi
   đã chơi -> làm mới bàn giữ nguyên nick; bàn mới vẫn không có bot (2 lần) ->
   đổi nick. Hết ván cố định của game thì refresh bàn để xem còn bot không.
5. Nhiều guest cùng đủ tiền -> xếp hàng `flock /tmp/transfer.lock`, mỗi lúc 1 con
   vào bàn chủ; chờ quá 2h thì bỏ lượt, farm tiếp (không mất xu).
6. Trước khi ngồi, guest đọc danh sách ghế và xác minh ghế chủ đúng tên
   `--owner-name` (mặc định "Mai Đình Huy") — sai thì không ngồi, không mất xu.
7. Transfer lỗi -> farm tiếp, không mất tiến độ.

Chủ bàn `--recreate`: tạo bàn mới sau mỗi ván; WS bị server ngắt thì tự reconnect.

## Chạy 24/7 trên VPS

```bash
git clone <repo> && cd othello-ws-bot
pip install -r requirements.txt && python -m playwright install --with-deps chromium
nohup bash -c 'SLOTS=15 ./run_fleet.sh' >/dev/null 2>&1 &
```

RAM ~80MB/bot, CPU: nên 1 slot/0.25 vCPU (2 vCPU ~ 8 slot thoải mái, 15 slot chấp nhận được).

## GitHub Codespaces

Mở repo trong Codespaces (devcontainer tự cài Playwright/tmux) rồi:

```bash
SLOTS=15 ./run_fleet.sh
```

Codespaces free tier có hạn giờ/tháng — phù hợp test hơn là chạy 24/7.

## Ghi chú

- Session guest (`fleet_data/`) KHÔNG commit (xem `.gitignore`); nick mới tự sinh.
- Mỗi profile Chromium = 1 nick guest riêng; bridge tuần tự qua `/tmp/bridge.lock`.
- `--bet` là `betAmtId`: 0=30, 1=60, 2=150, 3=300, 4=600, 5=1500, 6=3000,
  7=6000, 8=15000, 9=30000, 10=60000, 11=150000.
