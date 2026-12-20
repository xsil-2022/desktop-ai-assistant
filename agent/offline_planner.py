import ast
import math
import operator
import os
import random
import re
import sys
from collections.abc import Callable
from datetime import datetime
from typing import Any, ClassVar
from urllib.parse import quote_plus

from agent.invoker import CommandInvoker
from agent.memory import MemoryManager
from agent.registry import SkillRegistry


class OfflinePlanner:
    """無 API Key 或離線時的強化版本地規則對答與任務規劃引擎"""

    BRIEFING_KEYWORDS = (
        "股票",
        "股市",
        "台股",
        "美股",
        "台積電",
        "聯發科",
        "鴻海",
        "輝達",
        "nvda",
        "aapl",
        "tsla",
        "2330",
        "2454",
        "均線",
        "行程",
        "排程",
        "待辦",
        "簡報",
    )

    FULL_BRIEFING_KEYWORDS = (
        "每日簡報",
        "今日簡報",
        "完整簡報",
        "晨間簡報",
        "定時簡報",
        "每日情報",
    )

    STOCK_KEYWORD_MAP: tuple[tuple[tuple[str, ...], str, str], ...] = (
        (("台積電", "2330"), "2330.TW", "台積電"),
        (("聯發科", "2454"), "2454.TW", "聯發科"),
        (("鴻海", "2317"), "2317.TW", "鴻海"),
        (("台達電", "2308"), "2308.TW", "台達電"),
        (("0050",), "0050.TW", "元大台灣50"),
        (("輝達", "nvidia", "nvda"), "NVDA", "NVIDIA"),
        (("蘋果", "apple", "aapl"), "AAPL", "Apple"),
        (("特斯拉", "tesla", "tsla"), "TSLA", "Tesla"),
        (("微軟", "microsoft", "msft"), "MSFT", "Microsoft"),
    )

    MEMORY_QUERY_FILLERS = (
        "幫我",
        "請",
        "找一下",
        "查一下",
        "搜尋",
        "查詢",
        "記憶",
        "歷史紀錄",
        "紀錄",
        "之前",
        "剛剛",
        "剛才",
        "的",
    )

    WEEKDAY_ZH = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")

    JOKES = (
        "為什麼程式設計師總是搞混萬聖節跟聖誕節？因為 Oct 31 == Dec 25！🎃🎄",
        "這世上只有 10 種人：懂二進位的，和不懂二進位的。",
        "為什麼圖論演算法最討厭迷路？因為它最怕遇到 Cycle（無限迴圈）！",
        "除錯（Debugging）就像在偵探電影裡辦案——結果最後發現兇手是半小時前的自己。",
        "為什麼 LRU Cache 記憶力很好？因為它永遠記得你最近常問的事，冷門的就先讓它去排隊尾！",
    )

    ALGO_EXPLANATIONS: tuple[tuple[tuple[str, ...], str], ...] = (
        (
            ("dag", "拓撲", "kahn"),
            "📌 **DAG 拓撲排序（Kahn's Algorithm）**\n"
            "• 在本系統中位於 `agent/dag_planner.py`，時間複雜度 O(V + E)。\n"
            "• 當你輸入複合指令（例如「先整理資料夾再開啟記事本」），系統會建立有向無環圖確保前置任務先完成，並自動偵測循環相依避免死鎖；若前置任務失敗或被拒絕，相依的後續任務也會自動略過。",
        ),
        (
            ("lru", "快取", "雙向鏈結"),
            "📌 **LRU Cache（Hash Map + 雙向鏈結串列）**\n"
            "• 在本系統中位於 `agent/memory.py`，查詢與寫入皆為 O(1)。\n"
            "• 重複提問相同的純文字查詢時會直接命中快取（顯示 ⚡ [LRU Cache 命中]），節省運算與 API 成本，滿載時會自動淘汰最久未使用的項目。",
        ),
        (
            ("倒排", "inverted"),
            "📌 **倒排索引（Inverted Index）**\n"
            "• 在本系統中位於 `agent/memory.py`，結合英文單字與中文 2-gram 切詞（無需外部套件）。\n"
            "• 輸入「找一下之前〇〇的記憶」即可快速比對關聯度並撈出歷史對話紀錄。",
        ),
        (
            ("環狀佇列", "ring buffer", "短期記憶"),
            "📌 **環狀佇列（Circular Queue / Ring Buffer）**\n"
            "• 在本系統中位於 `agent/memory.py`，寫入為 O(1) 且記憶體空間固定。\n"
            "• 用於保存最近 10 筆對話作為短期上下文，佇列滿時會自動覆寫最舊資料。",
        ),
        (
            ("馬可夫", "markov", "狀態機", "fsm"),
            "📌 **有限狀態機（FSM）＋ 馬可夫鏈（Markov Chain）**\n"
            "• 在本系統中位於 `ui/pet_fsm.py`，單次狀態抽樣複雜度 O(S)。\n"
            "• 控制桌面精靈在 IDLE（待機）、PATROL（巡邏）、SLEEPING（打瞌睡）之間依轉移機率矩陣自然切換，遇到 AI 運算或安全確認時則強制中斷進入 THINKING / ALERT。",
        ),
        (
            ("雙堆疊", "命令模式", "undo", "redo"),
            "📌 **命令模式（Command Pattern）＋ Undo/Redo 雙堆疊**\n"
            "• 在本系統中位於 `agent/invoker.py`，入棧與出棧皆為 O(1)。\n"
            "• 每次執行可復原操作（檔案分類整理、自選股增減、行程修改）都會保存獨立快照，可一鍵「復原」或「重做」。",
        ),
        (
            ("min-heap", "heap", "堆積", "排程"),
            "📌 **Min-Heap 優先佇列智慧排程**\n"
            "• 用於每日行程模組，以 O(log N) 動態維護任務緊急度，確保最高優先級任務永遠位於 Heap Top。",
        ),
        (
            ("最大回撤", "滑動均線", "mdd", "ma5", "ma20"),
            "📌 **滑動視窗均線（MA5/MA20）與動態規劃最大回撤（MDD）**\n"
            "• 位於 `analytics/stock_analyzer.py`，透過 Deque O(N) 滑動視窗與前綴極值 DP 計算趨勢、最大回撤與最佳波段漲幅。",
        ),
        (
            ("線段樹", "segment tree"),
            "📌 **Min-Max 線段樹（Segment Tree）**\n"
            "• 位於 `analytics/stock_analyzer.py`，可在 O(log N) 時間內快速查詢任意歷史區間（如近 20 日）的最高價與最低價。",
        ),
        (
            ("tf-idf", "tfidf", "餘弦", "新聞排序"),
            "📌 **手刻 TF-IDF ＋ 餘弦相似度（Cosine Similarity）**\n"
            "• 位於 `analytics/news_fetcher.py`，抓取 Google News 財經 RSS 並以中文 2-gram 向量化排序，精準挑出 Top-K 相關新聞。",
        ),
    )

    SITE_SHORTCUTS: tuple[tuple[tuple[str, ...], str], ...] = (
        (("youtube", "yt"), "https://www.youtube.com"),
        (("github",), "https://github.com"),
        (("奇摩股市", "yahoo"), "https://tw.stock.yahoo.com"),
        (("google",), "https://www.google.com"),
    )

    _SAFE_BIN_OPS: ClassVar[dict[type[ast.operator], Callable[..., Any]]] = {
        ast.Add: operator.add,
        ast.Sub: operator.sub,
        ast.Mult: operator.mul,
        ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv,
        ast.Mod: operator.mod,
        ast.Pow: operator.pow,
    }
    _SAFE_UNARY_OPS: ClassVar[dict[type[ast.unaryop], Callable[..., Any]]] = {
        ast.UAdd: operator.pos,
        ast.USub: operator.neg,
    }

    def __init__(
        self,
        registry: SkillRegistry,
        invoker: CommandInvoker,
        memory: MemoryManager,
        briefing_provider: Callable[[], dict[str, Any]] | None = None,
    ):
        self.registry = registry
        self.invoker = invoker
        self.memory = memory
        self.briefing_provider = briefing_provider

    def plan_builtin_only(self, prompt: str) -> dict[str, Any] | None:
        """僅在明確輸入系統診斷或單純查詢本機時間／日期時由本地即時處理，其餘自然對話交給已注入本機時間的 Gemini"""
        text = prompt.strip()
        lower = text.lower()
        if lower in ("help", "/help"):
            return {"reply": self._build_help_text(), "tasks": [], "cacheable": False}
        if lower in ("status", "/status") or text in ("查看狀態", "系統狀態"):
            return {"reply": self._build_status_text(), "tasks": [], "cacheable": False}
        if self._is_direct_time_query(text, lower):
            return {"reply": self._build_time_text(), "tasks": [], "cacheable": False}
        return None

    def plan(self, prompt: str) -> dict[str, Any]:
        text = prompt.strip()
        lower = text.lower()

        # 0. 若明確在詢問演算法概念（如「什麼是短期記憶 / LRU / DAG」），優先走演算法小百科
        if any(k in text for k in ("什麼是", "啥是", "原理", "解釋一下", "介紹一下")):
            algo_resp = self._handle_algo_qa(lower)
            if algo_resp is not None:
                return algo_resp

        # 1. Help / 功能說明
        if self._is_help_query(text, lower):
            return {"reply": self._build_help_text(), "tasks": []}

        # 2. 系統與資料結構即時狀態
        if self._is_status_query(text, lower):
            return {"reply": self._build_status_text(), "tasks": []}

        # 3. 本次工作階段對話回顧（環狀佇列）與關鍵字檢索（記憶體內倒排索引）
        memory_resp = self._handle_memory_query(text)
        if memory_resp is not None:
            return memory_resp

        # 4. 完整每日情報簡報（一次產出多檔股票＋TF-IDF 新聞＋Min-Heap 排程）
        if self.briefing_provider is not None and any(
            k in text for k in self.FULL_BRIEFING_KEYWORDS
        ):
            return {
                "reply": "📊 已產出今日完整股市、新聞與智慧行程簡報，並自動切換至儀表板分頁！",
                "tasks": [],
                "briefing": self.briefing_provider(),
            }

        # 5. 基礎桌面操作、股市技術指標／行程排程與複合 DAG 任務
        task_plan = self._build_task_plan(text, lower)
        if task_plan is not None:
            return task_plan

        # 6. 若未註冊組員 C 技能但仍詢問簡報關鍵字時的備援
        if self.briefing_provider is not None and any(k in lower for k in self.BRIEFING_KEYWORDS):
            return {
                "reply": "📊 已更新今日股市與智慧行程簡報，並自動切換至儀表板分頁！",
                "tasks": [],
                "briefing": self.briefing_provider(),
            }

        # 6. 桌面精靈即時互動指令（巡邏、睡覺、喚醒）
        pet_resp = self._handle_pet_command(text, lower)
        if pet_resp is not None:
            return pet_resp

        # 7. 安全數學算式求值（AST 白名單，支援中英文運算子）
        math_resp = self._handle_math_query(text)
        if math_resp is not None:
            return math_resp

        # 8. 現在時間／日期／星期查詢
        if self._is_time_query(text, lower):
            return {"reply": self._build_time_text(), "tasks": []}

        # 9. 實用小工具（擲骰子、拋硬幣、選擇困難症抽籤）
        util_resp = self._handle_fun_utility(text, lower)
        if util_resp is not None:
            return util_resp

        # 10. 專題演算法與資料結構小百科
        algo_resp = self._handle_algo_qa(lower)
        if algo_resp is not None:
            return algo_resp

        # 11. 常見日常寒暄與互動
        social_resp = self._handle_social_chat(text, lower)
        if social_resp is not None:
            return social_resp

        # 12. 友善兜底回覆（可被 LRU Cache 快取以示範 O(1) 快取命中）
        return {
            "reply": (
                f"我收到你說的「{text}」囉～目前剛好切在離線備援模式，\n"
                "等網路或 Gemini 恢復連線我就能陪你自由聊天！現在也可以輸入 `help` 看看能直接幫你做的事 ✨"
            ),
            "tasks": [],
        }

    # ---------------- 1. Help 與狀態 ----------------
    @staticmethod
    def _is_help_query(text: str, lower: str) -> bool:
        exact = {"help", "/help", "h", "?", "？", "幫助", "說明", "指令", "功能", "選單"}
        if lower in exact:
            return True
        phrases = (
            "使用說明",
            "指令清單",
            "怎麼用",
            "你能做什麼",
            "你可以做什麼",
            "你會什麼",
            "你會做什麼",
            "有哪些功能",
            "有什麼功能",
            "幫我列出功能",
        )
        return any(p in text for p in phrases)

    def _build_help_text(self) -> str:
        skills = self.registry.list_schemas()
        skill_lines = (
            "\n".join(
                [f"  • {s['name']}（風險：{s['risk_level']}）— {s['description']}" for s in skills]
            )
            or "  • 目前尚未註冊外掛技能"
        )

        return (
            "🤖 **桌面 AI 智慧助手 — 實際支援功能與指令手冊**\n"
            "\n"
            "1️⃣ **基礎桌面操作 & DAG 複合任務（僅支援以下 4 類本機操作）**\n"
            "  • 整理桌面／資料夾檔案（先預覽清單、保留捷徑與系統檔，僅支援分類搬移與復原）\n"
            "  • 開啟記事本、計算機、瀏覽器（限 http/https 網址）\n"
            "  • 複合範例：幫我整理桌面再開啟記事本\n"
            "2️⃣ **雙堆疊復原 / 重做**\n"
            "  • 復原 / undo、重做 / redo（支援檔案整理跨重啟復原，以及自選股／行程當次復原）\n"
            "3️⃣ **工作階段記憶體索引（僅存於本次執行記憶體，關閉程式即清除）**\n"
            "  • 找一下剛才整理資料夾的對話（記憶體內 2-gram 倒排索引）\n"
            "  • 最近對話（環狀佇列最近 10 筆）、重複同句查詢可觀察 LRU Cache 命中\n"
            "4️⃣ **Google News RSS 新聞、Yahoo 股市指標與行程排程**\n"
            "  • 抓取今日新聞／科技新聞（6 個 Google News RSS 頻道去重與詞頻統計，斷網不顯示假新聞）\n"
            "  • 自選股技術指標（Yahoo Finance 近 60 日收盤價，僅供學習參考、非投資建議，查無代號直接提示失敗）\n"
            "  • 加入／移除自選股、排定每日行程（支援自選時間與 Google 日曆連動）\n"
            "5️⃣ **桌面精靈互動 & 內建小工具**\n"
            "  • 切換外觀（小助理／小貓／兔兔／小雞／幽靈）、摸摸頭、巡邏、睡覺、查看狀態 / status\n"
            "  • 報時、安全算式計算（ast 白名單）、擲骰子、拋硬幣、隨機選擇\n"
            "\n"
            f"🧩 **目前載入的外掛技能**\n{skill_lines}\n"
            "\n"
            "💡 若在專案根目錄建立 .env 並設定 GEMINI_API_KEY，將啟用 Gemini 對話與工具規劃。"
        )

    @staticmethod
    def _is_status_query(text: str, lower: str) -> bool:
        if lower in ("status", "/status", "狀態", "系統狀態", "系統資訊"):
            return True
        keywords = (
            "查看狀態",
            "檢查狀態",
            "系統狀態",
            "堆疊狀態",
            "快取狀態",
            "技能清單",
            "外掛清單",
            "記憶量",
        )
        return any(k in text for k in keywords)

    def _build_status_text(self) -> str:
        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        model_name = (
            os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
        )
        if api_key:
            masked = f"{api_key[:6]}...{api_key[-4:]}" if len(api_key) >= 12 else "已設定"
            use_v = os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "").strip().lower() in (
                "1",
                "true",
                "yes",
            )
            provider = "Vertex AI" if use_v else "Google AI Studio"
            mode_text = f"Gemini 雲端規劃（{provider}｜主模型：{model_name}＋9 支免費模型自動輪替｜Key：{masked}）"
        else:
            mode_text = "純離線規則引擎（尚未在 .env 設定 GEMINI_API_KEY）"
        skill_names = ", ".join(self.registry.list_names()) or "無"
        py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
        return (
            "📊 **系統與資料結構即時狀態**\n"
            f"• Python 執行環境：Python {py_ver}\n"
            f"• 運作模式：{mode_text}\n"
            f"• 已載入外掛技能（{len(self.registry.list_names())}）：{skill_names}\n"
            f"• 雙堆疊紀錄：Undo Stack = {self.invoker.undo_count} 筆 / Redo Stack = {self.invoker.redo_count} 筆\n"
            f"• 短期對話環狀佇列（記憶體內）：{len(self.memory.short_term)} / {self.memory.short_term.capacity} 筆\n"
            f"• 工作階段對話倒排索引（關閉程式即清除）：{self.memory.inverted_index.doc_count} 筆文件 / {self.memory.inverted_index.term_count} 個詞彙\n"
            f"• LRU Cache 快取（記憶體內）：{len(self.memory.lru_cache)} / {self.memory.lru_cache.capacity} 筆"
        )

    # ---------------- 3. 記憶查詢 ----------------
    @classmethod
    def _extract_memory_query(cls, prompt: str) -> str:
        cleaned = prompt
        for filler in cls.MEMORY_QUERY_FILLERS:
            cleaned = cleaned.replace(filler, " ")
        cleaned = cleaned.strip()
        return cleaned if cleaned else prompt

    def _handle_memory_query(self, text: str) -> dict[str, Any] | None:
        if any(k in text for k in ("最近對話", "剛才聊", "剛剛聊", "對話紀錄", "短期記憶")):
            recent = self.memory.short_term.get_recent()
            if not recent:
                return {"reply": "🗂️ 短期記憶環狀佇列目前是空的，還沒聊過任何內容喔！", "tasks": []}
            lines = []
            for item in recent[-6:]:
                who = "你" if item["role"] == "user" else "AI"
                snippet = item["content"].replace("\n", " ")
                if len(snippet) > 48:
                    snippet = snippet[:47] + "…"
                lines.append(f"• [{who}] {snippet}")
            return {
                "reply": f"🗂️ 環狀佇列（最近 {len(lines)} 筆短期對話）：\n" + "\n".join(lines),
                "tasks": [],
            }

        if any(k in text for k in ("記憶", "之前", "找一下", "歷史紀錄")):
            search_query = self._extract_memory_query(text)
            hits = self.memory.inverted_index.search(search_query, top_k=3)
            if hits:
                lines = "\n".join([f"• (關聯度 {s}) {doc}" for s, doc in hits])
                return {"reply": f"🔍 透過倒排索引撈出相關歷史紀錄：\n{lines}", "tasks": []}
            return {
                "reply": "🔍 目前歷史記憶中找不到相關紀錄，先多跟我聊幾句再試試看吧！",
                "tasks": [],
            }

        return None

    # ---------------- 4. 電腦操作與 DAG 規劃 ----------------
    @staticmethod
    def _extract_organize_args(text: str, lower: str) -> dict[str, Any]:
        args: dict[str, Any] = {}

        # 偵測明確的 Windows 絕對路徑（如 C:\Users\...\test）或相對路徑（如 ./my_folder、~/Downloads）
        win_match = re.search(r"[A-Za-z]:\\[^\s\"'，。！？]+", text)
        rel_match = re.search(r"(?:\.\.?|~)[/\\][^\s\"'，。！？]+", text)
        if win_match:
            args["target_dir"] = win_match.group(0)
        elif rel_match:
            args["target_dir"] = rel_match.group(0)
        elif "下載" in text:
            args["target_dir"] = "downloads"
        elif "我的文件" in text or "整理文件" in text:
            args["target_dir"] = "documents"
        elif "我的圖片" in text:
            args["target_dir"] = "pictures"
        else:
            args["target_dir"] = "desktop"

        # 依修改月份歸檔模式
        if any(k in text for k in ("月份", "年月", "按月", "依月", "依日期", "按日期")):
            args["mode"] = "date"

        # 是否連捷徑一起整理（預設 False 保護桌面捷徑）
        if any(k in text for k in ("連捷徑", "含捷徑", "包括捷徑", "整理捷徑")):
            args["include_shortcuts"] = True

        # 條件篩選：指定副檔名
        ext_hits = sorted(
            {
                f".{m.lower()}"
                for m in re.findall(
                    r"\b(pdf|png|jpg|jpeg|webp|gif|docx|pptx|xlsx|csv|zip|rar|7z|mp4|mp3|txt|py)\b",
                    lower,
                )
            }
        )
        if ext_hits:
            args["extensions"] = ext_hits

        # 條件篩選：指定類型（僅在未明確指定副檔名時套用）
        if not ext_hits:
            cats: list[str] = []
            if any(k in text for k in ("截圖", "圖片", "照片")) and "我的圖片" not in text:
                cats.append("圖片素材")
            if any(k in text for k in ("壓縮檔",)):
                cats.append("壓縮檔")
            if any(k in text for k in ("影片", "影音", "音樂")):
                cats.append("影音媒體")
            if any(k in text for k in ("簡報",)):
                cats.append("文件與簡報")
            if cats:
                args["categories"] = cats

        return args

    def _build_task_plan(self, text: str, lower: str) -> dict[str, Any] | None:
        tasks: list[dict[str, Any]] = []
        last_id: str | None = None

        # (A) 檔案分類整理（真實系統桌面或指定資料夾）
        if any(k in text for k in ("整理", "分類", "歸類", "清理資料夾", "清理桌面")):
            t_id = f"t{len(tasks) + 1}"
            org_args = self._extract_organize_args(text, lower)
            tasks.append(
                {
                    "id": t_id,
                    "tool": "organize_files",
                    "args": org_args,
                    "depends_on": [],
                }
            )
            last_id = t_id

        # (B) 網頁搜尋指令（例如「搜尋 台積電新聞」、「google python 教學」）
        explicit_search = re.match(
            r"^(?:幫我|請)?(?:搜尋|google|谷歌)\s*(.+)$", text, re.IGNORECASE
        )
        soft_search = re.match(r"^(?:幫我|請)?查一下\s*(.+)$", text, re.IGNORECASE)
        search_match = explicit_search or (
            soft_search if not any(k in lower for k in self.BRIEFING_KEYWORDS) else None
        )
        if search_match:
            query = search_match.group(1).strip()
            if query:
                t_id = f"t{len(tasks) + 1}"
                search_url = f"https://www.google.com/search?q={quote_plus(query)}"
                tasks.append(
                    {
                        "id": t_id,
                        "tool": "open_app",
                        "args": {"app_name": "browser", "url": search_url},
                        "depends_on": [last_id] if last_id else [],
                    }
                )
                return {"reply": f"🔎 準備透過瀏覽器為你搜尋「{query}」：", "tasks": tasks}

        # (B-2) 自選股管理指令（新增 / 移除 / 查看 / 重設）
        if self.registry.get("manage_watchlist") is not None and any(
            k in text for k in ("自選股", "關注清單", "追蹤清單", "關注股票")
        ):
            t_id = f"t{len(tasks) + 1}"
            if any(k in text for k in ("重設", "恢復預設", "清空")):
                wl_args: dict[str, Any] = {"action": "reset"}
            elif any(k in text for k in ("移除", "刪除", "取消關注")):
                cleaned = re.sub(
                    r".*(?:移除|刪除|取消關注)(?:自選股|關注清單|股票)?", "", text
                ).strip()
                items = [p.strip() for p in re.split(r"[、,，\s和與跟]+", cleaned) if p.strip()]
                wl_args = {"action": "remove", "tickers": items}
            elif any(k in text for k in ("新增", "加入", "追蹤", "關注")) and not any(
                k in text for k in ("查看", "清單有哪些", "看看")
            ):
                cleaned = re.sub(r".*(?:新增|加入|追蹤)(?:自選股|關注清單|股票)?", "", text).strip()
                items = [p.strip() for p in re.split(r"[、,，\s和與跟]+", cleaned) if p.strip()]
                wl_args = {"action": "add", "tickers": items}
            else:
                wl_args = {"action": "list"}
            tasks.append(
                {
                    "id": t_id,
                    "tool": "manage_watchlist",
                    "args": wl_args,
                    "depends_on": [last_id] if last_id else [],
                }
            )
            last_id = t_id
            return {"reply": "好的，馬上幫你處理自選股清單：", "tasks": tasks}

        # (B-3) 6 頻道 Google News RSS 新聞抓取與摘要指令
        if self.registry.get("daily_news_broadcast") is not None and any(
            k in text for k in ("新聞", "播報", "頭條", "熱詞", "快報")
        ):
            t_id = f"t{len(tasks) + 1}"
            cat = "全部"
            for kw, target_cat in (
                ("科技", "科技趨勢"),
                ("財經", "全球財經"),
                ("台灣", "台灣在地"),
                ("國際", "國際局勢"),
                ("生活", "生活健康"),
                ("健康", "生活健康"),
                ("頭條", "頭條焦點"),
            ):
                if kw in text:
                    cat = target_cat
                    break
            news_args: dict[str, Any] = {"category": cat, "ticker": True, "top_k": 12}
            tasks.append(
                {
                    "id": t_id,
                    "tool": "daily_news_broadcast",
                    "args": news_args,
                    "depends_on": [last_id] if last_id else [],
                }
            )
            last_id = t_id
            return {
                "reply": "好的，馬上從 6 個 Google News RSS 頻道幫你抓取最新新聞～",
                "tasks": tasks,
            }

        # (C) 組員 C 股市技術分析技能（analyze_stock_and_news）
        if self.registry.get("analyze_stock_and_news") is not None:
            matched_stocks: list[tuple[int, str, str]] = []
            seen_tickers = set()
            for keywords, ticker, display_name in self.STOCK_KEYWORD_MAP:
                positions = [lower.find(k) for k in keywords if k in lower]
                if positions and ticker not in seen_tickers:
                    seen_tickers.add(ticker)
                    matched_stocks.append((min(positions), ticker, display_name))

            # 支援使用者直接輸入代號如 2330.TW 或 2603.TW
            for m in re.finditer(r"\b(\d{4,5}\.tw)\b", lower):
                tk = m.group(1).upper()
                if tk not in seen_tickers:
                    seen_tickers.add(tk)
                    matched_stocks.append((m.start(), tk, ""))

            matched_stocks.sort(key=lambda item: item[0])

            # 若只說「分析今日台股 / 股票 / 股市 / 均線」未指定個股，預設分析台積電與聯發科
            if (
                not matched_stocks
                and "奇摩股市" not in text
                and any(k in text for k in ("股票", "股市", "台股", "美股", "均線", "走勢"))
            ):
                matched_stocks = [(0, "2330.TW", "台積電"), (1, "2454.TW", "聯發科")]

            for _, ticker, display_name in matched_stocks:
                t_id = f"t{len(tasks) + 1}"
                stock_args: dict[str, Any] = {"ticker": ticker}
                if display_name:
                    stock_args["name"] = display_name
                tasks.append(
                    {
                        "id": t_id,
                        "tool": "analyze_stock_and_news",
                        "args": stock_args,
                        "depends_on": [last_id] if last_id else [],
                    }
                )
                last_id = t_id

        # (D) 組員 C Min-Heap 智慧行程排程技能（optimize_daily_schedule）
        if self.registry.get("optimize_daily_schedule") is not None and any(
            k in text for k in ("行程", "排程", "待辦", "時間表")
        ):
            t_id = f"t{len(tasks) + 1}"
            sched_args: dict[str, Any] = {}
            custom_match = re.search(r"(?:行程|排程|待辦)\s*[:：]\s*(.+)$", text)
            if custom_match:
                items = [
                    p.strip() for p in re.split(r"[、,，;；]+", custom_match.group(1)) if p.strip()
                ]
                if items:
                    sched_args["custom_tasks"] = items
            elif any(
                k in text
                for k in (
                    "匯報",
                    "彙報",
                    "回報",
                    "報告",
                    "報一下",
                    "查看",
                    "看看",
                    "有什麼",
                    "是什麼",
                )
            ):
                sched_args["mode"] = "view"
            tasks.append(
                {
                    "id": t_id,
                    "tool": "optimize_daily_schedule",
                    "args": sched_args,
                    "depends_on": [last_id] if last_id else [],
                }
            )
            last_id = t_id

        # (E) 應用程式開啟（支援依出現順序串接多個軟體）
        matched_apps: list[tuple[int, str, str | None]] = []
        app_keyword_groups = (
            ("notepad", ("記事本", "notepad")),
            ("calc", ("計算機", "calc")),
            ("browser", ("瀏覽器", "網頁", "browser", "chrome", "edge")),
        )
        url_match = re.search(r"https?://\S+", text)
        explicit_url = url_match.group(0) if url_match else None

        for app_name, keywords in app_keyword_groups:
            positions = [lower.find(k) for k in keywords if k in lower]
            if positions:
                matched_apps.append(
                    (min(positions), app_name, explicit_url if app_name == "browser" else None)
                )

        # 網站捷徑（如「開 YouTube」、「打開 GitHub」）
        has_open_verb = any(k in text for k in ("開", "打開", "開啟", "啟動", "前往", "看"))
        if has_open_verb and not any(app == "browser" for _, app, _ in matched_apps):
            for site_keys, site_url in self.SITE_SHORTCUTS:
                positions = [lower.find(k) for k in site_keys if k in lower]
                if positions:
                    matched_apps.append((min(positions), "browser", explicit_url or site_url))
                    break

        # 若帶了網址且有開啟動詞但沒寫「瀏覽器」，也直接開瀏覽器
        if explicit_url and not any(app == "browser" for _, app, _ in matched_apps):
            matched_apps.append((text.find(explicit_url), "browser", explicit_url))

        matched_apps.sort(key=lambda item: item[0])

        # 僅說「打開/開啟」且沒有其他任務時，預設開啟記事本
        if not matched_apps and not tasks and any(k in text for k in ("打開", "開啟")):
            matched_apps.append((0, "notepad", None))

        for _, app, target_url in matched_apps:
            t_id = f"t{len(tasks) + 1}"
            app_args: dict[str, Any] = {"app_name": app}
            if app == "browser" and target_url:
                app_args["url"] = target_url
            tasks.append(
                {
                    "id": t_id,
                    "tool": "open_app",
                    "args": app_args,
                    "depends_on": [last_id] if last_id else [],
                }
            )
            last_id = t_id

        if tasks:
            return {"reply": "好的，交給我來幫你處理～", "tasks": tasks}
        return None

    # ---------------- 6. 桌面精靈變身與互動 ----------------
    @staticmethod
    def _handle_pet_command(text: str, lower: str) -> dict[str, Any] | None:
        # 外觀變身指令
        if any(k in text for k in ("變身", "變成", "換造型", "換型態", "換外觀", "變回")):
            if (
                any(k in text for k in ("助理", "小助理", "秘書", "小姐姐", "美少女"))
                or "assistant" in lower
                or "secretary" in lower
            ):
                return {
                    "reply": "✨ 閃亮登場！已變身為 **👩‍💼 漂亮小助理** 型態，隨時聽候老闆差遣！",
                    "tasks": [],
                    "pet_form": "assistant",
                }
            if any(k in text for k in ("雞", "小雞", "雞雞")) or "chick" in lower:
                return {
                    "reply": "✨ 蹦！已變身為 **🐥 奶油小雞** 型態！啾啾！",
                    "tasks": [],
                    "pet_form": "chick",
                }
            if (
                any(k in text for k in ("兔", "兔兔", "兔子"))
                or "bunny" in lower
                or "rabbit" in lower
            ):
                return {
                    "reply": "✨ 蹦！已變身為 **🐰 垂耳兔兔** 型態！軟綿綿登場！",
                    "tasks": [],
                    "pet_form": "bunny",
                }
            if any(k in text for k in ("幽靈", "鬼", "星空", "精靈")) or "ghost" in lower:
                return {
                    "reply": "✨ 呼～已變身為 **👻 星空幽靈** 型態！飄浮待命中！",
                    "tasks": [],
                    "pet_form": "ghost",
                }
            if any(k in text for k in ("貓", "小貓", "機甲")) or "cat" in lower:
                return {
                    "reply": "✨ 喵！已變回 **🐱 機甲小貓** 型態！",
                    "tasks": [],
                    "pet_form": "cat",
                }
            return {
                "reply": "✨ 施展變身魔法！幫你隨機換成新造型囉！",
                "tasks": [],
                "pet_form": "random",
            }

        if any(k in text for k in ("摸摸頭", "摸頭", "乖乖", "拍拍頭")):
            return {
                "reply": "💕 呼嚕呼嚕～被摸頭好開心，愛心大爆發！",
                "tasks": [],
                "pet_state": "happy",
            }
        if any(
            k in text
            for k in ("餵食", "餵你", "吃點心", "吃東西", "給你吃", "小魚乾", "紅蘿蔔", "肚子餓")
        ):
            return {
                "reply": "🍪 謝謝投餵！嚼嚼嚼～充能完畢超好吃！",
                "tasks": [],
                "pet_state": "eating",
            }
        if any(k in text for k in ("跳舞", "跳支舞", "玩耍", "賣萌", "唱歌")):
            return {
                "reply": "🎵 啦啦啦～一起搖擺跳舞賣萌囉！",
                "tasks": [],
                "pet_state": "playing",
            }
        if any(k in text for k in ("去巡邏", "巡邏", "散步", "走一走", "逛一逛")):
            return {
                "reply": "🐾 收到！我沿著工作列巡邏去囉，有需要隨時點我！",
                "tasks": [],
                "pet_state": "patrol",
            }
        if any(k in text for k in ("去睡覺", "去休息", "打瞌睡", "休眠", "晚安")):
            return {
                "reply": "💤 晚安～我先打個瞌睡充電，有事點我一下就會醒來喔！",
                "tasks": [],
                "pet_state": "sleeping",
            }
        if any(k in text for k in ("醒醒", "起床", "回來待機", "停止巡邏")):
            return {
                "reply": "⚡ 精神滿滿！已回到待機模式，隨時聽候差遣！",
                "tasks": [],
                "pet_state": "idle",
            }
        return None

    # ---------------- 7. 安全數學算式求值 ----------------
    MAX_AST_NODES: ClassVar[int] = 64
    MAX_POW_EXPONENT: ClassVar[int] = 300
    MAX_POW_LOG10: ClassVar[float] = 300.0
    MAX_INT_BITS: ClassVar[int] = 1024

    @classmethod
    def _safe_eval_node(cls, node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return cls._safe_eval_node(node.body)
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, (int, float))
            and not isinstance(node.value, bool)
        ):
            if isinstance(node.value, int) and node.value.bit_length() > cls.MAX_INT_BITS:
                raise ValueError("輸入數字位數過大，已限制計算範圍。")
            return node.value
        if isinstance(node, ast.UnaryOp) and type(node.op) in cls._SAFE_UNARY_OPS:
            return cls._SAFE_UNARY_OPS[type(node.op)](cls._safe_eval_node(node.operand))
        if isinstance(node, ast.BinOp) and type(node.op) in cls._SAFE_BIN_OPS:
            left = cls._safe_eval_node(node.left)
            right = cls._safe_eval_node(node.right)
            if isinstance(node.op, ast.Pow):
                if abs(right) > cls.MAX_POW_EXPONENT:
                    raise ValueError("次方指數過大，已限制計算範圍。")
                if abs(left) > 1 and abs(right) > 1:
                    est_digits = abs(float(right)) * math.log10(abs(left))
                    if est_digits > cls.MAX_POW_LOG10:
                        raise ValueError("次方結果超過安全上限（300 位數），已自動攔截。")
            elif (
                isinstance(node.op, ast.Mult)
                and isinstance(left, int)
                and isinstance(right, int)
                and (left.bit_length() + right.bit_length()) > cls.MAX_INT_BITS
            ):
                raise ValueError("乘法結果超過安全位數上限，已限制計算範圍。")
            res = cls._SAFE_BIN_OPS[type(node.op)](left, right)
            if isinstance(res, int) and res.bit_length() > cls.MAX_INT_BITS:
                raise ValueError("計算結果超過安全位數上限，已限制計算範圍。")
            return res
        raise ValueError("不支援的算式語法")

    def _handle_math_query(self, text: str) -> dict[str, Any] | None:
        expr = text
        # 移除常見中文前綴與問句尾綴
        expr = re.sub(r"^(?:幫我|請)?(?:計算|算一下|算|請問)\s*", "", expr)
        expr = re.sub(r"(?:等於多少|是多少|等於幾|等於|=|\?|？)+$", "", expr).strip()

        # 支援中文與全形運算符號
        replacements = (
            ("加上", "+"),
            ("加", "+"),
            ("減去", "-"),
            ("減", "-"),
            ("乘以", "*"),
            ("乘上", "*"),
            ("乘", "*"),
            ("除以", "/"),
            ("除", "/"),
            ("×", "*"),
            ("÷", "/"),
            ("（", "("),
            ("）", ")"),
            ("^", "**"),
        )
        for src, dst in replacements:
            expr = expr.replace(src, dst)

        # 必須包含至少一個運算符號與數字，且全字串只含合法算式字元（避免誤判日期如 2026-12-07）
        if not expr or not re.fullmatch(r"[0-9\s\.\+\-\*/%\(\)]+", expr):
            return None
        if not re.search(r"[\+\-\*/%]", expr):
            return None
        if re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", expr.strip()):
            return None

        try:
            tree = ast.parse(expr, mode="eval")
            if sum(1 for _ in ast.walk(tree)) > self.MAX_AST_NODES:
                return {"reply": "🧮 算式無法計算：算式過於複雜，已超過安全上限。", "tasks": []}
            value = self._safe_eval_node(tree)
            if isinstance(value, float):
                formatted = (
                    str(int(value))
                    if value.is_integer()
                    else f"{value:.6f}".rstrip("0").rstrip(".")
                )
            else:
                formatted = str(value)
            return {"reply": f"🧮 計算結果：{expr.strip()} = **{formatted}**", "tasks": []}
        except ZeroDivisionError:
            return {"reply": "🧮 數學錯誤：除數不能為 0 喔！", "tasks": []}
        except ValueError as exc:
            return {"reply": f"🧮 算式無法計算：{exc}", "tasks": []}
        except SyntaxError:
            return None

    # ---------------- 8. 時間與日期 ----------------
    @classmethod
    def _is_direct_time_query(cls, text: str, lower: str) -> bool:
        """單純詢問現在幾點／今天幾號／星期幾（無額外複合需求）時直接由本機即時讀取系統時鐘回覆"""
        stripped_en = re.sub(r"[?!.,\s]+", " ", lower).strip()
        if stripped_en in (
            "time",
            "date",
            "now",
            "current time",
            "what time is it",
            "what time is it now",
            "whats the time",
            "what's the time",
            "what day is it",
            "what is today's date",
            "today's date",
        ):
            return True
        if len(text) > 26:
            return False
        # 若帶有複合任務、倒數計時或行程指令詞，交由已注入本機時間的 Gemini／規劃器處理
        compound_blockers = (
            "還有多久",
            "距離",
            "還剩",
            "行程",
            "排程",
            "待辦",
            "提醒",
            "鬧鐘",
            "開會",
            "吃飯",
            "整理",
            "股票",
            "新聞",
            "天氣",
            "穿什麼",
            "推薦",
            "為什麼",
        )
        if any(b in text for b in compound_blockers):
            return False
        return cls._is_time_query(text, lower)

    @staticmethod
    def _is_time_query(text: str, lower: str) -> bool:
        if lower in ("time", "date", "now", "時間", "日期", "現在時間"):
            return True
        en_phrases = ("what time", "current time", "what's the time", "today's date", "what day is")
        if any(p in lower for p in en_phrases):
            return True
        return any(
            k in text
            for k in (
                "幾點",
                "現在時間",
                "電腦時間",
                "系統時間",
                "幾號",
                "星期幾",
                "禮拜幾",
                "周幾",
                "週幾",
                "今天日期",
                "今天幾月",
            )
        )

    def _build_time_text(self) -> str:
        now = datetime.now()
        weekday = self.WEEKDAY_ZH[now.weekday()]
        hour = now.hour
        if 5 <= hour < 12:
            period = "早安，祝你今天順利 ☀️"
        elif 12 <= hour < 18:
            period = "午安，記得適時休息喝水 🌤️"
        elif 18 <= hour < 23:
            period = "晚安，辛苦了一天 🌙"
        else:
            period = "夜深了，早點休息別太累喔 🌌"
        return (
            f"🕒 現在是 {now.year} 年 {now.month:02d} 月 {now.day:02d} 日（{weekday}）"
            f"{now.hour:02d}:{now.minute:02d}:{now.second:02d}。\n{period}"
        )

    # ---------------- 9. 趣味小工具 ----------------
    def _handle_fun_utility(self, text: str, lower: str) -> dict[str, Any] | None:
        # 拋硬幣
        if any(k in text for k in ("硬幣", "正反面")) or lower == "coin":
            side = random.choice(("正面（人頭）", "反面（字面）"))
            return {"reply": f"🪙 叮噹！硬幣落地的結果是：**{side}**！", "tasks": []}

        # 擲骰子（支援 2d6 或「擲 3 顆骰子」）
        dice_notation = re.search(r"\b(\d{1,2})d(\d{1,4})\b", lower)
        if dice_notation or any(k in text for k in ("骰子", "擲骰")) or lower == "roll":
            count, sides = 1, 6
            if dice_notation:
                count = max(1, min(20, int(dice_notation.group(1))))
                sides = max(2, min(1000, int(dice_notation.group(2))))
            else:
                num_match = re.search(r"(\d{1,2})\s*[顆個粒]", text)
                if num_match:
                    count = max(1, min(20, int(num_match.group(1))))
            rolls = [random.randint(1, sides) for _ in range(count)]
            if count == 1:
                return {"reply": f"🎲 擲出 {sides} 面骰結果：**{rolls[0]} 點**！", "tasks": []}
            return {
                "reply": f"🎲 擲出 {count} 顆 {sides} 面骰：{rolls}，總和 **{sum(rolls)} 點**！",
                "tasks": [],
            }

        # 選擇困難症幫選（例如「幫我選 拉麵 還是 咖哩」、「吃火鍋還是燒肉」）
        if "還是" in text or text.startswith(("幫我選", "抽籤")):
            cleaned = re.sub(
                r"^(?:幫我選|幫我決定|抽籤|請問|今天|中午|午餐|晚餐|要吃|要喝|要去|想吃)\s*",
                "",
                text,
            )
            cleaned = re.sub(r"[？?！!。]+$", "", cleaned).strip()
            parts = [p.strip() for p in re.split(r"還是|或是|或|、|,|，|/", cleaned) if p.strip()]
            if len(parts) >= 2:
                chosen = random.choice(parts)
                return {
                    "reply": f"🎯 我從「{' / '.join(parts)}」裡幫你抽出了：**{chosen}**！就決定是它吧！",
                    "tasks": [],
                }

        return None

    # ---------------- 10. 演算法小百科 ----------------
    def _handle_algo_qa(self, lower: str) -> dict[str, Any] | None:
        for keywords, explanation in self.ALGO_EXPLANATIONS:
            if any(k in lower for k in keywords):
                return {"reply": explanation, "tasks": []}
        return None

    # ---------------- 11. 日常寒暄與互動 ----------------
    def _handle_social_chat(self, text: str, lower: str) -> dict[str, Any] | None:
        if any(k in text for k in ("你是誰", "你叫什麼", "自我介紹", "介紹你自己", "專題介紹")):
            return {
                "reply": (
                    "🤖 你好！我是 **桌面 AI 智慧助手**！\n"
                    "我的核心整合了：桌面精靈馬可夫狀態機（FSM）、DAG 拓撲任務排程、高風險安全鎖、\n"
                    "Undo/Redo 雙堆疊復原、LRU Cache＋倒排索引記憶系統，以及每日股市與行程儀表板。\n"
                    "輸入 `help` 可以看所有支援的指令喔！"
                ),
                "tasks": [],
            }

        if any(k in text for k in ("笑話", "冷笑話", "無聊")) or lower == "joke":
            return {"reply": f"😆 {random.choice(self.JOKES)}", "tasks": []}

        if any(k in text for k in ("早安", "午安")):
            period = "早安" if "早安" in text else "午安"
            return {
                "reply": f"☀️ {period}！今天要整理資料夾、看股市簡報，還是排定行程呢？（輸入 `help` 查看全部功能）",
                "tasks": [],
                "pet_state": "idle",
            }

        if re.fullmatch(r"(?:你好|您好|嗨+|哈囉|安安|在嗎|hi+|hello+|hey+)[！!~～\s]*", lower):
            return {
                "reply": "👋 哈囉！我在右下角隨時待命，輸入 `help` 可以看我能幫你做什麼喔！",
                "tasks": [],
                "cacheable": False,
            }

        if any(k in text for k in ("謝謝", "感謝", "辛苦了", "多謝")) or "thank" in lower:
            return {
                "reply": "😊 不客氣！有需要隨時叫我，我一直在桌面上陪你！",
                "tasks": [],
                "cacheable": False,
            }

        if any(k in text for k in ("好棒", "厲害", "可愛", "太強", "聰明", "真讚", "好強")):
            return {
                "reply": "🥰 謝謝誇獎！我的天線燈都開心到發亮了～",
                "tasks": [],
                "cacheable": False,
            }

        if any(k in text for k in ("好累", "累了", "壓力大", "想睡", "好煩")):
            return {
                "reply": "🫂 辛苦你了！先伸個懶腰喝口水休息 5 分鐘吧，剩下的電腦雜事交給我處理～",
                "tasks": [],
                "cacheable": False,
            }

        if any(k in text for k in ("掰掰", "拜拜", "再見", "下次見")) or lower in (
            "bye",
            "goodbye",
        ):
            return {
                "reply": "👋 掰掰～關閉主視窗後我還是會乖乖待在右下角工作列待命喔！",
                "tasks": [],
                "cacheable": False,
            }

        return None
