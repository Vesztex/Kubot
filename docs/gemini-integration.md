# KuBot：Google Gemini 接入與 Railway 設定

更新：2026-12-03（香港時間）。KuBot 使用 Google 原生 REST API，沿用共用模型路由、工具權限、費用預留及控制台。無須新增 Railway 服務或搬走 `/data`。

## 1. Railway 環境變數

在原 KuBot 服務的 Variables 設定金鑰；不要放入 Git、聊天或建置參數。

```dotenv
GEMINI_API_KEY=你的金鑰
GEMINI_API_MODE=cloud
GOOGLE_CLOUD_PROJECT=你的專案ID
GOOGLE_CLOUD_LOCATION=global
GEMINI_CLOUD_EXPRESS=false
```

`GOOGLE_CLOUD_PROJECT` 使用 Google Cloud 的專案 ID，不是「KuBot」顯示名稱。標準 Cloud 模式會呼叫專案／區域端點；只有另行開通的 Express 金鑰才使用 `GEMINI_CLOUD_EXPRESS=true` 的無專案端點。程式不猜測金鑰類型、不自動改平台重試，也不讀取舊 `GEMINI_BASE_URL` 第三方設定。

AI Studio 使用同一個 `GEMINI_API_KEY` 變數。只使用 AI Studio 時，可把 `GEMINI_API_MODE` 設為 `developer`，不需要 Cloud 專案與區域。金鑰須允許對應 API，且該 API、權限、帳戶和配額皆須有效；同一把金鑰有兩項 API 限制，不等於兩邊都已驗證可用。

保留目前 `MODEL_BACKEND`、`MODEL_ID`、原供應商金鑰及所有資料路徑，先部署並測試。全新純 Gemini 部署才設定：

```dotenv
MODEL_BACKEND=gemini
MODEL_ID=gemini::cloud/gemini-3.8-flash
EVALUATOR_MODEL_ID=gemini::cloud/gemini-3.5-flash-lite
EMBEDDING_MODEL_ID=gemini::cloud/gemini-embedding-001
```

AI Studio 將上述模型 ID 中的 `cloud/` 換成 `developer/`。既有部署由控制台逐角色選擇；保存於資料庫的設定優先於部署預設。

## 2. 控制台

1. 進入「設定 → 模型與用量」。配置金鑰並重新部署後，「Google Gemini」會成為可用供應商。
2. 開啟任一角色的模型選單，供應商選「Google Gemini」，API 模式篩選選「Google Cloud」或「AI Studio」。
3. 先按「測試連線」。測試會呼叫所選模型並計入應用預算，不會使用 OFM 後備掩蓋失敗。
4. 選好各角色後按「套用變更」。主要聊天、理解、決策、經驗整理、視覺可分別選平台；記憶搜尋亦可獨立選擇。
5. 「Discord 與頻道」沿用同一個模型選擇器，可為個別頻道選 Gemini。

模型識別碼包含 API 模式，例如 `gemini::cloud/gemini-3.8-flash`。切換預設供應商時，原有裸模型選擇會先綁定原供應商；已明確指定的模型不會被換平台。既有頻道與向量資料不刪除。換用 Gemini embedding 會使用獨立索引命名空間，不混合不同 API 模式的向量；原 OpenRouter 索引保留。

## 3. 模型目錄與費用

初始目錄包含 `gemini-3.8-flash`、`gemini-3.5-flash-lite`、`gemini-4-hydrogen` 及 `gemini-embedding-001`，兩個 API 模式各自提供選項。這是依 Google 文件及已核對牌價建立的版本化目錄，並非帳戶可用模型的即時查詢；每個帳戶仍需測試存取權。未知模型不猜測能力或價格。

牌價來源：

- Google Cloud：https://cloud.google.com/model-garden/pricing
- AI Studio：https://aistudio.google.com/docs/pricing

核對日期為 2026-12-03。3.8 Flash 的 2026 年底限時價格會在 2027-01-01 自動切換至已公布標準價格；Cloud 非 global 區域採對應區域係數。未啟用 Google 內建搜尋、顯式快取儲存、音訊生成、批次或優先處理服務。

每次推理先按保守輸入量與最大輸出預留費用；圖片沿用共用管理層的完整輸入上限預留。成功後以 Google 回傳輸入、回答及思考 tokens 計算牌價估算；隱式快取命中仍按完整輸入牌價保守計算。沒有用量時，聊天費用保留為待核對，embedding 則按保守預留金額估算。估算會在控制台標明，不代表 Google 實際帳單、免費配額或抵免額餘額。

Google Cloud／AI Studio 的費用不可用 OpenRouter 的 generation API 核對；未知費用沿用共用手動核對入口。逾時、取消或網絡中斷保留預留額度，不當成免費。應用每日預算不是 Google 帳戶的硬性收費上限。

## 4. 工具、錯誤與回退

工具仍經 KuBot registry、權限及最大回合控制。Gemini 的原生模型回合與 `thoughtSignature` 僅保留在該次工具歷史；不可跨模型／API 模式重用，也不送給其他供應商。Google 思考文字不作為可見回答。

401／403 檢查金鑰限制、API 啟用與權限；429 檢查配額；Cloud 缺少專案 ID 時控制台會顯示 `GEMINI_CONFIG`。重試不會偷偷改用另一個付費平台；既有明確設定的 OFM 免費後備仍按原規則運作。

回退時在控制台把角色選回原模型即可，保留 `/data` 和原供應商金鑰。停用 Gemini 可移除 `GEMINI_API_KEY` 並重新部署；先把仍指向 Gemini 的角色和頻道改回可用供應商。
