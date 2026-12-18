# 桌面 AI 智慧助手 (Desktop AI Assistant)

以 **Python 3.13 + PyQt6 + Google Gemini** 打造的常駐桌面 AI 智慧助手，結合動畫桌面精靈、AI Agent 多步驟 DAG 任務排程、台/美股技術指標分析、大數據每日新聞跑馬燈與 Google 日曆連動行程管理。

## 主要功能

- **動畫桌面精靈（UI / 組員 A）**
  - 常駐桌面的透明懸浮助理（預設高解析度立繪，右鍵可切換多種型態或自訂圖片），搭配滑鼠互動與對話氣泡。
  - 互動式浮動新聞跑馬燈，支援完整閱讀與點擊開啟新聞原文。
  - 4 分頁主視窗：`AI 夥伴對話`、`自選股市`、`每日行程`、`每日新聞`。
- **AI Agent 與技能引擎（Agent / 組員 B）**
  - 雙軌路由：日常聊天直接由 Gemini 回覆，工具型指令交由 DAG 規劃器自動拆解多步驟執行；找不到工具時自動交接給 AI 回應。
  - 內建多模型自動降級輪替、冷卻機制與離線規則引擎備援。
  - 支援自動掃描載入 `skills/` 下所有外掛技能，並提供 `Undo`（復原檔案整理 / 自選股 / 行程異動）與 `Redo`（重做或重新執行上一條指令）。
- **股市、大數據新聞與智慧排程（Analytics / 組員 C）**
  - 自選股市管理（支援動態新增/移除股票並計算均線與趨勢簡報）。
  - 大數據每日新聞抓取與整理播報。
  - Min-Heap 每日行程排程器，支援自選開始時間、修改時間與移除任務。
  - Google 日曆連動（一鍵新增活動、`.ics` 匯出、iCal 私密網址同步今日行程）與每日 **09:00 早安行程詢問**。

## 專案結構

```text
.
├── main.py                  # 程式進入點（背景預熱排程器與 AI 引擎）
├── core/                    # 基底技能介面 (BaseSkill) 與跨執行緒訊號橋 (SignalBridge)
├── agent/                   # AI Agent 控制器、DAG 規劃、離線備援、LRU 記憶與執行器
├── analytics/               # 股市分析、大數據新聞、行程最佳化、Google 日曆與每日排程
├── skills/                  # 自動載入的 7 個技能模組（開程式、整理檔案、股市、行程、新聞、日曆）
├── ui/                      # PyQt6 主視窗、桌面精靈、狀態機、跑馬燈與對話框
├── assets/                  # 預設小助理透明立繪素材
├── test_algorithms.py       # 7 大演算法與 DIP 架構自動化單元測試（unittest）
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

啟動後桌面右下角／畫面中會立即出現小助理精靈，點擊即可打開主視窗開始使用；右鍵點擊精靈可切換外觀、手動觸發每日簡報或測試早安行程詢問。

## 演算法自動化測試與效能實測

不需安裝額外套件，使用專案既有虛擬環境即可直接執行：

```powershell
# 執行 25 項核心演算法邊界測試與 DIP 架構審計
.\.venv\Scripts\python.exe test_algorithms.py

# 執行不同規模 N 的效能實測，印出 Markdown 數據表並產生 benchmark_results.png 折線圖
.\.venv\Scripts\python.exe benchmark.py
```
