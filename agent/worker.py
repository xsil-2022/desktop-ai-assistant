import json
import logging
import os
import re
import threading
import time
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QObject, QThread, pyqtSignal

from agent.dag_planner import DAGPlanner
from agent.invoker import CommandInvoker
from agent.memory import MemoryManager
from agent.offline_planner import OfflinePlanner
from agent.registry import SkillRegistry
from analytics.schedule_optimizer import ScheduleOptimizer
from analytics.stock_analyzer import StockAnalyzer
from analytics.user_store import UserPreferencesStore
from core.base_skill import BaseSkill, RiskLevel, SkillResult
from core.signals import SignalBridge

logger = logging.getLogger(__name__)

# 延遲載入 google-genai 並快取長連線 Client，大幅縮短啟動時間與每次 TLS 握手延遲
_GENAI_LOCK = threading.RLock()
_GENAI_LOADED = False
_GENAI_MOD: Any = None
_GENAI_TYPES: Any = None
_CLIENT_CACHE: dict[tuple[str, bool], Any] = {}


def _get_genai():
    """首次呼叫時才載入 google-genai，避免啟動程式時阻塞 UI 600ms+"""
    global _GENAI_LOADED, _GENAI_MOD, _GENAI_TYPES
    if _GENAI_LOADED:
        return _GENAI_MOD, _GENAI_TYPES
    with _GENAI_LOCK:
        if not _GENAI_LOADED:
            try:
                from google import genai as _g
                from google.genai import types as _gt

                _GENAI_MOD = _g
                _GENAI_TYPES = _gt
            except ImportError:
                _GENAI_MOD = None
                _GENAI_TYPES = None
            _GENAI_LOADED = True
    return _GENAI_MOD, _GENAI_TYPES


def _get_cached_client(api_key: str, use_vertex: bool):
    """複用同一組 HTTP Keep-Alive 連線池，避免每句話重新建立 Client 與 TLS 握手"""
    genai_mod, genai_types = _get_genai()
    if genai_mod is None:
        return None, None
    cache_key = (api_key, use_vertex)
    with _GENAI_LOCK:
        client = _CLIENT_CACHE.get(cache_key)
        if client is None:
            http_opts = genai_types.HttpOptions(timeout=12000) if genai_types is not None else None
            client = (
                genai_mod.Client(vertexai=True, api_key=api_key, http_options=http_opts)
                if use_vertex
                else genai_mod.Client(api_key=api_key, http_options=http_opts)
            )
            _CLIENT_CACHE[cache_key] = client
    return client, genai_types


def _reset_cached_client(api_key: str, use_vertex: bool):
    """若底層長連線遭遠端重置（RemoteProtocolError / ConnectionReset），清掉舊連線池以便重新握手"""
    with _GENAI_LOCK:
        _CLIENT_CACHE.pop((api_key, use_vertex), None)


_ALLOWED_DOTENV_KEYS = frozenset(
    {
        "GEMINI_API_KEY",
        "GEMINI_MODEL",
        "GEMINI_OFFLINE_ONLY",
        "GOOGLE_GENAI_USE_VERTEXAI",
        "GOOGLE_CALENDAR_ICS_URL",
    }
)
_DOTENV_LOADED_KEYS: set[str] = set()
_DOTENV_LAST_MTIME_NS: int = -1


def _load_dotenv_if_present():
    """安全載入專案根目錄 .env（僅允許白名單鍵名、依 mtime 快取，且不覆寫外部已明確傳入的環境變數）"""
    global _DOTENV_LAST_MTIME_NS
    if os.getenv("GEMINI_OFFLINE_ONLY", "").strip() == "1":
        return
    env_path = Path(__file__).resolve().parent.parent / ".env"
    try:
        if not env_path.is_file():
            return
        mtime_ns = env_path.stat().st_mtime_ns
        with _GENAI_LOCK:
            if mtime_ns == _DOTENV_LAST_MTIME_NS:
                return
            for raw_line in env_path.read_text(encoding="utf-8-sig").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip().strip('"').strip("'")
                if not key or not val or key not in _ALLOWED_DOTENV_KEYS:
                    continue
                if key not in os.environ or key in _DOTENV_LOADED_KEYS:
                    os.environ[key] = val
                    _DOTENV_LOADED_KEYS.add(key)
            _DOTENV_LAST_MTIME_NS = mtime_ns
    except OSError:
        pass


DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
# 經實測此 API Key 具備免費額度的全部 9 支文字模型：
# 高配額 Lite、Gemini 4、3.7/3.8 與 Gemma 4 優先，把每日僅 20 次的 3.5/3.6-flash 留到後段當保底，避免太快用光！
FALLBACK_GEMINI_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-4-hydrogen",
    "gemini-3.7-flash",
    "gemini-3.8-flash",
    "gemma-4-31b-it",
    "gemma-4-26b-a4b-it",
    "gemini-3.5-flash",
    "gemini-3.6-flash",
)
# 各模型智慧冷卻時間表：日額度滿暫避 1 小時、分鐘限流暫避 90 秒、503/504 尖峰暫避 30 秒、404 暫避 30 分鐘
_MODEL_COOLDOWN_UNTIL: dict[str, float] = {}


def _mark_model_cooldown(model_name: str, err_text: str):
    now = time.monotonic()
    err_lower = err_text.lower()
    if "404" in err_text:
        ttl = 1800.0
    elif "429" in err_text or "resource_exhausted" in err_lower:
        ttl = 3600.0 if ("perday" in err_lower or "per day" in err_lower) else 90.0
    elif any(code in err_text for code in ("503", "504", "UNAVAILABLE", "DEADLINE_EXCEEDED")):
        ttl = 30.0
    else:
        return
    with _GENAI_LOCK:
        _MODEL_COOLDOWN_UNTIL[model_name] = max(
            _MODEL_COOLDOWN_UNTIL.get(model_name, 0.0), now + ttl
        )


def _order_candidates_with_cooldown(raw_candidates: list[str]) -> list[str]:
    """優先嘗試未冷卻的模型，讓滿額或擁塞中的模型在後續對話秒跳不卡頓；若全在冷卻則依最快解凍順序嘗試"""
    now = time.monotonic()
    with _GENAI_LOCK:
        ready = [m for m in raw_candidates if _MODEL_COOLDOWN_UNTIL.get(m, 0.0) <= now]
        cooling = [m for m in raw_candidates if _MODEL_COOLDOWN_UNTIL.get(m, 0.0) > now]
        cooling.sort(key=lambda m: _MODEL_COOLDOWN_UNTIL.get(m, 0.0))
    return ready + cooling if ready else cooling


