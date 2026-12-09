# othello-ws-bot

Bot Othello (gamevh.net qua bridge game8) tự động:
- **Chủ bàn**: tài khoản chính tạo bàn 6.000 xu ngồi chờ, thắng các guest -> gom xu.
- **Fleet guest**: N nick guest farm Othello ở 300 xu (bot game vào) tới khi hết bot;
  đủ >= 6.000 xu thì vào bàn chủ đứng im (thua) để chuyển xu về chủ.
- **Cứu slot bằng caro** (tắt mặc định — bật bằng `CARO=1`): slot hết bot mà còn
  400–5.999 xu thì chuyển sang caro 400 xu (WS thuần + engine embryo) farm tới 6.000
  rồi mới transfer; hết xu mới đổi nick. Lưu ý caro bot tạo bàn rồi chờ đối thủ
  tối đa 180s, nhiều slot cùng chờ thì dễ trông như "không vào bàn".

> Repo PRIVATE vì chứa tài khoản game và logic farm/transfer.

## Thành phần

```
bot/
  othello_bot.py        # WS client + luật Othello + engine edax; chủ bàn và guest
  run_othello_game8.py  # guest: bridge game8 (Playwright) -> session -> bot
  fleet.py              # giám sát N guest (farm -> transfer -> cứu caro -> đổi nick)
  caro_bot.py           # WS client caro 15x19 (protocol gamvh.user.js) + embryo
  caro_farm.py          # chạy caro tới target (0=transfer, 2=hết xu, 3=kẹt giữ xu, 1=lỗi)
  embryo_carowe.py      # wrapper engine embryo caro6 (GTP)
  embryo-engine/        # binary pbrain-embryo.x86_64 (không commit — copy/symlink)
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

# chủ bàn (mặc định nguyen066, bet 6k) + 15 guest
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
2. Đủ `--transfer-min` (6.000, bằng entrance bàn chủ) -> guest vào bàn 6k của chủ
   (`--join-log` đọc id bàn mới nhất từ log chủ), gửi `SET_CLIENT_MODE` ngồi vào ghế,
   **ván bắt đầu là gửi `SURRENDER` (534) ngay** -> thua tức thì (~1-2s thay vì chờ
   timeout 30s), chủ +5.760/lượt (guest 16k chuyển được 2 lượt).
3. Guest < `--stop-below` (5.000) -> xoá profile + session, bridge nick mới (2000 xu).
4. Chờ đối thủ > `--no-opp` (120s): >= 6.000 -> chuyển xu luôn; hết bot sau khi
   đã chơi -> làm mới bàn giữ nguyên nick; bàn mới vẫn không có bot (2 lần) ->
   **cứu bằng caro 400** (nếu còn >= 400 xu) tới 6.000 rồi transfer; hết xu mới đổi nick.
   Game bots ngừng vào sau số ván cố định (~45–50 ván/tài khoản) nên bàn mới không cứu được.
5. Nhiều guest cùng đủ tiền -> xếp hàng `flock /tmp/transfer.lock`, mỗi lúc 1 con
   vào bàn chủ; chờ quá 2h thì bỏ lượt, farm tiếp (không mất xu).
6. Trước khi ngồi, guest đọc danh sách ghế và xác minh ghế chủ đúng tên
   `--owner-name` (mặc định "Mai Đình Huy") — sai thì không ngồi, không mất xu.
7. Transfer lỗi -> farm tiếp, không mất tiến độ.

Chủ bàn `--recreate`: tạo bàn mới sau mỗi ván; WS bị server ngắt thì tự reconnect.

## Chế độ DIRECT — guest game8 vào thẳng bàn chủ surrender

Workflow `othello-fleet` (input `bet`, mặc định **5 = 1500 xu**):

- **Chủ bàn**: tài khoản gamevh (secret `GAMEVH_USER`/`GAMEVH_PASS`) tạo bàn othello
  mức `bet` rồi ngồi chờ (`othello_bot.py --bet N --recreate`).
- **Guest**: mỗi vòng bridge 1 nick game8 mới (2000 xu) -> vào thẳng bàn chủ
  (`fleet.py --direct --owner-name <user> --transfer-min <entrance> --stop-below <entrance>`)
  -> đứng im, surrender ngay khi ván bắt đầu -> ~1440 xu chảy về chủ -> hết xu thì đổi nick.
- Guest xác minh đúng bàn của chủ (`--owner-name`) trước khi ngồi, tránh mất xu nhầm bàn.

Bỏ `--direct` nếu muốn chế độ farm cũ (farm 300 xu tới 16k rồi transfer).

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
- `--bet` là `betAmtId` Othello: 0=30, 1=60, 2=150, 3=300, 4=600, 5=1500, 6=3000,
  7=6000, 8=15000, 9=30000, 10=60000, 11=150000.
- Caro (`caro_farm.py --bet-id`): 0=20, 1=40, 2=100, 3=200, 4=400, 5=1000, 6=2000.
  Bàn caro 15x19; server tự đặt quân đầu ở tâm, ta đưa vào history với symbol thật
  (0 = O, 1 = X) nên engine hiểu đúng lượt.
- Engine caro: `embryo-engine/pbrain-embryo.x86_64` (42MB, không commit).

## Gift tables — tạo bàn othello từ nick game8 (chạy thủ công)

Workflow: `othello-gift-tables` (chỉ chạy khi bấm dispatch). Mỗi slot: bridge nick
mới từ game8 (2000 xu) -> tạo bàn othello `bet` -> SET_CLIENT_MODE -> có người
vào, match start -> SURRENDER ngay trong handler START_MATCH -> đợi GAMEOVER ->
thoát -> nick mới. Othello lỗi 2 lần liên tiếp -> fallback caro 2000 xu
(`caro_gift.py`). Không cần Edax (engine=None).

Chạy lại bằng token:

```bash
T=<GITHUB_TOKEN>
curl -s -X POST -H "Authorization: token $T" \
  -H "Accept: application/vnd.github+json" \
  https://api.github.com/repos/nguyen05566/othello-ws-bot/actions/workflows/gift-tables.yml/dispatches \
  -d '{"ref":"main","inputs":{"slots":"60","hours":"6","bet":"5","per_shard":"5","caro_shards":"0"}}'
```

Input:
- `slots`   tổng nick luân phiên (mặc định 60)
- `per_shard` slot/runner (5; `slots/per_shard` = số runner song song, tối đa 12)
- `hours`   thời gian chạy (có thể thập phân, vd `0.25`)
- `bet`     betAmtId othello: 3=300, 5=1500, 6=3000, 7=6000 (server KHÔNG có 2000)
- `caro_shards` số runner đầu chạy caro 2000 xu (0 = hết othello)

Dừng: `curl -X POST -H "Authorization: token $T" https://api.github.com/repos/nguyen05566/othello-ws-bot/actions/runs/<run_id>/cancel`

Mức cược othello (probe LIST_BET_AMT): 30/60/150/300/600/1500/3000/6000/15000/30000/60000/150000.
Mức cược caro (BET_LADDER): 20/40/100/200/400/1000/2000.
