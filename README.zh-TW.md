<div align="center">

# KuBot

**專為熟人 Discord 小群打造的極簡可自架 AI 群友 —— 內建「群聊節奏引擎」（會接話、會按表情、更懂何時保持沉默）、單一 SQLite 三層記憶與 3 頁 React Web Console。**

[English](README.md) · [繁體中文](README.zh-TW.md) · [產品概覽網站](https://vesztex.github.io/Kubot/zh-tw/) · [llms.txt](https://vesztex.github.io/Kubot/llms.txt)

![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![React](https://img.shields.io/badge/Console-React%2019%20%2B%20Vite-61DAFB?logo=react&logoColor=black)
![License](https://img.shields.io/badge/License-MIT-22c55e)

</div>

---

**KuBot** 是專注核心體驗的開源 Discord AI 群友，不搞冗餘功能、只需單一 SQLite 檔案（`memory.sqlite3`）即可運行。核心**群聊節奏引擎（Group-Chat Pacing Engine）**會透過 Rolling Buffer、自適應 Debounce 與 Reply 引用鏈等待自然停頓，由 Fail-Closed Evaluator 決定 `reply`、`react`、`ask_clarify` 或保持 `silent`，並內建 **Shadow Mode** 安全預演與頻率護欄；同時具備三層長期記憶＋語意向量檢索、圖片／PDF／網頁閱讀、Tavily 網頁搜尋、OpenRouter（任何 OpenAI 相容 API）＋原生 Google Gemini 雙後端，以及極簡 3 頁 React Web Console。

---

## React Web Console 實機介面

以下截圖皆於純合成假資料示範環境擷取（無任何真實群組紀錄）。群主可在瀏覽器即時觀測評估決策、編修三層記憶卡片，並動態調整模型、節奏與人設，無需重啟容器。

| 總覽與即時評估串流 (`/`) | 三層記憶庫 (`/memory`) | 模型、節奏與人設設定 (`/settings`) |
| :---: | :---: | :---: |
| ![KuBot Web Console Overview 總覽畫面：顯示 Discord 連線狀態、發言／表情／靜默統計與即時開關](site/assets/console-overview.png) | ![KuBot 三層記憶庫頁面：展示成員卡片、關係連結、待確認佇列與 48 小時頻道摘要分頁](site/assets/console-memory.png) | ![KuBot 設定頁面：展示分角色模型設定、群聊節奏控制器、自主頻道與人設預設切換](site/assets/console-settings.png) |

---

## 與常見 Discord AI Bot 的差異

| 功能面向 | KuBot | 傳統 `@mention` Bot | 每句都回的聊天 Bot |
| :--- | :--- | :--- | :--- |
| **群聊插話節奏** | Rolling Buffer ＋ Debounce ＋ Fail-Closed Evaluator（`reply` / `react` / `silent`） | 無自主參與，必須 `@mention` 或用指令 | 定時或逐句搶話，極易洗版冷場 |
| **上線前安全預演** | 內建 **Shadow Mode**，記錄草稿與理由但不實際發送至 Discord | 不適用 | 只能直接發到頻道試錯 |
| **多人語境與圖片歸因** | 完整保留 Discord Reply 引用關係與 `image:N` 原作者標記 | 常把對話壓扁混雜 | 容易搞錯誰發的圖 |
| **長期記憶系統** | **單一 `memory.sqlite3` 三層架構**（滑動窗口＋48h 摘要＋結構化卡片與向量檢索） | 無狀態或硬塞原始紀錄 | 缺乏整理與手動覆核介面 |
| **模型供應商** | OpenRouter（任何 OpenAI 相容端點）＋ 原生 Google Gemini（Cloud & AI Studio） | 多數綁死單一供應商 | 耦合繁重 |
| **架構簡潔與部署門檻** | 精簡核心、單一 SQLite 檔案、輕量 Dockerfile（UID `10001`） | 框架龐大 | 多資料庫、相依套件繁雜 |

---

## 核心特色

- **群聊節奏引擎（會插話，更懂得保持安靜）**
  - **Rolling Buffer ＋ 自適應 Debounce**：等對話自然停頓再評估（預設 `5s`、接續 `2s`、最長等待 `15s`），不打斷群友講話。
  - **Fail-Closed Evaluator ＋ Shadow Mode**：先判斷 `reply`、`react`、`ask_clarify` 或 `silent`；逾時或異常時安全收斂為 `silent`，可開 Shadow Mode 先觀測再放行。
  - **頻率護欄與提及防洗版**：頻道／全域冷卻控制與短時間重複提及去重。
- **單一 SQLite 三層記憶架構（`memory.sqlite3` ＋ 向量檢索）**
  - **第一層（短期滑動窗口）**：保存最近對話（預設 50 條／2 小時）與 Reply 引用關係、圖片歸因。
  - **第二層（中期頻道摘要）**：定期整理過去 48 小時頻道片段（`channel_episodes`），可在 `/memory` 查看或刪除。
  - **第三層（長期記憶卡片）**：量＋時間雙觸發（累積 80 條且距上次滿 4 小時）自動整理成員特徵、關係、Meme 與事件卡片，並以向量相似度檢索＋手動編修。
- **多模態讀取與輕量工具調用**
  - 支援 Discord 圖片、PDF／文字附件、程式碼片段、伺服器自訂 Emoji 與 Sticker，以及安全的公開網頁正文解析（`link_unfurl`）。
  - 可選語意工具：`web_search`（Tavily）、`web_read` 與 `find_member`。
- **OpenRouter / OpenAI 相容 ＋ 原生 Google Gemini 雙後端**
  - 可分別指定 `MAIN_MODEL`、`EVALUATOR_MODEL`、`CONSOLIDATION_MODEL` 與 `EMBEDDING_MODEL`，並內建 HTTP `429`/`503` 指數重試。
- **極簡 3 頁 React 19 Web Console**
  - 包含 **Overview**、**Memory**、**Settings**（另加 `/login` 密碼驗證），採用 TypeScript、Tailwind CSS v4 與即時 SSE 事件串流。

---

## 系統架構

```mermaid
flowchart TD
    Discord["Discord Gateway（訊息／回覆／圖片／PDF）"] --> Buffer["Rolling Buffer 與自適應 Debounce"]
    Buffer --> Eval["Fail-Closed Evaluator（reply / react / silent）"]
    Eval --> Reply["主回覆生成與頻率護欄"]
    Reply --> Tools["可選語意工具（web_search / web_read / find_member）"]
    Buffer --> Store["單一 SQLite（memory.sqlite3）"]
    Store --> Consolidator["三層記憶整理器（48h 摘要＋長期卡片）"]
    Consolidator --> Vector["向量相似檢索"]
    Vector --> Reply
    Console["React 19 Web Console（3 頁）＋ FastAPI"] <--> Config["RuntimeConfig / 記憶庫 / 即時 SSE 串流"]
```

---

## 技術規格總覽

| 項目 | 規格 |
| :--- | :--- |
| **後端核心** | Python `3.12+`、`discord.py`、`FastAPI`、`aiohttp`、單一 SQLite（`memory.sqlite3`） |
| **Web Console** | React 19、TypeScript、Vite 8、Tailwind CSS v4、SSE 即時串流（3 頁 ＋ `/login`） |
| **模型後端** | OpenRouter / OpenAI 相容端點 ＋ 原生 Google Gemini（Cloud Vertex AI 與 AI Studio 雙模式） |
| **人設範本** | `PERSONA_PRESET=en`（英文社群）與 `PERSONA_PRESET=zh-hk`（香港廣東話）＋ Console 即時修改 |
| **容器部署** | 多階段 `Dockerfile`（Stage 1 自動建置 Console）、非 root UID `10001`、`/data` 掛載、支援 Railway |
| **測試覆蓋** | 286 個後端 `pytest` ＋ 20 個前端 Node 測試（`oxlint` 0 errors、`vite build` 通過） |
| **開源授權** | MIT License |

---

## 專案結構

```text
Kubot/
├── kubot/                  # Bot 主程式、設定、LLM 與 Gemini 客戶端、三層記憶整理與多媒體解析
├── evaluator/              # 滑動緩衝區、自適應 Debounce、Fail-Closed 評估器與頻率限制
├── memory/                 # 單一 SQLite Schema、向量檢索、長期記憶讀寫器
├── persona/                # 人設預設 (en / zh-hk)、範本 templates/、邊界與發言控制器
├── tools/                  # 工具註冊表與執行迴圈（web_search / web_read / members）
├── console/                # FastAPI 控制台後端 ＋ 3 頁 React 19 / Vite 前端 (console/web/)
├── site/                   # 靜態 GitHub Pages 網站、llms.txt、llms-full.txt、JSON-LD 與展示截圖
├── docs/                   # Google Gemini 接入指南
├── tests/                  # 核心模組單元與整合測試
├── preflight.py            # 上線前環境設定驗證腳本
├── Dockerfile              # 多階段 Console 建置 ＋ 輕量 Python 3.12 容器
├── docker-compose.yml      # 單指令 Docker Compose 部署與 /data 持久化掛載
├── CHANGELOG.md            # 版本更新紀錄（v0.1.0 起）
└── .env.example            # 環境變數設定範本
```

---

## 快速開始

### 1. Discord Developer Portal 設定

1. 於 [Discord Developer Portal](https://discord.com/developers/applications) 建立 Application 與 Bot。
2. 開啟 **Privileged Gateway Intents → Message Content Intent**。
3. 使用 OAuth2 連結將 Bot 邀請至你的伺服器。

### 2. 本機安裝與啟動

環境需求：**Python 3.12+**（若要在本地開啟 Web Console，需 **Node.js 24+**）。

**Windows PowerShell：**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.lock
Copy-Item .env.example .env
```

**Linux / macOS：**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.lock
cp .env.example .env
```

編輯 `.env` 填入 `DISCORD_BOT_TOKEN`、`ALLOWED_GUILD_IDS`、`ALLOWED_USER_IDS` 與模型金鑰（可設 `PERSONA_PRESET=zh-hk` 啟用香港廣東話人設或 `en` 使用英文社群人設）。若要在本地打開 Console，先建置一次前端資產：

```bash
npm --prefix console/web ci
npm --prefix console/web run build
```

驗證設定並啟動：

```bash
python preflight.py
python -m kubot
```

開啟 `http://127.0.0.1:8080` 以 `CONSOLE_PASSWORD` 登入即可。

---

## Docker / Railway 部署

[Dockerfile](Dockerfile) 會自動於第一階段編譯 React Console，第二階段僅安裝鎖定 Python 依賴與 `libmagic1`，並以非 root UID `10001` 啟動 `python -m kubot`：

**Docker Compose（自託管推薦）：**

```bash
cp .env.example .env   # 填入 DISCORD_BOT_TOKEN、ALLOWED_GUILD_IDS、ALLOWED_USER_IDS、模型金鑰與 CONSOLE_PASSWORD
docker compose up -d --build
```

[docker-compose.yml](docker-compose.yml) 會自動建立並掛載 `kubot_data` 持久化磁碟至 `/data`，且預設僅將 Web Console 綁定於本機 `127.0.0.1:8080`。

**Railway 部署：**

1. 於 Railway 直接以本 Repo 部署（[railway.json](railway.json) 已指定 `Dockerfile`）。
2. 掛載持久化 Volume 至 `/data`（保存 `memory.sqlite3` 與 `kubot_config.json`）。
3. 設定 `CONSOLE_ENABLED=true` 與 `CONSOLE_PASSWORD`（容器預設綁定 `0.0.0.0`）。

---

## 常見問題（FAQ）

### KuBot 跟一般要 `@mention` 才回話的 Discord AI Bot 有什麼不同？
一般 Bot 只會被動等點名或每句搶話。KuBot 會等對話自然停頓，完整保留 Reply 引用鏈與圖片原作者（`image:N`），由 Fail-Closed Evaluator 選擇 `reply`、`react`、`ask_clarify` 或保持 `silent`，並設有冷卻時間護欄。

### Shadow Mode（模擬模式）如何避免 Bot 亂插話？
開啟 Shadow Mode 後，系統照常運作 Evaluator 評估流程並把「原本打算怎麼回、理由是什麼」寫入 Console 的即時動態串流，但不會真正發出自主訊息到 Discord，讓你確認語氣與時機合適後再放行。

### 單一 `memory.sqlite3` 怎樣做到三層記憶？
所有對話與記憶統一存放在一個 `memory.sqlite3` 資料庫：第一層保持近期上下文窗口（50 條／2 小時）；第二層整理 48 小時頻道摘要（可在 Console `/memory` 查看或刪除）；第三層採量＋時間雙觸發（80 條＋4 小時）整理成員、關係、Meme 與事件卡片並做向量檢索。

### 支援哪些模型與人設設定？
原生支援 **OpenRouter**（及任何 OpenAI 相容端點）與 **Google Gemini**（Cloud Vertex AI 與 AI Studio 雙模式，見 [docs/gemini-integration.md](docs/gemini-integration.md)）。人設可設 `PERSONA_PRESET=zh-hk` 或 `en`，並於 Console 即時修改無需重啟。

---

## 測試與驗證

```bash
python -m pytest -q
python -m ruff check kubot memory evaluator persona tools console preflight.py --select E9,F63,F7,F82
npm --prefix console/web test
npm --prefix console/web run lint
npm --prefix console/web run build
```

## 相關文件與授權

- [產品概覽靜態頁](https://vesztex.github.io/Kubot/zh-tw/) · [llms.txt](https://vesztex.github.io/Kubot/llms.txt) · [llms-full.txt](https://vesztex.github.io/Kubot/llms-full.txt)
- [Google Gemini 接入說明](docs/gemini-integration.md) · [版本紀錄 (CHANGELOG)](CHANGELOG.md)
- [安全規範](SECURITY.md) · [貢獻指南](CONTRIBUTING.md) · [MIT License](LICENSE)