def is_vertexai_key(api_key: str) -> bool:
    """預設走 Google AI Studio（新版 AQ. 與舊版 AIza 金鑰皆通用），僅在明確設定時切換 Vertex AI"""
    flag = os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "").strip().lower()
    return flag in ("1", "true", "yes")


class AgentWorker(QThread):
    """在背景執行緒執行 LLM 規劃、DAG 排序、安全鎖確認與電腦控制"""

    NON_CACHEABLE_KEYWORDS = (
        "help",
        "幫助",
        "說明",
        "指令",
        "功能",
        "status",
        "狀態",
        "堆疊",
        "整理",
        "分類",
        "歸類",
        "開啟",
        "打開",
        "啟動",
        "執行",
        "搜尋",
        "google",
        "youtube",
        "github",
        "記事本",
        "計算機",
        "瀏覽器",
        "網頁",
        "記憶",
        "之前",
        "找一下",
        "查一下",
        "紀錄",
        "最近對話",
        "剛才聊",
        "剛剛聊",
        "復原",
        "重做",
        "自選",
        "關注",
        "追蹤",
        "加入",
        "移除",
        "刪除",
        "新聞",
        "播報",
        "頭條",
        "熱詞",
        "快報",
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
        "日曆",
        "calendar",
        "ics",
        "簡報",
        "幾點",
        "時間",
        "日期",
        "幾號",
        "幾月",
        "幾年",
        "現在",
        "今天",
        "明天",
        "昨天",
        "星期",
        "禮拜",
        "time",
        "date",
        "now",
        "today",
        "巡邏",
        "散步",
        "睡覺",
        "休息",
        "休眠",
        "醒醒",
        "起床",
        "晚安",
        "早安",
        "午安",
        "變身",
        "變成",
        "換造型",
        "換型態",
        "小貓",
        "兔兔",
        "兔子",
        "小雞",
        "幽靈",
        "摸摸",
        "摸頭",
        "餵食",
        "餵你",
        "點心",
        "吃東西",
        "跳舞",
        "玩耍",
        "賣萌",
        "骰子",
        "擲骰",
        "硬幣",
        "還是",
        "幫我選",
        "抽籤",
        "笑話",
        "joke",
        "roll",
        "coin",
    )

    # 僅在訊息包含本機工具／股市／新聞／行程／精靈互動線索時才啟用 JSON 工具規劃；
    # 其餘任何一般提問、知識問答、寫作、生活煩惱或本機不會的問題，一律直接丟給 Gemini 自由回答！
    TOOL_OR_PET_HINTS = (
        "整理",
        "分類",
        "歸類",
        "清理",
        "收拾",
        "收納",
        "桌面",
        "資料夾",
        "下載",
        "檔案",
        "開啟",
        "打開",
        "啟動",
        "記事本",
        "計算機",
        "瀏覽器",
        "網頁",
        "搜尋",
        "google",
        "youtube",
        "github",
        "http",
        "www.",
        "股",
        "大盤",
        "均線",
        "回撤",
        "線段樹",
        "自選",
        "關注",
        "追蹤",
        "移除",
        "加入",
        "清單",
        "簡報",
        "情報",
        "台積",
        "聯發",
        "鴻海",
        "台達",
        "輝達",
        "蘋果",
        "特斯拉",
        "微軟",
        "長榮",
        "nvda",
        "aapl",
        "tsla",
        "msft",
        "amd",
        "etf",
        "行程",
        "排程",
        "待辦",
        "時間表",
        "安排",
        "排一下",
        "日曆",
        "calendar",
        "ics",
        "新聞",
        "播報",
        "頭條",
        "熱詞",
        "快報",
        "跑馬燈",
        "精靈",
        "變身",
        "變成",
        "造型",
        "型態",
        "小貓",
        "貓咪",
        "兔兔",
        "兔子",
        "小雞",
        "幽靈",
        "小助理",
        "小姐姐",
        "美少女",
        "摸摸",
        "摸頭",
        "餵食",
        "餵你",
        "吃點心",
        "吃東西",
        "跳舞",
        "玩耍",
        "賣萌",
        "巡邏",
        "去睡",
        "睡吧",
        "休眠",
        "醒醒",
        "起床",
        "晚安",
    )

    def __init__(
        self,
        user_prompt: str,
        signals: SignalBridge,
        registry: SkillRegistry,
        invoker: CommandInvoker,
        memory: MemoryManager,
        briefing_provider: Callable[[], dict[str, Any]] | None = None,
        bypass_cache: bool = False,
    ):
        super().__init__()
        self.user_prompt = user_prompt
        self.signals = signals
        self.registry = registry
        self.invoker = invoker
        self.memory = memory
        self.briefing_provider = briefing_provider
        self.bypass_cache = bypass_cache
        self._offline_planner = OfflinePlanner(
            registry=registry,
            invoker=invoker,
            memory=memory,
            briefing_provider=briefing_provider,
        )

        # 跨執行緒紅綠燈：遇到 HIGH 風險操作時原地等待組員 A 確認視窗回傳
        self._confirm_event = threading.Event()
        self._user_approved = False
        self._cancelled = False

    def set_confirm_result(self, approved: bool):
        """由組員 A 確認視窗觸發，喚醒暫停中的背景執行緒"""
        self._user_approved = approved
        self._confirm_event.set()

    def cancel(self):
        """程式結束時安全中斷並解除確認等待，避免 QThread 卡死"""
        self._cancelled = True
        self._user_approved = False
        self._confirm_event.set()

    @classmethod
    def _is_cacheable(cls, prompt: str) -> bool:
        lower = prompt.lower()
        if lower in ("?", "？", "h"):
            return False
        return not any(k in lower for k in cls.NON_CACHEABLE_KEYWORDS)

    @classmethod
    def _is_schedule_report_query(cls, prompt: str) -> bool:
        """判斷使用者是否只是要請 AI 匯報／查看『目前已經排好的行程』，絕不改動或重排行程"""
        text = prompt.strip()
        if not any(
            k in text
            for k in ("行程", "排程", "待辦", "時間表", "待會要做", "接下來要做", "等一下要做")
        ):
            return False
        modify_verbs = (
            "新增",
            "加入",
            "加上",
            "排入",
            "幫我排",
            "安排",
            "重排",
            "重新排",
            "刪除",
            "移除",
            "取消",
            "重設",
            "清空",
            "改成",
            "修改",
            "調整",
            ":",
            "：",
        )
        if any(v in text for v in modify_verbs):
            return False
        report_verbs = (
            "匯報",
            "彙報",
            "回報",
            "報告",
            "報一下",
            "報給我",
            "唸一下",
            "念一下",
            "講一下",
            "說一下",
            "查看",
            "看看",
            "看一下",
            "有哪些",
            "有什麼",
            "是什麼",
            "長怎樣",
            "排了什麼",
            "要做什麼",
            "提醒我",
        )
        return any(v in text for v in report_verbs) or text in (
            "今天行程",
            "今日行程",
            "我的行程",
            "行程表",
        )

    @staticmethod
    def _load_current_schedule_rows() -> list[dict[str, str]]:
        optimizer = ScheduleOptimizer()
        store = UserPreferencesStore()
        tasks = optimizer.tasks_from_records(store.get_custom_tasks(), prefix="u")
        return optimizer.optimize_daily_schedule(tasks)

    @classmethod
    def _might_need_local_tool(cls, prompt: str) -> bool:
        lower = prompt.lower()
        if any(k in lower for k in cls.TOOL_OR_PET_HINTS):
            return True
        # 僅在明確輸入台股 .tw 後綴或 00xx/00xxx ETF 代號時才視為股票查詢，避免年份 2026 或一般數字誤觸
        return bool(re.search(r"\b(?:\d{4,5}\.tw|00\d{2,3})\b", lower))

    def run(self):
        self.signals.pet_state_changed.emit("thinking")
        normalized_prompt = self.user_prompt.strip()
        cacheable = self._is_cacheable(normalized_prompt)
        keep_custom_state = False

        try:
            # 1. 檢查是否命中 LRU Cache（僅針對純查詢類指令；重新執行上一句時略過快取）
            if cacheable and not self.bypass_cache:
                cached = self.memory.lru_cache.get(normalized_prompt)
                if cached is not None:
                    self.memory.record_turn("user", self.user_prompt)
                    self._emit_reply(f"⚡ [LRU Cache 命中]\n{cached}")
                    return

            # 2. 產生任務計畫（先完成記憶檢索與規劃，再寫入本輪使用者訊息，避免倒排索引回傳自己）
            plan_data = self._generate_plan(self.user_prompt)
            self.memory.record_turn("user", self.user_prompt)

            if self._cancelled:
                return

            tasks = plan_data.get("tasks") or []
            if not isinstance(tasks, list):
                tasks = []
            direct_reply = str(plan_data.get("reply") or "")
            briefing_payload = plan_data.get("briefing")
            pet_state_override = plan_data.get("pet_state")
            pet_form_override = plan_data.get("pet_form")
            plan_cacheable = bool(plan_data.get("cacheable", True))

            if isinstance(briefing_payload, dict):
                keep_custom_state = True
                if direct_reply:
                    self.memory.record_turn("assistant", direct_reply)
                    self.signals.chat_reply.emit("AI 助手", direct_reply)
                self.signals.daily_briefing_ready.emit(briefing_payload)
                return

            if not tasks:
                reply_text = (
                    direct_reply
                    or self._try_ai_handoff(self.user_prompt)
                    or (f"我收到你的訊息了：「{self.user_prompt}」")
                )
                if cacheable and plan_cacheable:
                    self.memory.lru_cache.put(normalized_prompt, reply_text)
                self._emit_reply(reply_text)
                if pet_form_override:
                    keep_custom_state = True
                    self.signals.pet_form_changed.emit(str(pet_form_override))
                elif pet_state_override:
                    keep_custom_state = True
                    self.signals.pet_state_changed.emit(str(pet_state_override))
                return

            # 3. 執行 DAG 拓撲排序確保複合指令順序且無死鎖
            ordered_tasks = DAGPlanner.topological_sort(tasks)
            execution_logs: list[str] = []
            failed_task_ids: set[str] = set()
            unhandled_notes: list[str] = []
            had_succeeded_step = False
            had_user_cancel_or_preview_stop = False
            merged_briefing: dict[str, Any] = {}
            summary_parts: list[str] = []
            pending_news_broadcast: dict[str, Any] | None = None

            for step in ordered_tasks:
                if self._cancelled:
                    return

                task_id = str(step.get("id", ""))
                tool_name = str(step.get("tool", ""))
                raw_args = step.get("args")
                args = raw_args if isinstance(raw_args, dict) else {}

                raw_deps = step.get("depends_on") or []
                if isinstance(raw_deps, str):
                    raw_deps = [raw_deps]
                if any(str(dep) in failed_task_ids for dep in raw_deps):
                    failed_task_ids.add(task_id)
                    execution_logs.append("⏭️ 因為前面那個步驟沒執行，接下來的步驟也先幫你跳過囉。")
                    continue

                skill_cls = self.registry.get(tool_name)
                if not skill_cls:
                    failed_task_ids.add(task_id)
                    note = f"系統目前沒有內建「{tool_name}」這項本機工具。"
                    unhandled_notes.append(note)
                    execution_logs.append(f"⚠️ 暫時找不到「{tool_name}」這個工具。")
                    continue

                # 4. 建立單一技能實例並進行高風險安全閥檢查（preview 與後續 execute 共用同一實例以消除 TOCTOU）
                skill_instance = self.invoker.create_skill(skill_cls)
                if skill_cls.risk_level == RiskLevel.HIGH:
                    preview_res = skill_instance.preview(args)
                    if preview_res is not None and not preview_res.success:
                        failed_task_ids.add(task_id)
                        had_user_cancel_or_preview_stop = True
                        execution_logs.append(f"ℹ️ {preview_res.message}")
                        continue

                    self._confirm_event.clear()
                    if preview_res is not None:
                        warning = (
                            f"準備執行檔案整理操作，請先確認搬移預覽：\n\n{preview_res.message}"
                        )
                    else:
                        warning = (
                            f"AI 準備執行高風險工具 [{skill_cls.name}]\n"
                            f"說明：{skill_cls.description}\n"
                            f"參數：{json.dumps(args, ensure_ascii=False)}"
                        )
                    self.signals.request_confirmation.emit(warning)
                    # 背景執行緒暫停，等待使用者點擊同意/拒絕（UI 完全不卡頓）
                    self._confirm_event.wait()

                    if self._cancelled:
                        return

                    if not self._user_approved:
                        failed_task_ids.add(task_id)
                        had_user_cancel_or_preview_stop = True
                        execution_logs.append("👌 沒問題，已經取消這次操作，沒有動到任何檔案喔！")
                        continue

                # 5. 透過 CommandInvoker 執行同一技能實例並（若可復原）推入 Undo Stack
                self.signals.pet_state_changed.emit("thinking")
                res = self.invoker.execute_instance(skill_instance, args)
                icon = "✅" if res.success else "⚠️"
                execution_logs.append(f"{icon} {res.message}")
                if not res.success:
                    failed_task_ids.add(task_id)
                    if skill_cls.risk_level != RiskLevel.HIGH:
                        unhandled_notes.append(f"工具 {tool_name} 回報：{res.message}")
                else:
                    had_succeeded_step = True
                    if isinstance(res.data, dict):
                        if isinstance(res.data.get("news_broadcast"), dict):
                            pending_news_broadcast = dict(res.data["news_broadcast"])
                            pending_news_broadcast["switch_tab"] = True
                        payload = res.data.get("daily_briefing", res.data)
                        if isinstance(payload, dict) and (
                            "stocks" in payload or "schedule" in payload
                        ):
                            if isinstance(payload.get("stocks"), list):
                                merged_briefing.setdefault("stocks", []).extend(payload["stocks"])
                            if isinstance(payload.get("schedule"), list):
                                merged_briefing["schedule"] = payload["schedule"]
                            if payload.get("summary"):
                                summary_parts.append(str(payload["summary"]))
                            if "switch_tab" in payload and not payload["switch_tab"]:
                                merged_briefing.setdefault("switch_tab", False)
                            else:
                                merged_briefing["switch_tab"] = True

            # 若本機工具不支援或無法處理使用者的問題，直接交給 Gemini AI 用自然對話處理回應！
            if (
                unhandled_notes
                and not had_succeeded_step
                and not had_user_cancel_or_preview_stop
                and pending_news_broadcast is None
                and not merged_briefing
            ):
                ai_fallback = self._try_ai_handoff(
                    self.user_prompt, context_note="；".join(unhandled_notes)
                )
                if ai_fallback:
                    self._emit_reply(ai_fallback)
                    return

            # 單次呼叫策略：直接結合 Gemini 的自然開場回覆與人性化工具結果，省去第 2 次 API 往返（速度加倍）
            final_text = "\n".join(execution_logs)
            if direct_reply:
                final_text = f"{direct_reply}\n\n{final_text}"

            self._emit_reply(final_text)

            if pending_news_broadcast is not None:
                keep_custom_state = True
                self.signals.news_broadcast_ready.emit(pending_news_broadcast)
            if merged_briefing:
                if summary_parts:
                    merged_briefing["summary"] = " ｜ ".join(summary_parts)
                keep_custom_state = True
                self.signals.daily_briefing_ready.emit(merged_briefing)
            elif pending_news_broadcast is None and not failed_task_ids and execution_logs:
                # 任務圓滿完成時小精靈開心慶祝一下（會由馬可夫鏈自動回歸待機）
                keep_custom_state = True
                self.signals.pet_state_changed.emit("happy")

        except Exception as exc:
            if not self._cancelled:
                self._emit_reply(f"⚠️ 執行過程發生錯誤：{exc}")
        finally:
            if not self._cancelled and not keep_custom_state:
                self.signals.pet_state_changed.emit("idle")

    def _emit_reply(self, message: str):
        self.memory.record_turn("assistant", message)
        self.signals.chat_reply.emit("AI 助手", message)

    # ---------------- LLM 規劃器、自由問答直通與離線備援 ----------------
    def _run_gemini_with_failover(
        self,
        api_key: str,
        invoke_fn: Callable[[str, bool], dict[str, Any]],
        max_total_sec: float = 24.0,
    ) -> tuple[dict[str, Any] | None, Exception | None]:
        """統一處理 9 免費模型智慧輪替、429/503 冷卻跳過、總耗時上限、長連線重建與高峰退避重試"""
        use_vertex = is_vertexai_key(api_key)
        configured = os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL
        raw_candidates = list(dict.fromkeys([configured, *FALLBACK_GEMINI_MODELS]))
        model_candidates = _order_candidates_with_cooldown(raw_candidates)
        deadline = time.monotonic() + max_total_sec

        last_exc: Exception | None = None
        transient_models: list[str] = []
        for idx, model_name in enumerate(model_candidates):
            if self._cancelled:
                return {"reply": "", "tasks": [], "cacheable": False}, None
            if idx > 0 and time.monotonic() >= deadline:
                logger.warning(
                    "Gemini 備援已達總耗時上限 %.1fs，停止繼續嘗試其餘模型", max_total_sec
                )
                break
            try:
                res = invoke_fn(model_name, use_vertex)
                with _GENAI_LOCK:
                    _MODEL_COOLDOWN_UNTIL.pop(model_name, None)
                return res, None
            except Exception as exc:
                last_exc = exc
                logger.warning("Gemini 模型 %s 呼叫失敗：%s", model_name, exc)
                err_text = str(exc)
                err_lower = err_text.lower()
                if any(
                    tok in err_lower
                    for tok in (
                        "remoteprotocolerror",
                        "server disconnected",
                        "connection reset",
                        "connectionreset",
                        "readerror",
                        "eof occurred",
                        "broken pipe",
                    )
                ):
                    _reset_cached_client(api_key, use_vertex)
                    try:
                        res = invoke_fn(model_name, use_vertex)
                        with _GENAI_LOCK:
                            _MODEL_COOLDOWN_UNTIL.pop(model_name, None)
                        return res, None
                    except Exception as retry_exc:
                        last_exc = retry_exc
                        err_text = str(retry_exc)
                        logger.warning("Gemini 重建連線後仍失敗：%s", retry_exc)

                _mark_model_cooldown(model_name, err_text)
                if any(
                    code in err_text for code in ("503", "504", "UNAVAILABLE", "DEADLINE_EXCEEDED")
                ):
                    transient_models.append(model_name)

                if ("401" in err_text or "403" in err_text) and not os.getenv(
                    "GOOGLE_GENAI_USE_VERTEXAI", ""
                ).strip():
                    try:
                        return invoke_fn(model_name, not use_vertex), None
                    except Exception:
                        pass
                    break

        if transient_models and not self._cancelled and time.monotonic() < deadline:
            time.sleep(0.5)
            for retry_model in transient_models[:2]:
                if self._cancelled or time.monotonic() >= deadline:
                    break
                try:
                    res = invoke_fn(retry_model, use_vertex)
                    with _GENAI_LOCK:
                        _MODEL_COOLDOWN_UNTIL.pop(retry_model, None)
                    return res, None
                except Exception as exc:
                    last_exc = exc
                    logger.warning("Gemini 高峰退避重試 %s 失敗：%s", retry_model, exc)

        return None, last_exc

    def _build_schedule_report_plan(
        self, prompt: str, api_key: str, genai_ready: bool
    ) -> dict[str, Any]:
        """唯讀匯報使用者目前排好的每日行程：絕不改動或重排原行程，並確保永遠快速回覆！"""
        rows = self._load_current_schedule_rows()
        base_report = ScheduleOptimizer.format_schedule_report(rows, is_view_only=True)
        if genai_ready and api_key:
            schedule_text = "\n".join(
                f"- {r['time']}｜{r['task']}（{r['priority']}）" for r in rows
            )
            context_note = (
                "使用者想聽你匯報他目前已經排好的今日行程表。"
                "請完全照以下真實行程表，用溫暖親切的台灣朋友語氣幫他逐條匯報並貼心提醒現在／下一個時段，"
                f"絕對不要擅自新增、刪改或重新安排行程：\n{schedule_text}"
            )
            result, _ = self._run_gemini_with_failover(
                api_key,
                lambda model_name, uv: self._call_gemini_direct_chat(
                    api_key,
                    prompt,
                    model_name=model_name,
                    use_vertex=uv,
                    context_note=context_note,
                ),
                max_total_sec=10.0,
            )
            if result and str(result.get("reply") or "").strip():
                result["cacheable"] = False
                result["pet_state"] = "happy"
                return result
        return {
            "reply": base_report,
            "tasks": [],
            "cacheable": False,
            "pet_state": "happy",
        }

    def _try_ai_handoff(self, prompt: str, context_note: str = "") -> str | None:
        """當本機工具不支援或無法回答時，直接轉交 Gemini 自由對話模式產出自然解答"""
        if self._cancelled:
            return None
        _load_dotenv_if_present()
        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        genai_mod, _ = _get_genai()
        if genai_mod is None or not api_key:
            return None

        result, _ = self._run_gemini_with_failover(
            api_key,
            lambda model_name, uv: self._call_gemini_direct_chat(
                api_key,
                prompt,
                model_name=model_name,
                use_vertex=uv,
                context_note=context_note,
            ),
        )
        if result and str(result.get("reply") or "").strip():
            return str(result["reply"]).strip()
        return None

    def _generate_plan(self, prompt: str) -> dict[str, Any]:
        _load_dotenv_if_present()

        # help / 系統狀態等本地診斷指令直接由本地即時回覆，不消耗 API 額度
        local_builtin = self._offline_planner.plan_builtin_only(prompt)
        if local_builtin is not None:
            return local_builtin

        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        genai_mod, _ = _get_genai()

        # 專為「匯報／查看今天行程」打造的唯讀快車道：保證讀取真實行程、絕不覆蓋重排、永不失聯！
        if self._is_schedule_report_query(prompt):
            return self._build_schedule_report_plan(prompt, api_key, genai_mod is not None)

        if genai_mod is not None and api_key:
            # 沒有命中任何本機工具或精靈指令線索時，直接走純 AI 自由回答通道（更快、不卡 JSON、什麼問題都能答！）
            if not self._might_need_local_tool(prompt):
                result, last_exc = self._run_gemini_with_failover(
                    api_key,
                    lambda model_name, uv: self._call_gemini_direct_chat(
                        api_key, prompt, model_name=model_name, use_vertex=uv
                    ),
                )
            else:
                result, last_exc = self._run_gemini_with_failover(
                    api_key,
                    lambda model_name, uv: self._call_gemini_planner(
                        api_key, prompt, model_name=model_name, use_vertex=uv
                    ),
                )

            if result is not None:
                return result

            logger.warning("Gemini 全部候選模型均失敗，自動降級為本地規則引擎：%s", last_exc)
            fallback = self._local_fallback_planner(prompt)
            fallback["reply"] = (
                f"⚠️（Gemini 暫時忙碌或連線異常，先切離線備援：{last_exc}）\n{fallback.get('reply', '')}"
            )
            fallback["cacheable"] = False
            return fallback

        return self._local_fallback_planner(prompt)

    @staticmethod
    def _build_safety_settings(genai_types: Any) -> list[Any] | None:
        """將安全過濾設為僅攔截高度危害內容，避免「想戒色」等日常自我成長與閒聊被誤擋"""
        if genai_types is None:
            return None
        try:
            threshold = genai_types.HarmBlockThreshold.BLOCK_ONLY_HIGH
            categories = (
                genai_types.HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT,
                genai_types.HarmCategory.HARM_CATEGORY_HARASSMENT,
                genai_types.HarmCategory.HARM_CATEGORY_HATE_SPEECH,
                genai_types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT,
            )
            return [
                genai_types.SafetySetting(category=cat, threshold=threshold) for cat in categories
            ]
        except AttributeError:
            return None

    @staticmethod
    def _extract_response_text(response: Any) -> tuple[str, str]:
        """安全讀取 Gemini 回應文字與 finish_reason，避免被安全濾網攔截時拋例外誤判為斷線"""
        finish_reason = ""
        try:
            candidates = getattr(response, "candidates", None) or []
            if candidates:
                finish_reason = str(getattr(candidates[0], "finish_reason", "") or "")
        except Exception:
            finish_reason = ""

        try:
            raw = (response.text or "").strip()
        except ValueError:
            raw = ""
        return raw, finish_reason

    @staticmethod
    def _parse_planner_json(raw: str) -> dict[str, Any]:
        """寬容解析規劃器 JSON；若格式微瑕則回退為純文字回覆，絕不誤報成 Gemini 斷線"""
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if not match:
            return {"reply": raw, "tasks": []}
        snippet = match.group(0)
        try:
            parsed = json.loads(snippet, strict=False)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            reply_match = re.search(r'"reply"\s*:\s*"((?:\\.|[^"\\])*)"', snippet, re.DOTALL)
            if reply_match:
                try:
                    extracted = json.loads(f'"{reply_match.group(1)}"', strict=False)
                    return {"reply": str(extracted), "tasks": []}
                except json.JSONDecodeError:
                    return {"reply": reply_match.group(1), "tasks": []}
        return {"reply": raw, "tasks": []}

    def _build_memory_context(self, prompt: str) -> tuple[str, list[tuple[int, str]]]:
        """整理精簡近期對話與倒排索引召回紀錄，供規劃器與自由問答共用"""
        trimmed_recent = [
            {
                "role": item["role"],
                "content": (
                    item["content"][:160] + "…" if len(item["content"]) > 160 else item["content"]
                ),
            }
            for item in self.memory.short_term.get_recent()[-6:]
        ]
        recent_chat = json.dumps(trimmed_recent, ensure_ascii=False)
        recalled = [
            (s, doc[:140] + "…" if len(doc) > 140 else doc)
            for s, doc in self.memory.inverted_index.search(prompt, top_k=2)
        ]
        return recent_chat, recalled

    @staticmethod
    def _format_local_clock() -> str:
        """讀取本機電腦即時系統時間與時區，確保 Gemini 隨時掌握正確的電腦時間"""
        now = datetime.now().astimezone()
        weekdays = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")
        utc_offset = now.strftime("%z")
        tz_label = (
            f"UTC{utc_offset[:3]}:{utc_offset[3:]}"
            if len(utc_offset) == 5
            else (now.tzname() or "本機時區")
        )
        return (
            f"{now.year}-{now.month:02d}-{now.day:02d}（{weekdays[now.weekday()]}）"
            f"{now.hour:02d}:{now.minute:02d}:{now.second:02d}（{tz_label}）"
        )

    def _call_gemini_direct_chat(
        self,
        api_key: str,
        prompt: str,
        model_name: str = DEFAULT_GEMINI_MODEL,
        use_vertex: bool | None = None,
        context_note: str = "",
    ) -> dict[str, Any]:
        """自由問答直通模式（無 JSON 格式包袱）：任何知識、疑難雜症、寫作、生活建議或本機工具辦不到的事都直接由 AI 完整回答"""
        if use_vertex is None:
            use_vertex = is_vertexai_key(api_key)
        client, genai_types = _get_cached_client(api_key, use_vertex)
        if client is None:
            raise RuntimeError("google-genai 尚未安裝")

        recent_chat, recalled = self._build_memory_context(prompt)
        local_clock = self._format_local_clock()
        note_block = (
            f"\n補充說明（不要照念錯誤碼，請自然銜接並直接給使用者有幫助的替代解法或解答）：{context_note}"
            if context_note
            else ""
        )
        chat_prompt = (
            "你是一個住在使用者桌面右下角的「桌面 AI 小精靈夥伴」。\n"
            f"本機電腦目前真實時間：{local_clock}\n"
            "個性與回覆原則：\n"
            "- 用自然、親切、有溫度的繁體中文直接回答，像聰明又靠得住的台灣朋友，絕不要官腔或報程式內部術語。\n"
            "- 凡是涉及現在幾點、今天幾號、星期幾、距離某時間還有多久或目前行程進度，一律直接依據上方提供的「本機電腦目前真實時間」回答，絕對不要說你讀不到電腦時間。\n"
            "- 無論使用者問什麼問題（生活煩惱、知識科普、學習解題、寫作翻譯、程式除錯、美食旅遊或閒聊），都直接給出具體、有幫助且易讀的解答。\n"
            "- 適度使用條列重點與少量表情符號，不要回傳 JSON。\n"
            f"近期對話上下文：{recent_chat}\n"
            f"相關對話索引：{recalled}{note_block}\n\n"
            f"使用者說：{prompt}"
        )

        config = None
        if genai_types is not None:
            safety_settings = self._build_safety_settings(genai_types)
            if safety_settings:
                config = genai_types.GenerateContentConfig(safety_settings=safety_settings)

        response = client.models.generate_content(
            model=model_name,
            contents=chat_prompt,
            config=config,
        )
        raw, finish_reason = self._extract_response_text(response)
        if not raw:
            if any(
                tag in finish_reason.upper()
                for tag in ("SAFETY", "PROHIBITED", "BLOCKLIST", "SPII")
            ):
                return {
                    "reply": "這個話題不小心踩到 AI 安全濾網了～換個輕鬆一點的說法再跟我聊聊吧 😊",
                    "tasks": [],
                    "cacheable": False,
                }
            return {
                "reply": "我剛剛有點分心沒聽清楚，可以再跟我說一次嗎？",
                "tasks": [],
                "cacheable": False,
            }
        return {"reply": raw, "tasks": []}

    def _call_gemini_planner(
        self,
        api_key: str,
        prompt: str,
        model_name: str = DEFAULT_GEMINI_MODEL,
        use_vertex: bool | None = None,
    ) -> dict[str, Any]:
        if use_vertex is None:
            use_vertex = is_vertexai_key(api_key)
        client, genai_types = _get_cached_client(api_key, use_vertex)
        if client is None:
            raise RuntimeError("google-genai 尚未安裝")

        tools_json = json.dumps(self.registry.list_schemas(), ensure_ascii=False)
        recent_chat, recalled = self._build_memory_context(prompt)
        local_clock = self._format_local_clock()
        schedule_ctx = ""
        if any(k in prompt for k in ("行程", "排程", "待辦", "時間表")):
            cur_rows = self._load_current_schedule_rows()
            schedule_ctx = "\n使用者目前已存的今日行程表：\n" + "\n".join(
                f"  - {r['time']}｜{r['task']}（{r['priority']}）" for r in cur_rows
            )

        system_instruction = f"""
你是一個住在使用者桌面右下角的「桌面 AI 小精靈夥伴」。
本機電腦目前真實時間：{local_clock}
個性設定：
- 說話自然、親切、有溫度，像聰明又貼心的台灣朋友，不要官腔或過度制式，也不要動不動報出程式內部名稱（像 DAG、tool name）。
- 凡涉及現在幾點、今天日期、星期幾或距離某行程還有多久，一律直接依據上方提供的「本機電腦目前真實時間」回答，絕對不要說讀不到電腦時間。
- 適度使用生活化語氣與少量可愛表情符號，回答直接有重點。
- 遇到超出內建工具範圍或你不確定該用哪個工具的問題，一律直接由你本人回答！把 tasks 留空 []，在 reply 給出完整有幫助的解答，絕對不要說「沒有這個工具」或推託不會。
- 安排每日行程時請貼近真實生活（讀書、工作、吃飯、休息、運動、休閒），除非使用者提到寫程式，否則不要塞滿寫程式任務。

目前可用工具清單：{tools_json}
近期對話上下文：{recent_chat}
相關對話索引：{recalled}{schedule_ctx}

請根據使用者的話決定要自然聊天，或呼叫一個／多個工具完成任務，並嚴格只回傳純 JSON（不可加任何額外文字）：
{{
  "reply": "溫暖自然的繁體中文回覆（若不需呼叫工具，這裡就是完整回答）",
  "tasks": [
    {{"id": "t1", "tool": "工具名稱", "args": {{}}, "depends_on": []}}
  ],
  "pet_state": null,
  "pet_form": null
}}
規則：
- 【重要】單純聊天、閒聊、問知識、分享心情、吐苦水或詢問自我成長／生活建議時，tasks 必須保持空陣列 []，千萬不要擅自呼叫行程表或其他工具！把溫暖且有幫助的回答直接寫在 reply 即可。
- 只有在使用者「明確要求」執行功能時才填入 tasks：
  • 要新增／移除／查看關注股票或嫌簡報股票太少時 → manage_watchlist。
  • 要看今日新聞、抓取 Google News RSS 新聞或關鍵字新聞時 → daily_news_broadcast（可設 ticker: true 啟動小精靈跑馬燈）。
  • 行程規則（嚴格遵守，絕不可隨意覆蓋使用者排好的行程！）：
    - 使用者只是「匯報／查看／問今天有什麼行程」→ tasks 留空 [] 直接依上方已存行程表回答，或呼叫 optimize_daily_schedule 且 mode="view"（絕對不要填 custom_tasks！）。
    - 使用者說要「新增／加入某件待辦」→ 呼叫 optimize_daily_schedule 且 mode="append"，只放新增項目並保留原本行程（有指定時間就填 start_time 如 "14:30"）。
    - 只有在使用者「明確要求全部重新排／覆蓋原本行程」時才用 mode="replace"；說「重設／恢復預設」時用 mode="reset"。
  • 要連結／同步 Google 日曆、把行程加到 Google 日曆或匯出 .ics 時 → google_calendar（action: "sync" | "add_web" | "export_ics" | "open"）。
  • 明確要求整理桌面或資料夾時 → organize_files（支援 target_dir / mode / categories / extensions）。
- 若使用者想跟精靈互動，可將 pet_state 設為 "patrol"、"sleeping"、"idle"、"happy"、"playing" 或 "eating"；想變換造型可將 pet_form 設為 "assistant"、"cat"、"bunny"、"chick"、"ghost" 或 "random"；否則皆為 null。
"""
        config = None
        if genai_types is not None:
            config_kwargs: dict[str, Any] = {}
            # Gemma 4 系列不支援強制 JSON MIME，改由 _parse_planner_json 寬容擷取 JSON
            if not model_name.lower().startswith("gemma"):
                config_kwargs["response_mime_type"] = "application/json"
            safety_settings = self._build_safety_settings(genai_types)
            if safety_settings:
                config_kwargs["safety_settings"] = safety_settings
            if config_kwargs:
                config = genai_types.GenerateContentConfig(**config_kwargs)

        response = client.models.generate_content(
            model=model_name,
            contents=f"{system_instruction}\n\n使用者說：{prompt}",
            config=config,
        )
        raw, finish_reason = self._extract_response_text(response)
        if not raw:
            if any(
                tag in finish_reason.upper()
                for tag in ("SAFETY", "PROHIBITED", "BLOCKLIST", "SPII")
            ):
                return {
                    "reply": "這個話題不小心踩到 AI 安全濾網了～換個輕鬆一點的說法再跟我聊聊吧 😊",
                    "tasks": [],
                    "cacheable": False,
                }
            return {
                "reply": "我剛剛有點分心沒聽清楚，可以再跟我說一次嗎？",
                "tasks": [],
                "cacheable": False,
            }

        return self._parse_planner_json(raw)

    def _local_fallback_planner(self, prompt: str) -> dict[str, Any]:
        """無 API Key 時交由強化版 OfflinePlanner 進行對答與任務規劃"""
        return self._offline_planner.plan(prompt)


