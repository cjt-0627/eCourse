# eCourse Demo

此 Compose 專案名稱為 ecourse-demo。與自用版分開使用 PostgreSQL、金鑰、教材暫存及 worker。首次連接會同步，之後由使用者手動觸發。worker 保留處理登入、驗證碼到期、工作佇列和健康回報的能力，停用週期同步與自動重試。

## 初始化

在 demo 目錄複製 .env.example 成 .env，限制權限為 600。POSTGRES_PASSWORD 使用獨立的 URL 安全隨機值，可用 openssl rand -hex 32 產生。DEMO_DOMAIN 只填公開主機名。TAILNET_HOST 填主機的完整 ts.net 名稱。以下命令從 demo 目錄執行。

```sh
mkdir -p -m 700 admin-socket
docker compose build web
docker compose up -d
sudo tailscale serve --bg --https=9443 "unix:$PWD/admin-socket/admin.sock"
```

後台網址為 https://TAILNET_HOST:9443/admin。使用 VPN 連線後，仍須以獨立的管理員 Passkey 登入。後台由私有 Unix socket 提供，請勿將它交給公開代理。後台顯示遮罩帳號與使用情況，可撤銷全部登入或輸入個別編號永久刪除帳號。刪除只作用於 Demo 資料，使用者仍可重新註冊。

## 建立管理員

在主機的 demo 目錄執行 `docker compose exec -T web python -m ecourse.web.admin_passkeys admin` 產生首次註冊連結。這個連結等同管理員邀請，請勿分享或寫入公開日誌。30 分鐘內可用一次，重新產生同名邀請會立即取代舊邀請。以支援 WebAuthn 的新版瀏覽器開啟，按「建立 Passkey」在裝置確認。註冊完成後平時使用 /admin/login 登入，沒有密碼登入或 Tailscale 身分自動授權。管理員登入一小時到期，重啟 Web 會全部登出。

每個管理員名稱對應一把 Passkey，公鑰保留在獨立的 admin-data volume。登入後可在「管理員帳號」建立其他管理員的邀請或撤銷權限。所有管理員權限相同。若遺失唯一裝置，可由主機管理者以新的管理員名稱執行上方指令，登入後撤銷舊帳號。Passkey 綁定私人後台主機名，變更主機名需重新註冊。

## 對外開放

選擇一種 HTTPS 入口。沒有公開設定時，Web 只監聽主機回環位址的 8876。

- 直接以 Caddy 提供 HTTPS 時，將 DNS 設為此機器的對外位址，PUBLIC_BIND_IP 設為接收對外流量的主機介面 IPv4，確認 TCP 80 與 443 轉送到該介面。執行 `docker compose --profile public up -d`。不得使用 Tailscale IP，避免佔用既有服務。
- 使用既有本機反向代理時，轉送到 http://127.0.0.1:8876，保留 Host，強制覆寫 X-Demo-IP 為可信的用戶端 IP，限制請求大小 2 MB。不要直接公開 8876。

修改 .env 後重新執行相同的 up 命令。檢查 /health/ready，公開 /admin 應回傳 404。結束展示時執行 `docker compose --profile public down` 及 `sudo tailscale serve --https=9443 off`。停止不會清除資料，請先在後台處理需要刪除的使用者。

## 限制

單一 Web 行程使用滑動視窗限流，重啟會重設。一般流量每 IP 每分鐘 600 次、全站每分鐘 3,000 次，健康檢查除外。登入每 5 分鐘每個帳號 8 次、每 IP 60 次、全站 90 次。每位使用者每分鐘最多寫入 90 次、同步與重連合計 3 次、預覽 24 次、下載打包與作業繳交合計 6 次。超限回傳 HTTP 429 與 Retry-After。請勿直接擴展 Web 副本，下載工作與限流計數都在記憶體中。

參加者使用校務帳密，伺服器會加密保留登入資料。公開前需告知參加者並依校方規定處理資料。展示版不提供更換校務帳號。教材預覽和作業繳交可直接在站內操作，不需瀏覽器擴充功能。


## 校方請求共用額度

同一台 Docker 主機的兩套 Compose 預設共用專案根目錄下的 data/school-budget。若從不同目錄部署，將兩邊的 ECOURSE_RATE_DIR 設成同一個本機絕對路徑。確認 web 和 worker 都掛載該路徑至 /school-budget，而且使用含限流程式的映像。該目錄只有 SQLite 計時狀態，不存放使用者身分或登入資訊。限單機本機磁碟使用，不能用不同主機各自的檔案來實現全域限流。

HTTPX 每次送出請求及 Playwright 攔截到的校方請求共用兩層額度。總量平均每秒 16 次，最多累積 20 次突發額度。文件、API 等動態請求同時受平均每秒 5 次、突發 5 次的額度限制。這是應用程式初始值，非校方公布的配額。Playwright 的自動重新導向後續跳轉不一定逐跳經過路由攔截，因此這是應用層節流，沒有逐封包保證。

額度用完時先等候，最長約 14 秒，頁面本身可能較早逾時。收到校方 HTTP 429 時，兩套環境會依 Retry-After 暫停新請求，缺少有效值時暫停 60 秒。暫停期間不重送，校方操作可能暫時無法使用。繳交狀態不明時，先向校方確認再決定是否重試。可在 web 和 worker 日誌中查找「School」確認冷卻及儲存錯誤。

公開反向代理只信任 Cloudflare 公布的來源網段，定期對照 https://www.cloudflare.com/ips/ 更新 Caddyfile。其他來源使用直接連線 IP。學校 NAT 仍可能使多人共用同一 IP 額度。
