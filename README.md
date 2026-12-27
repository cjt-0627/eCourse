# eCourse 自架課務整合

eCourse 將清華大學的 eeclass 和 eLearn 整合到同一個網站，方便查看課程、待辦和成績，預覽教材與繳交作業。你可以用 Docker 在自己的電腦上執行，預設只有這台電腦能連線。

## 在自己的電腦上執行（localhost）

先安裝並啟動 [Docker Desktop](https://www.docker.com/products/docker-desktop/)。Linux 也可以使用 Docker Engine 搭配 Docker Compose。準備好清大校務帳號，**不用下載整份原始碼，也不用另外安裝 Python、PostgreSQL 或瀏覽器擴充功能**。

### 1. 下載設定檔

第一次安裝時，開啟終端機，選擇下列一種方式建立空資料夾並下載兩個檔案。已有安裝資料的人請直接跳到「日常使用」，避免覆寫原本的 `.env`。

**macOS、Linux 或 Windows WSL（Bash / Zsh）**

```bash
mkdir ecourse-local && cd ecourse-local
base=https://raw.githubusercontent.com/cjt-0627/eCourse/main
curl -fsSL "$base/compose.yaml" -o compose.yaml
curl -fsSL "$base/.env.example" -o .env
```

<details>
<summary>Windows PowerShell</summary>

```powershell
New-Item -ItemType Directory -Name ecourse-local -ErrorAction Stop
Set-Location ecourse-local
$base = "https://raw.githubusercontent.com/cjt-0627/eCourse/main"
Invoke-WebRequest -Uri "$base/compose.yaml" -OutFile "compose.yaml"
Invoke-WebRequest -Uri "$base/.env.example" -OutFile ".env"
```

</details>

### 2. 設定資料庫密碼

用文字編輯器開啟 `ecourse-local` 裡的 `.env`，找到下面這一行。

```dotenv
POSTGRES_PASSWORD=replace-with-a-long-random-hex-password
```

把等號右邊全部換成**至少 32 個字元的隨機英文字母與數字**，其他設定保持原樣。可用密碼管理器產生，或在有 OpenSSL 的終端機執行 `openssl rand -hex 32`，複製輸出作為密碼。

這組密碼只供本機資料庫使用，**請勿填入校務密碼**。儲存時保留檔名 `.env`，不要加上 `.txt`。若找不到隱藏檔，可在終端機執行 `nano .env`，或在 Windows 執行 `notepad .env`。

### 3. 啟動 eCourse

在剛才的 `ecourse-local` 資料夾執行以下指令。第一次下載映像檔可能需要幾分鐘。

```sh
docker compose pull
docker compose up -d
docker compose ps
```

### 4. 開啟網站並登入

1. 容器啟動後等約 10–30 秒，在同一台電腦開啟 **[http://localhost:8765](http://localhost:8765)**。
2. 第一次使用請按「開始設定」，完成初始化後再用清大校務帳號登入。若已看到登入畫面，直接登入即可。
3. 等待首次同步完成，到「課程」確認每門課使用 eeclass、eLearn 或不使用線上平台。

### 日常使用

之後開啟終端機時，先回到存放 `compose.yaml` 和 `.env` 的資料夾，再執行對應指令。

| 想做的事 | 指令 |
| --- | --- |
| 停止網站和背景同步 | `docker compose down` |
| 再次啟動 | `docker compose up -d` |
| 查看服務狀態 | `docker compose ps -a` |
| 更新版本 | 先執行 `docker compose pull`，再執行 `docker compose up -d` |

**請保留 `.env` 和整個 `data/` 資料夾。** 停止容器後，資料庫仍在 `data/postgres/`，加密金鑰在 `data/secrets/`。備份或搬家前請先停止服務，一起備份這些檔案，勿公開或提交到 Git。重新啟動時沿用原本的資料庫密碼。

### 打不開 localhost 時

- **找不到設定檔**　確認終端機位於 `ecourse-local` 裡，且 `compose.yaml` 和 `.env` 在同一層。執行 `docker compose config -q` 檢查設定。
- **連不到 Docker**　確認 Docker Desktop 已啟動，執行 `docker compose version` 檢查 Compose 是否可用。
- **網站尚未就緒**　執行 `docker compose ps -a`。若 `postgres`、`web` 或 `worker` 仍在啟動，稍等後重新整理。`migrate` 是一次性工作，顯示 `Exited (0)` 屬於正常情況。若仍無法開啟，執行 `docker compose logs --tail=50 postgres migrate web worker` 查看原因。
- **8765 已被占用**　先停止其他使用這個連接埠的服務，或將 `.env` 中的 `ECOURSE_PORT` 改為 `18765`，同時把 `ECOURSE_BASE_URL` 改為 `http://localhost:18765`。重新執行 `docker compose up -d`，再開啟 [http://localhost:18765](http://localhost:18765)。

## 本機模式（開發與測試，SQLite）

本機模式不需要 Docker，資料存於 SQLite（`.data/ecourse.sqlite3`），主要供開發與自動測試使用，不再是日常使用的資料來源。

以下步驟只適用於已下載原始碼並完成「手動安裝與分開執行」的開發者。若已使用 Docker，請先執行 `docker compose down`，避免占用相同的連接埠。在 macOS Finder 雙擊 `start.command`，或在專案目錄執行以下指令。

```sh
./start.command
```

首次本機啟動會自動建立不可登入的內部 owner，不會在終端要求另一組帳號密碼。網站就緒後會自動在 **Brave** 開啟 **http://localhost:8765**，直接使用校務帳密登入。校務身分驗證成功前不會建立網站 session；密碼只以本機主金鑰加密保存。已初始化時不會覆寫資料或金鑰，並會套用必要 migration。Production 部署仍需管理員在終端明確初始化，避免第一個遠端訪客取得 owner。

`start.command` 使用專案的 `.data` 保存 SQLite，`.secrets` 保存主金鑰與 IPC token。兩個目錄均排除版本控制。關閉網站分頁不停止 worker；終端按 Ctrl+C 會同時停止網站與 worker。電腦關機或休眠時不會執行工作。重複雙擊會重用同一個已啟動的實例，不會再開第二個 worker。

## 同步與使用方式（兩種模式相同）

首次同步會完整建立課程與課務快取，因此可能需要數分鐘。後續每小時先檢查兩平台登入狀態；失效時會使用本機加密保存的帳密嘗試重新登入，再以增量模式並行掃描課程，只重查新增、近期未完成或已繳交但尚未出成績的項目。正常網路下以約 10 秒內完成為目標。校方頁面逾時時會保留上次資料並顯示「部分完成」，不會把逾時誤當成沒有課務。

首次同步後到「課程」頁完成來源設定。系統以正式課號合併 eLearn 與 eeclass 的同一門課；有兩個來源時必須選擇其中一個，之後待辦只採用該來源。待辦可篩選「已繳交／未繳交」；已繳交顯示綠色勾勾及平台提供的成績。

eCourse 不需要安裝瀏覽器擴充功能，舊版擴充功能可直接移除。點選「前往原平台」會在新分頁開啟 eLearn 或 eeclass。如果瀏覽器尚未登入該平台，請依校方提示登入。eCourse 不會將後端的登入 Cookie 傳給瀏覽器。

在「課程 → 教材」點「預覽」，可以在站內翻閱單一 PDF 或查看 PNG、JPEG、GIF、WebP 圖片，並用左右方向鍵切換教材。多檔教材、外部連結和串流影片請下載或前往原平台。若伺服器已安裝 LibreOffice，可在啟動前設定環境變數 `ECOURSE_SOFFICE_PATH` 為 `soffice` 執行檔的絕對路徑，啟用 Word 和 PowerPoint 轉 PDF 預覽。預設關閉轉檔。

在「作業與測驗」開啟作業詳情，可依校方規定填寫文字、附上多個檔案，或兩者一起繳交。按「確認並繳交」後，核對課程、平台、作業內容和檔名再送出。若畫面顯示草稿或無法確認繳交結果，請先到原平台核對，避免重複送出。需要收回或修改作業時，也請到原平台操作。

若提示連接埠被占用，請先關閉舊啟動視窗（Ctrl+C）；另一個資料目錄的測試預覽不會被自動取代。Brave 未安裝時會顯示網址供手動開啟。

## 建議驗收順序

1. 登入，進入「待辦」，新增一筆有明確時間的考試、一筆只有日期的事件。
2. 編輯標題並確認時間仍為台灣時間；測試待辦搜尋。校方項目的綠色勾代表「已繳交」，不使用「我已處理／未處理」分類。
3. 在「設定 → 提醒」修改每日／每週摘要時間並保存；「系統狀態」應顯示背景服務正常。
4. 首頁以校務帳密登入；登入後可在「設定 → 連接」更新帳密並重新連接 eLearn 與 eeclass。校務密碼不會回顯。
5. 若校方要求驗證碼，在同頁補填。挑戰只保留約五分鐘；worker 重啟或期限經過後需重試登入。
6. 只有遠端身分核對成功才會顯示已連接。取得課程後，在課程詳情啟用要同步的來源，再到「設定 → 連接」按「立即同步」。登入成功與資料完整性會分開記錄。

請分別檢查兩個平台。`partial`／尚未驗證不代表沒有課務；平台頁面結構無法辨識時會明確失敗，保留已有資料。

## 外觀

在「設定 → 外觀」選擇淺色、深色或跟隨系統，切換立即生效；同一頁也能將介面切換為繁體中文或 English。外觀偏好儲存在目前瀏覽器，語言偏好則儲存在帳號中，重新啟動後仍會保留。手機版使用浮動玻璃導覽列。

## 在手機安全開啟

注意：`mobile.command` 目前啟動的是本機 SQLite 模式，不會讀取 Docker 裡 PostgreSQL 的資料，也尚未支援 Docker 模式。要用它請先停止 Docker 容器（`docker compose stop web worker`），且會看到另一個獨立資料庫。

不需要購買網域，也不要將 `8765` 對外做 port forwarding。手機模式使用 Tailscale Serve：eCourse 後端仍只監聽 `127.0.0.1`，Tailscale 在私人 tailnet 內提供 HTTPS，未加入同一個 tailnet 的裝置無法連線。

1. 在 Mac 開啟 Tailscale 並登入。
2. 在 iPhone／Android 安裝 Tailscale，登入同一個 tailnet 並開啟連線。
3. 關閉原本執行中的 `start.command` 視窗，改為雙擊 `mobile.command`。
4. 終端會顯示 `https://...ts.net` 私人網址；在手機瀏覽器開啟並以校務帳密登入。

`mobile.command` 只使用 Tailscale **Serve**，不使用會公開至網際網路的 Funnel。第一次使用時，Tailscale 可能要求在管理頁啟用 tailnet HTTPS；完成後重新執行即可。Mac 必須保持開機、網路連線，且 `mobile.command` 持續執行，手機才能存取及持續背景同步。

## 手動安裝與分開執行

需要 Python 3.12 與 uv：

```sh
uv sync --locked
export PLAYWRIGHT_BROWSERS_PATH="$PWD/.cache/ms-playwright"
uv run playwright install chromium
export ECOURSE_DATA_DIR="$PWD/.data"
export ECOURSE_SECRET_DIR="$PWD/.secrets"
uv run ecourse start --browser brave
```

這台機器若沒有全域 uv，可改用 `.venv/bin/uv`，加上 `--cache-dir .cache/uv`。`start` 會完成首次初始化後啟動網站與 worker，網站就緒才開瀏覽器；使用 `--browser none` 可不開瀏覽器。`dev` 僅啟動兩個獨立子程序；也可在兩個終端以相同環境分開執行：

```sh
.venv/bin/ecourse serve --host 127.0.0.1 --port 8765
.venv/bin/ecourse worker
```

網站認證與校方認證是獨立的。登出網站不會停止 worker；解除平台連接會使舊登入工作失效。

## 管理與驗證指令

```sh
.venv/bin/ecourse doctor
.venv/bin/ecourse self-test
.venv/bin/python -m pytest -q
PLAYWRIGHT_BROWSERS_PATH="$PWD/.cache/ms-playwright" .venv/bin/ecourse doctor --browser
.venv/bin/ecourse migrate
```

管理指令請使用與啟動時相同的 `ECOURSE_DATA_DIR`、`ECOURSE_SECRET_DIR`。未設定時 CLI 預設為 `~/.local/share/ecourse` 與 `~/.local/share/ecourse-secrets`，與 `start.command` 的專案目錄預設不同。

本機模式沒有另一組 eCourse 密碼，也沒有公開註冊或重設密碼 API。既有 P0 `init-vault` 只建立金鑰；完整本機初始化請用 `init`。Production 的管理員 bootstrap 保留終端密碼流程；一旦成功切換為校務帳密登入，就不能重新啟用獨立密碼。

## 尚未完成的範圍與目前進度

更新日期：**2026-10-14**。以下依目前程式、測試與已保存的驗收紀錄整理；這次更新沒有重新登入校方平台實測。最近一份真實帳號驗收紀錄是 2026-10-05，因此「功能已寫好」不等於「所有真實使用情況都已確認」。

### 已有功能，但仍需要確認穩定性或完整度

| 項目 | 現在做到哪裡 | 還要確認什麼／對使用的影響 |
| --- | --- | --- |
| 登入過期後自動恢復 | 已有自動重新登入流程，也有模擬登入過期的自動測試；程式重開後恢復原有登入狀態，已用真實帳號測過。 | 還缺校方登入自然過期後的實際驗證，不能保證連續使用多天都不需要介入；必要時仍會要求補填驗證碼。 |
| 長期同步是否漏資料 | 已能讀取兩平台的課程與主要課務；遇到逾時會保留舊資料並顯示「部分完成」。 | 還需長期比對校方網站，確認新增與修改的課務都有更新。「部分完成」不代表沒有作業，重要期限仍需核對原平台。 |
| eeclass 公告全文 | 已有點開公告彈出視窗、讀取其中內文的程式，不再只是讀取公告列表。 | 尚缺足夠的真實驗證，確認不同公告與分頁都能完整讀取；內容缺漏時仍需到 eeclass 查看。 |
| eeclass 測驗結果與作業成績 | 已能讀取測驗列表、作業個人繳交狀態，並有擷取成績的程式。 | 測驗個人結果與已評分作業的真實樣本仍未驗證完整；不能把沒有顯示成績當成尚未評分。 |
| 自動辨識圖片驗證碼 | 已接上本機辨識模型；辨識把握不足或發生錯誤時，會改請你手動輸入。已有模型載入、結果處理及失敗轉人工的自動測試。 | 舊版「OCR 尚未完成」已不準確；目前缺的是足夠真實樣本的正確率驗證，不能保證每次都能自動通過。 |
| 備份與還原 | 已有 `backup`／`restore` 指令，能備份資料庫、檢查備份完整性，並使用原加密金鑰還原到空資料夾。 | 目前需透過終端操作，沒有網站按鈕或自動排程。備份檔不含原主金鑰，需另外保存 `.secrets/master-v1.key`；還原後須重新登入並連接平台。尚缺在另一台實際使用的電腦上完成整套復原的驗收。 |

### 確實還沒完成的功能

| 項目 | 白話說明 | 目前可用的方式 |
| --- | --- | --- |
| 手機／瀏覽器主動通知（Web Push） | 作業快到期時，直接在手機或電腦的通知中心跳出提醒。 | 已有網站內的提醒與摘要，需要打開網站查看；手機能開網站，不代表會收到主動通知。 |
| 像 App 一樣安裝網站（PWA） | 提供正式的網站安裝與獨立開啟體驗。 | 目前以瀏覽器使用為主；此項與手機主動通知是不同功能。 |
| 改用樹莓派長時間運行 | 讓小型電腦持續負責同步，不必一直開著 Mac。 | 目前使用 Mac 運行；關機或休眠時不會同步，手機也無法連到這台 Mac 上的網站。 |
| 更換資料加密金鑰 | 安全更換用來保護已儲存帳密與登入資料的鑰匙，並讓舊資料仍可讀取。 | 目前需保留原金鑰；這不是更改校務密碼，也不能直接刪掉舊金鑰再產生新的。 |

### 目前適合的使用範圍

目前以**單一擁有者、個人使用**為主。Mac 本機啟動與手機私人連線方式都已有程式支援：手機可透過 Tailscale 開啟網站，操作方式見上方「在手機安全開啟」。這和「手機推播尚未完成」並不衝突。

**公開提供給多人使用的部署方式仍未完成驗收**，不能把目前版本視為已準備好開放公開註冊的服務。

若以日常課務使用為優先，接下來應先確認「同步是否完整、登入過期能否恢復」，再完成手機主動通知與實際備份復原演練。驗證碼辨識已存在，不需要再從零開發。

歷次一般功能驗收紀錄見 [`docs/acceptance.md`](docs/acceptance.md)，完整產品與驗收要求見 [`ecourse-server-spec.md`](ecourse-server-spec.md)。部分歷史「未完成」描述早於目前程式，閱讀時請以本頁目前進度為準。