class _UiSnapshotSkill(BaseSkill):
    """封裝 GUI 分頁按鈕造成的行程／自選股快照異動，讓聊天室 Undo/Redo 與介面操作保持完全一致"""

    name = "_ui_snapshot"
    description = "GUI 狀態異動快照"

    def __init__(
        self,
        kind: str,
        store: UserPreferencesStore,
        before_state: Any,
        after_state: Any,
    ):
        self._kind = kind
        self._store = store
        self._before = before_state
        self._after = after_state

    def _apply(self, target_state: Any, action_word: str) -> SkillResult:
        if self._kind == "schedule":
            records = [dict(x) for x in target_state] if isinstance(target_state, list) else []
            self._store.save_custom_tasks(records)
            opt = ScheduleOptimizer()
            rows = opt.optimize_daily_schedule(opt.tasks_from_records(records, prefix="u"))
            return SkillResult(
                True,
                f"已{action_word}每日行程變更（目前共 {len(rows)} 個時段）。",
                data={
                    "summary": f"已{action_word}每日行程表（共 {len(rows)} 個時段）",
                    "schedule": rows,
                    "switch_tab": True,
                },
            )
        wl = list(target_state) if isinstance(target_state, list) else []
        self._store.save_watchlist(wl)
        stock_rows = StockAnalyzer().analyze_watchlist(wl)
        return SkillResult(
            True,
            f"已{action_word}自選股清單變更（目前共 {len(wl)} 檔股票）。",
            data={
                "summary": f"已{action_word}自選股清單（共 {len(wl)} 檔）",
                "stocks": stock_rows,
            },
        )

    def execute(self, params: dict[str, Any]) -> SkillResult:
        return self._apply(self._after, "重做")

    def undo(self) -> SkillResult:
        return self._apply(self._before, "復原")


