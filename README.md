# 桌面 AI 助手 (Desktop AI Assistant)

以 **Python 3.13 + PyQt6 + Google Gemini** 打造的桌面小精靈助手，整合基礎本機桌面操作、AI Agent 多步驟任務排程、Yahoo Finance 技術指標觀察、6 頻道 Google News RSS 新聞聚合與每日行程管理。

## 實際支援功能與明確邊界

本專案力求實事求是，以下列出各項功能的實際能力與限制：

### 1. 桌面精靈與介面（`ui/`）
- **常駐桌面精靈**：PyQt6 透明懸浮視窗，內建 5 種預設外觀（預設立繪／小貓／兔兔／小雞／幽靈，可右鍵自訂圖片）與滑鼠互動狀態機。
- **4 分頁主視窗**：`AI 夥伴對話`、`自選股市`、`每日行程`、`每日新聞`（含浮動新聞跑馬燈，雙擊可開啟原文網址）。

### 2. AI Agent 與基礎本機操作（`agent/`、`core/`、`skills/os_*.py`）
- **基礎本機操作（僅支援以下 4 項）**：
  1. 開啟記事本（Notepad）
  2. 開啟計算機（Calc）
  3. 開啟瀏覽器並前往指定網址（僅允許 `http://` / `https://`）
  4. 分類整理指定資料夾（依副檔名或年月搬移，強制先 Dry-Run 預覽確認、預設略過 `.lnk` 捷徑與隱藏／系統檔，並將搬移紀錄寫入 `logs/organize_history.json` 以支援**跨重啟復原**）
- **工作階段記憶（僅存記憶體，關閉程式即清除）**：
  - `LRUCache`（快取 64 筆）、`CircularChatQueue`（近期 10 輪對話）、`InvertedIndex`（中英 2-gram 對話檢索）皆為**執行期間記憶體結構**，關閉程式後不會留存對話紀錄。
  - 會持久寫入本機磁碟的僅有：`logs/organize_history.json`（檔案整理復原紀錄）與 `logs/user_preferences.json`（自選股、自訂行程、Google 日曆網址與小助理圖片路徑）。
- **多步驟排程與復原**：透過 Kahn's Algorithm（`DAGPlanner`）檢查循環相依並排序執行；`CommandInvoker` 採依賴反轉（DIP，由 `main.py` 注入工廠與預載紀錄），提供檔案整理、自選股、行程三類操作的雙堆疊 Undo / Redo。
- **AI 與離線降級**：優先呼叫 Google Gemini 免費模型（自動輪替冷卻）；未設定 API Key 時退回 `OfflinePlanner` 規則比對（可執行固定指令與 `ast` 白名單安全計算）。

### 3. 股市指標、Google News RSS 與每日行程（`analytics/`、`skills/skill_*.py`）
- **自選股市指標（Yahoo Finance，僅供學習參考、非投資建議）**：
  - 呼叫 Yahoo Finance Chart API 取得近 60 日歷史收盤價，計算 MA5/MA20 滑動均線、20 日高低區間與 60 日最大回撤。
  - **零模擬假數據**：輸入不存在的代號（例如 `NOTAREALSTOCK`）或斷網時，會直接明確提示「查無代號／連線失敗」，**絕不以亂數偽造股價或投資建議**。
- **新聞聚合（6 頻道 Google News RSS）**：
  - 平行讀取 6 個 Google News RSS 頻道（頭條／台灣／財經／科技／國際／生活），以倒排索引＋2-gram Jaccard 去除相似重複標題、統計高頻詞並以 TF-IDF 排序。
  - **零假新聞**：斷網或 RSS 抓取失敗時直接回傳空清單並明確提示，不顯示寫死的假標題。
- **每日行程與 Google 日曆連動**：
  - 以 Min-Heap + 拓撲相依安排彈性任務並保留固定自選時段與午休；支援一鍵開啟 Google 日曆新增頁、匯出 `.ics`、透過 iCal 私密網址背景非同步同步今日活動，以及每日 09:00 早安行程詢問。

### 4. 演算法實作定位說明
- **日常執行直接使用**：DAG 拓撲排序、Min-Heap 區間排程、LRU / 環狀佇列 / 倒排索引、滑動視窗均線、最大回撤 DP、RSS 倒排索引去重與 TF-IDF。
- **課程對照／高頻查詢元件**：針對單次 60 天股價查詢，[stock_analyzer.py](analytics/stock_analyzer.py) 直接使用 Python 內建 `min()`/`max()`；`MinMaxSegmentTree` 保留於同模組中，供高頻多次歷史區間查詢與 `benchmark.py`（$N \ge 2{,}000$ 規模複雜度實驗）使用。

## 專案結構

```text
.
├── main.py                  # Composition Root 入口（組裝 DI 工廠、排程器與 UI）
├── core/                    # 基底技能介面 (BaseSkill) 與跨執行緒訊號橋 (SignalBridge)
├── agent/                   # AI Agent 控制器、DAG 規劃、離線規則、記憶體索引與執行器
├── analytics/               # Yahoo 股市指標、6 頻道 RSS 新聞、行程最佳化、Google 日曆與排程
├── skills/                  # 自動載入的 7 個外掛技能（開 3 種程式、整理資料夾、股市、行程、RSS、日曆）
├── ui/                      # PyQt6 主視窗、桌面精靈、狀態機、跑馬燈與對話框
├── assets/                  # 預設小助理透明立繪素材
├── test_algorithms.py       # 演算法邊界條件、無假資料保護與 DIP 架構自動化測試
├── benchmark.py             # 不同規模 N 的演算法效能實測與折線圖產生器
├── benchmark_results.png    # 6 合 1 演算法複雜度實測折線圖（由 benchmark.py 產出）
├── .env.example             # 環境變數設定範本
├── pyproject.toml           # 專案與 Ruff 靜態檢查設定
└── requirements.txt         # Python 套件相依清單
```

## 環境需求

- **Windows 10 / 11**
- **Python 3.13+**（建議使用虛擬環境 `.venv`）
- **Google AI Studio API Key**（未設定時仍可使用離線規則模式）

## 安裝與啟動步驟

### 1. 下載專案並建立虛擬環境

```powershell
git clone <你的_REPO_網址>
cd <專案資料夾>

py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 2. 設定環境變數（API Key）

將 `.env.example` 複製為 `.env`，並填入你自己的 `GEMINI_API_KEY`：

```powershell
Copy-Item .env.example .env
```

編輯 `.env`：

```env
GEMINI_API_KEY=你的_Gemini_API_Key
```

> **注意**：`.env` 與 `logs/` 皆已加入 `.gitignore`，請勿將個人金鑰或本地記錄提交到 Git。

### 3. 啟動程式

```powershell
.\.venv\Scripts\python.exe main.py
```

## 演算法自動化測試與效能實測

不需安裝額外套件，使用專案既有虛擬環境即可直接執行：

```powershell
# 執行演算法邊界測試、零假資料驗證與 DIP 架構審計
.\.venv\Scripts\python.exe test_algorithms.py

# 執行不同規模 N 的效能實測，印出 Markdown 數據表並產生 benchmark_results.png 折線圖
.\.venv\Scripts\python.exe benchmark.py
```