class _UndoRedoWorker(QThread):
    """在背景執行緒執行 Undo / Redo（避免檔案搬移或自選股網路抓取卡死 Qt 主執行緒）"""

    result_ready = pyqtSignal(str, object)  # ty: ignore[missing-argument]

    def __init__(self, invoker: CommandInvoker, is_undo: bool):
        super().__init__()
        self._invoker = invoker
        self._is_undo = is_undo
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        res = self._invoker.undo_last() if self._is_undo else self._invoker.redo_last()
        if not self._cancelled:
            self.result_ready.emit("↩️" if self._is_undo else "↪️", res)


class AgentController(QObject):
    """主執行緒控制器：負責對接 SignalBridge 並管理 QThread 生命週期"""

    def __init__(
        self,
        signals: SignalBridge,
        briefing_provider: Callable[[], dict[str, Any]] | None = None,
        invoker: CommandInvoker | None = None,
        hydrated_commands: Iterable[tuple[BaseSkill, dict[str, Any]]] | None = None,
        skill_factory: Callable[[type[BaseSkill]], BaseSkill] | None = None,
    ):
        super().__init__()
        self.signals = signals
        self.briefing_provider = briefing_provider
        self.registry = SkillRegistry("skills")
        self.registry.discover()
        self.invoker = (
            invoker
            if invoker is not None
            else CommandInvoker(
                hydrated_commands=hydrated_commands,
                skill_factory=skill_factory,
            )
        )
        self.memory = MemoryManager()
        self._active_worker: QThread | None = None
        self._last_user_prompt: str | None = None

        # 綁定組員 A 傳來的事件訊號
        self.signals.user_sent_message.connect(self.handle_user_message)
        self.signals.user_requested_undo.connect(self.handle_undo)
        self.signals.user_requested_redo.connect(self.handle_redo)
        self.signals.confirmation_responded.connect(self.handle_confirm_response)
        self.signals.ui_mutation_recorded.connect(self.record_ui_mutation)

    def record_ui_mutation(self, kind: str, store: Any, before_state: Any, after_state: Any):
        """接收 GUI 分頁手動增刪改紀錄並推入 CommandInvoker，確保按下復原時不會洗掉介面新增的項目"""
        if isinstance(store, UserPreferencesStore) and before_state != after_state:
            cmd = _UiSnapshotSkill(kind, store, before_state, after_state)
            self.invoker.push_executed(cmd)

    def _start_worker(self, prompt: str, bypass_cache: bool = False):
        worker = AgentWorker(
            user_prompt=prompt,
            signals=self.signals,
            registry=self.registry,
            invoker=self.invoker,
            memory=self.memory,
            briefing_provider=self.briefing_provider,
            bypass_cache=bypass_cache,
        )
        worker.finished.connect(lambda w=worker: self._cleanup_worker(w))
        self._active_worker = worker
        worker.start()

    def _sync_ui_from_skill_data(self, data: Any):
        if isinstance(data, dict) and ("stocks" in data or "schedule" in data):
            self.signals.daily_briefing_ready.emit(data)

    def handle_user_message(self, prompt: str):
        if self._active_worker and self._active_worker.isRunning():
            self.signals.chat_reply.emit("AI 助手", "⏳ 上一個任務還在執行中，請稍候再下達新指令。")
            return

        cleaned = prompt.strip().lower()
        if cleaned in ("復原", "復原上一步", "undo"):
            self.handle_undo()
            return
        if cleaned in ("重做", "重做上一步", "redo"):
            self.handle_redo()
            return
        if cleaned in ("再試一次", "重新執行", "重跑", "retry"):
            self._rerun_last_command()
            return

        self._last_user_prompt = prompt.strip()
        self._start_worker(prompt)

    def _rerun_last_command(self):
        if not self._last_user_prompt:
            self.signals.chat_reply.emit("AI 助手", "ℹ️ 目前還沒有上一句可以重新接收執行的指令喔！")
            return
        last_cmd = self._last_user_prompt
        self.signals.chat_reply.emit("AI 助手", f"↪️ 正在重新接收並執行上一句指令：「{last_cmd}」…")
        self._start_worker(last_cmd, bypass_cache=True)

    def handle_confirm_response(self, approved: bool):
        if isinstance(self._active_worker, AgentWorker) and self._active_worker.isRunning():
            self._active_worker.set_confirm_result(approved)

    def _on_undo_redo_finished(self, prefix_icon: str, res: SkillResult):
        icon = prefix_icon if res.success else "ℹ️"
        self.signals.chat_reply.emit("AI 助手", f"{icon} {res.message}")
        if res.success:
            self._sync_ui_from_skill_data(res.data)
        self.signals.pet_state_changed.emit("happy" if res.success else "idle")

    def _run_undo_or_redo(self, is_undo: bool, run_async: bool = True):
        if self._active_worker and self._active_worker.isRunning():
            action = "復原" if is_undo else "重做"
            self.signals.chat_reply.emit("AI 助手", f"⏳ 任務執行中，請等待完成後再{action}。")
            return
        if not run_async:
            res = self.invoker.undo_last() if is_undo else self.invoker.redo_last()
            self._on_undo_redo_finished("↩️" if is_undo else "↪️", res)
            return
        self.signals.pet_state_changed.emit("thinking")
        worker = _UndoRedoWorker(self.invoker, is_undo=is_undo)
        worker.result_ready.connect(self._on_undo_redo_finished)
        worker.finished.connect(lambda w=worker: self._cleanup_worker(w))
        self._active_worker = worker
        worker.start()

    def handle_undo(self, run_async: bool = True):
        self._run_undo_or_redo(is_undo=True, run_async=run_async)

    def handle_redo(self, run_async: bool = True):
        if self._active_worker and self._active_worker.isRunning():
            self.signals.chat_reply.emit("AI 助手", "⏳ 任務執行中，請等待完成後再重做。")
            return
        if self.invoker.redo_count > 0:
            self._run_undo_or_redo(is_undo=False, run_async=run_async)
            return
        # 若 Redo Stack 為空（沒有剛復原的操作），則自動重新接收並再次執行上一句指令！
        self._rerun_last_command()

    def prewarm_async(self):
        """視窗顯示後在背景執行緒靜默預熱 Gemini SDK 與連線池，讓第一句對話零冷啟動等待"""

        def _warm():
            _load_dotenv_if_present()
            api_key = os.getenv("GEMINI_API_KEY", "").strip()
            if api_key:
                _get_cached_client(api_key, is_vertexai_key(api_key))

        threading.Thread(target=_warm, name="GeminiPrewarmThread", daemon=True).start()

    def shutdown(self):
        """程式結束前安全停止背景執行緒"""
        worker = self._active_worker
        if worker and worker.isRunning():
            cancel_fn = getattr(worker, "cancel", None)
            if callable(cancel_fn):
                cancel_fn()
            worker.wait(3000)
        self._active_worker = None

    def _cleanup_worker(self, worker: QThread):
        if self._active_worker is worker:
            self._active_worker = None
        worker.deleteLater()
