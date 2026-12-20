"""核心演算法與資料結構自動化單元測試（支援 `python test_algorithms.py` 或 `python -m unittest`）"""

import ast
import os
import random
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import patch

from agent.dag_planner import DAGPlanner
from agent.invoker import CommandInvoker
from agent.memory import CircularChatQueue, InvertedIndex, LRUCache, MemoryManager
from agent.offline_planner import OfflinePlanner
from agent.registry import SkillRegistry
from agent.worker import AgentWorker
from analytics.google_calendar import GoogleCalendarSync
from analytics.news_fetcher import NewsAnalyzer, NewsArticle
from analytics.schedule_optimizer import ScheduleOptimizer, TaskItem
from analytics.stock_analyzer import MinMaxSegmentTree, StockAnalyzer
from analytics.user_store import UserPreferencesStore
from core.base_skill import BaseSkill, SkillResult
from skills.os_organize_files import OrganizeFilesSkill
from skills.skill_google_calendar import GoogleCalendarSkill
from skills.skill_news_broadcast import DailyNewsBroadcastSkill
from skills.skill_schedule import DailyScheduleSkill

PROJECT_ROOT = Path(__file__).resolve().parent


class TestMinMaxSegmentTree(unittest.TestCase):
    """線段樹：O(N) 建樹與 O(log N) 區間極值查詢"""

    def test_empty_and_invalid_ranges(self):
        empty_tree = MinMaxSegmentTree([])
        self.assertEqual(empty_tree.query(0, 0), (0.0, 0.0))

        single = MinMaxSegmentTree([42.5])
        self.assertEqual(single.query(0, 0), (42.5, 42.5))
        self.assertEqual(single.query(-5, 10), (42.5, 42.5))
        self.assertEqual(single.query(3, 1), (0.0, 0.0))

    def test_exhaustive_matches_bruteforce(self):
        rng = random.Random(2026)
        prices = [round(rng.uniform(-50.0, 1500.0), 2) for _ in range(40)]
        tree = MinMaxSegmentTree(prices)
        n = len(prices)

        for left in range(n):
            for right in range(left, n):
                expected = (min(prices[left : right + 1]), max(prices[left : right + 1]))
                self.assertEqual(tree.query(left, right), expected)

    def test_clamped_out_of_bounds(self):
        prices = [100.0, 95.0, 120.0, 80.0, 110.0]
        tree = MinMaxSegmentTree(prices)
        self.assertEqual(tree.query(-10, 2), (95.0, 120.0))
        self.assertEqual(tree.query(2, 99), (80.0, 120.0))


class TestStockSlidingWindowAndDP(unittest.TestCase):
    """股市滑動視窗均線 O(N) 與動態規劃（最大回撤／單次最佳買賣）O(N)"""

    def test_sliding_window_edge_cases(self):
        self.assertEqual(StockAnalyzer.moving_average_sliding_window([10.0, 20.0], 0), [])
        self.assertEqual(StockAnalyzer.moving_average_sliding_window([10.0, 20.0], -3), [])
        self.assertEqual(StockAnalyzer.moving_average_sliding_window([10.0, 20.0], 5), [])
        self.assertEqual(StockAnalyzer.moving_average_sliding_window([10.0, 20.0], 1), [10.0, 20.0])
        self.assertEqual(StockAnalyzer.moving_average_sliding_window([10.0, 20.0], 2), [15.0])

    def test_sliding_window_matches_naive(self):
        rng = random.Random(7)
        prices = [round(rng.uniform(50.0, 1200.0), 2) for _ in range(80)]
        for k in (5, 10, 20):
            got = StockAnalyzer.moving_average_sliding_window(prices, k)
            expected = [round(sum(prices[i : i + k]) / k, 2) for i in range(len(prices) - k + 1)]
            self.assertEqual(len(got), len(expected))
            for g, e in zip(got, expected, strict=True):
                # 滑動加減法在 .xx5 邊界可能與重新加總有 1e-13 浮點進位差（±0.01）
                self.assertAlmostEqual(g, e, delta=0.011)

    def test_max_drawdown_dp_edge_and_randomized(self):
        self.assertEqual(StockAnalyzer.calc_max_drawdown_dp([]), (0.0, 0, 0))
        self.assertEqual(StockAnalyzer.calc_max_drawdown_dp([100.0]), (0.0, 0, 0))
        # 單調上漲應無回撤
        self.assertEqual(StockAnalyzer.calc_max_drawdown_dp([10.0, 20.0, 30.0, 40.0]), (0.0, 0, 0))
        # 明確已知回撤：200 -> 100 = 50%
        self.assertEqual(
            StockAnalyzer.calc_max_drawdown_dp([100.0, 200.0, 150.0, 100.0, 180.0]),
            (50.0, 1, 3),
        )

        # 與 O(N^2) 暴力解交叉比對
        rng = random.Random(99)
        prices = [round(rng.uniform(20.0, 500.0), 2) for _ in range(60)]
        got_dd, got_hi, got_lo = StockAnalyzer.calc_max_drawdown_dp(prices)
        best_dd = 0.0
        for i in range(len(prices)):
            for j in range(i, len(prices)):
                dd = (prices[i] - prices[j]) / prices[i]
                best_dd = max(best_dd, dd)
        self.assertEqual(got_dd, round(best_dd * 100.0, 2))
        self.assertLessEqual(got_hi, got_lo)

    def test_best_buy_sell_dp_edge_and_randomized(self):
        self.assertEqual(StockAnalyzer.best_buy_sell_dp([]), (0.0, 0, 0))
        self.assertEqual(StockAnalyzer.best_buy_sell_dp([100.0]), (0.0, 0, 0))
        # 單調下跌無獲利空間
        self.assertEqual(StockAnalyzer.best_buy_sell_dp([100.0, 90.0, 80.0]), (0.0, 0, 0))
        # 50 -> 150 = +200%
        self.assertEqual(
            StockAnalyzer.best_buy_sell_dp([120.0, 50.0, 80.0, 150.0, 140.0]),
            (200.0, 1, 3),
        )

        rng = random.Random(101)
        prices = [round(rng.uniform(20.0, 500.0), 2) for _ in range(60)]
        got_gain, buy_i, sell_i = StockAnalyzer.best_buy_sell_dp(prices)
        best_gain = 0.0
        for i in range(len(prices)):
            for j in range(i, len(prices)):
                gain = (prices[j] - prices[i]) / prices[i]
                best_gain = max(best_gain, gain)
        self.assertEqual(got_gain, round(best_gain * 100.0, 2))
        self.assertLessEqual(buy_i, sell_i)

    def test_invalid_ticker_and_offline_never_fabricate_prices(self):
        """查無代號（如 NOTAREALSTOCK）或離線時必須明確提示失敗，絕不生成隨機假股價或投資建議"""
        StockAnalyzer._price_cache.clear()
        StockAnalyzer._fail_until = 0.0
        analyzer = StockAnalyzer()

        # 1. 離線模式絕不編造假股價
        with patch.dict(os.environ, {"GEMINI_OFFLINE_ONLY": "1"}):
            self.assertEqual(StockAnalyzer.fetch_prices("2330.TW"), [])
            rep_offline = analyzer.analyze_ticker("NOTAREALSTOCK")
            self.assertFalse(rep_offline["ok"])
            self.assertEqual(rep_offline["price"], "無法取得報價")
            self.assertNotIn("偏多續抱", rep_offline["advice"])
            self.assertNotIn("防禦觀望", rep_offline["advice"])

        # 2. 模擬 Yahoo Finance 查無代號（LookupError），不可回傳假價格且不可觸發全域斷網冷卻
        with (
            patch.dict(os.environ, {"GEMINI_OFFLINE_ONLY": "0"}),
            patch.object(
                StockAnalyzer,
                "_fetch_yahoo_chart_prices",
                side_effect=LookupError("Yahoo Finance 查無股票代號「NOTAREALSTOCK」"),
            ),
        ):
            rep_bad = analyzer.analyze_ticker("NOTAREALSTOCK")
            self.assertFalse(rep_bad["ok"])
            self.assertEqual(rep_bad["price"], "無法取得報價")
            self.assertIn("查無股票代號", rep_bad["advice"])
            self.assertEqual(StockAnalyzer._fail_until, 0.0)


class TestScheduleOptimizer(unittest.TestCase):
    """Min-Heap + 拓撲相依 + 固定時段衝突排程器"""

    def setUp(self):
        self.opt = ScheduleOptimizer()

    @staticmethod
    def _find_row(rows: list[dict[str, str]], name: str) -> dict[str, str]:
        for r in rows:
            if r["task"] == name or r["task"].startswith(f"{name} ("):
                return r
        raise AssertionError(f"找不到任務 {name!r}，排程內容：{rows}")

    def test_empty_and_duplicate_id(self):
        self.assertEqual(self.opt.optimize_daily_schedule([]), [])
        with self.assertRaises(ValueError):
            self.opt.optimize_daily_schedule(
                [TaskItem("dup", "任務A", 30), TaskItem("dup", "任務B", 30)]
            )

    def test_time_parsing(self):
        self.assertEqual(ScheduleOptimizer.parse_time_str("08:30"), 8 * 60 + 30)
        self.assertEqual(ScheduleOptimizer.parse_time_str("下午2點半"), 14 * 60 + 30)
        self.assertEqual(ScheduleOptimizer.parse_time_str("晚上7點"), 19 * 60)
        self.assertEqual(ScheduleOptimizer.parse_time_str("凌晨12點"), 0)
        self.assertIsNone(ScheduleOptimizer.parse_time_str("🤖 自動排程"))
        self.assertIsNone(ScheduleOptimizer.parse_time_str("25:99"))

    def test_dependent_task_waits_for_fixed_task_without_blocking_independent_morning(self):
        rows = self.opt.optimize_daily_schedule(
            [
                TaskItem("fix_pm", "下午固定會議", 60, priority=1, start_min=14 * 60),
                TaskItem("dep_after", "整理會議紀錄", 60, priority=1, depends_on=["fix_pm"]),
                TaskItem("indep_am", "回覆信件", 60, priority=2),
            ]
        )
        self.assertEqual(self._find_row(rows, "回覆信件")["time"], "09:00 - 10:00")
        self.assertEqual(self._find_row(rows, "下午固定會議")["time"], "14:00 - 15:00")
        self.assertEqual(self._find_row(rows, "整理會議紀錄")["time"], "15:10 - 16:10")

    def test_multi_dependency_and_lunch_boundary(self):
        rows = self.opt.optimize_daily_schedule(
            [
                TaskItem("am", "上午簡報", 55, priority=1, start_min=11 * 60),
                TaskItem("after_am", "實作回饋", 60, priority=1, depends_on=["am"]),
            ]
        )
        self.assertTrue(any("午餐" in r["task"] and r["time"] == "12:00 - 13:00" for r in rows))
        self.assertEqual(self._find_row(rows, "實作回饋")["time"], "13:00 - 14:00")

    def test_fixed_slot_overlap_and_early_pinned_warning(self):
        overlap = self.opt.optimize_daily_schedule(
            [
                TaskItem("a", "會議A", 60, priority=1, start_min=14 * 60),
                TaskItem("b", "會議B", 60, priority=2, start_min=14 * 60 + 30),
            ]
        )
        self.assertTrue(any("時段重疊" in r["priority"] for r in overlap))

        early_pin = self.opt.optimize_daily_schedule(
            [
                TaskItem("prep", "準備素材", 60, priority=1),
                TaskItem(
                    "meet", "客戶簡報", 60, priority=1, start_min=9 * 60 + 30, depends_on=["prep"]
                ),
                TaskItem("send", "寄出紀錄", 30, priority=1, depends_on=["meet"]),
            ]
        )
        self.assertIn("早於前置任務", self._find_row(early_pin, "客戶簡報")["priority"])
        self.assertEqual(self._find_row(early_pin, "準備素材")["time"], "10:40 - 11:40")
        self.assertEqual(self._find_row(early_pin, "寄出紀錄")["time"], "13:00 - 13:30")

    def test_late_fixed_task_propagates_overflow_transitively(self):
        rows = self.opt.optimize_daily_schedule(
            [
                TaskItem("late", "傍晚會議", 60, priority=1, start_min=17 * 60 + 30),
                TaskItem("b", "撰寫紀要", 30, priority=1, depends_on=["late"]),
                TaskItem("c", "歸檔紀要", 30, priority=1, depends_on=["b"]),
            ]
        )
        self.assertEqual(self._find_row(rows, "撰寫紀要")["time"], "順延至明日")
        self.assertEqual(self._find_row(rows, "歸檔紀要")["time"], "順延至明日")
        self.assertIn("前置任務已順延", self._find_row(rows, "歸檔紀要")["priority"])

    def test_cycle_detection_with_and_without_pinned_task(self):
        pure_cycle = self.opt.optimize_daily_schedule(
            [
                TaskItem("a", "任務A", 30, depends_on=["b"]),
                TaskItem("b", "任務B", 30, depends_on=["a"]),
            ]
        )
        self.assertTrue(any("Cycle Detected" in r["priority"] for r in pure_cycle))

        pinned_cycle = self.opt.optimize_daily_schedule(
            [
                TaskItem("p", "循環固定", 60, start_min=10 * 60, depends_on=["f"]),
                TaskItem("f", "循環彈性", 60, depends_on=["p"]),
            ]
        )
        self.assertFalse(any(r["time"] == "10:00 - 11:00" for r in pinned_cycle))
        self.assertTrue(any("Cycle Detected" in r["priority"] for r in pinned_cycle))


class TestDAGPlanner(unittest.TestCase):
    """DAG Kahn's Algorithm 拓撲排序與死鎖偵測"""

    def test_empty_and_validation(self):
        self.assertEqual(DAGPlanner.topological_sort([]), [])
        with self.assertRaises(ValueError):
            DAGPlanner.topological_sort([{"id": "t1"}, {"id": "t1"}])

    def test_diamond_dag_and_deduplicated_edges(self):
        tasks = [
            {"id": "d", "depends_on": ["b", "c", "b"]},
            {"id": "b", "depends_on": "a"},
            {"id": "c", "depends_on": ["a", "non_existent"]},
            {"id": "a", "depends_on": []},
        ]
        ordered = DAGPlanner.topological_sort(tasks)
        order = [t["id"] for t in ordered]
        self.assertEqual(order[0], "a")
        self.assertEqual(order[-1], "d")
        self.assertEqual(set(order), {"a", "b", "c", "d"})

    def test_cycle_and_self_loop_raise(self):
        with self.assertRaises(ValueError):
            DAGPlanner.topological_sort([{"id": "a", "depends_on": ["a"]}])
        with self.assertRaises(ValueError):
            DAGPlanner.topological_sort(
                [
                    {"id": "a", "depends_on": ["c"]},
                    {"id": "b", "depends_on": ["a"]},
                    {"id": "c", "depends_on": ["b"]},
                ]
            )


class TestMemoryStructures(unittest.TestCase):
    """LRU Cache（Hash Map + 雙向鏈結串列）、Ring Buffer 與 2-gram 倒排索引"""

    def test_lru_cache_eviction_and_recency(self):
        lru = LRUCache(capacity=2)
        self.assertIsNone(lru.get("missing"))
        lru.put("a", 1)
        lru.put("b", 2)
        # 讀取 a 讓 a 變成最新，下一次應淘汰 b
        self.assertEqual(lru.get("a"), 1)
        lru.put("c", 3)
        self.assertIsNone(lru.get("b"))
        self.assertEqual(lru.get("a"), 1)
        self.assertEqual(lru.get("c"), 3)
        # 更新既有 key 不應淘汰其他項目
        lru.put("a", 10)
        self.assertEqual(len(lru), 2)
        self.assertEqual(lru.get("a"), 10)

    def test_lru_cache_thread_safety(self):
        lru = LRUCache(capacity=32)

        def worker(tid: int):
            for i in range(200):
                k = f"k{(tid * 13 + i) % 64}"
                lru.put(k, i)
                lru.get(k)

        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(worker, range(6)))
        self.assertLessEqual(len(lru), 32)

    def test_circular_chat_queue_wraparound(self):
        q = CircularChatQueue(capacity=3)
        for i in range(5):
            q.enqueue("user", f"msg-{i}")
        self.assertEqual(len(q), 3)
        self.assertEqual([m["content"] for m in q.get_recent()], ["msg-2", "msg-3", "msg-4"])

    def test_inverted_index_bilingual_and_recency_tiebreak(self):
        idx = InvertedIndex()
        idx.add_document("昨天看了台積電財報")
        idx.add_document("今天又看了一次台積電與 NVDA 法說")
        idx.add_document("傍晚去河濱公園慢跑")

        hits = idx.search("台積電", top_k=2)
        self.assertEqual(len(hits), 2)
        # 分數相同時優先回傳較新的 doc_id
        self.assertIn("NVDA", hits[0][1])
        self.assertEqual(idx.search("   "), [])


class TestNewsDeduplicationAndTFIDF(unittest.TestCase):
    """近 O(N) 倒排候選索引＋Jaccard 新聞去重、熱詞探勘與 TF-IDF 排序"""

    def test_near_linear_dedup_merges_similar_and_keeps_distinct(self):
        raw = [
            NewsArticle("台積電先進製程產能滿載 AI 晶片需求強勁", "媒體A", "全球財經"),
            NewsArticle("台積電先進製程產能滿載 AI 晶片需求強勁再創新高", "媒體B", "科技趨勢"),
            NewsArticle("美國聯準會最新利率決策出爐 市場聚焦降息時點", "媒體C", "國際局勢"),
            NewsArticle("   ", "空來源", "頭條焦點"),
        ]
        deduped = NewsAnalyzer._deduplicate_and_score_heat(raw)
        self.assertEqual(len(deduped), 2)
        self.assertEqual(deduped[0].heat, 2)
        self.assertEqual(deduped[1].heat, 1)

    def test_tfidf_ranking_and_hot_keywords(self):
        analyzer = NewsAnalyzer()
        articles = [
            NewsArticle("雙北捷運延伸線施工進度超前 通勤族期待", "生活日報", "台灣在地", heat=1),
            NewsArticle(
                "台積電與輝達 NVDA 擴大 AI 伺服器先進封裝合作", "科技新報", "科技趨勢", heat=3
            ),
            NewsArticle("營養師建議上班族每小時起身伸展五分鐘", "健康百科", "生活健康", heat=1),
        ]
        ranked = analyzer._score_articles_tfidf(articles, "台積電 NVDA AI")
        self.assertIn("台積電", ranked[0].title)
        self.assertEqual(analyzer._score_articles_tfidf([], "AI"), [])

        hot = NewsAnalyzer.extract_hot_keywords(articles, top_k=5)
        self.assertTrue(len(hot) > 0)

    def test_offline_rss_never_returns_fake_news(self):
        """離線或無法連線 Google News RSS 時必須回傳空清單並明確標示失敗，不顯示寫死假新聞"""
        NewsAnalyzer._cached_corpus.clear()
        NewsAnalyzer._cache_timestamp = 0.0
        NewsAnalyzer._fail_until = 0.0
        with patch.dict(os.environ, {"GEMINI_OFFLINE_ONLY": "1"}):
            payload = NewsAnalyzer().build_daily_broadcast()
            self.assertFalse(payload["is_live"])
            self.assertEqual(payload["articles"], [])
            self.assertEqual(payload["total_scraped"], 0)
            self.assertIn("離線", payload["error"])
            self.assertIn("假新聞", payload["broadcast_script"])


class _DummyUndoableSkill(BaseSkill):
    name = "dummy_undo"
    description = "test"

    def __init__(self, tag: str = "default"):
        self.tag = tag
        self.undone = False

    def execute(self, params: dict[str, Any]) -> SkillResult:
        return SkillResult(True, f"ran:{self.tag}:{params.get('v')}")

    def undo(self) -> SkillResult:
        self.undone = True
        return SkillResult(True, f"undone:{self.tag}")


class _DummyReadOnlySkill(BaseSkill):
    name = "dummy_readonly"
    description = "test"

    def execute(self, params: dict[str, Any]) -> SkillResult:
        return SkillResult(True, "ok")


class TestCommandInvokerAndDIP(unittest.TestCase):
    """CommandInvoker 雙堆疊復原與 DIP 依賴邊界驗證"""

    def test_undo_redo_and_di_factory(self):
        preloaded = _DummyUndoableSkill(tag="hydrated")
        inv = CommandInvoker(
            hydrated_commands=[(preloaded, {"v": 0})],
            skill_factory=lambda cls: cls(tag="injected") if cls is _DummyUndoableSkill else cls(),
        )
        self.assertEqual(inv.undo_count, 1)

        # 不可復原技能不應污染 Undo Stack
        ro = inv.execute_command(_DummyReadOnlySkill, {})
        self.assertTrue(ro.success)
        self.assertEqual(inv.undo_count, 1)

        # 透過注入工廠建立可復原技能並測試 Undo -> Redo
        r1 = inv.execute_command(_DummyUndoableSkill, {"v": 42})
        self.assertEqual(r1.message, "ran:injected:42")
        self.assertEqual(inv.undo_count, 2)

        u1 = inv.undo_last()
        self.assertTrue(u1.success)
        self.assertEqual(u1.message, "undone:injected")
        self.assertEqual(inv.redo_count, 1)

        rd1 = inv.redo_last()
        self.assertTrue(rd1.success)
        self.assertEqual(rd1.message, "ran:injected:42")
        self.assertEqual(inv.redo_count, 0)

    def test_local_clock_builtin_and_gemini_prompt_injection(self):
        """驗證本機系統時間可即時回覆，且會正確注入 Gemini 提示詞而不被 LRU 快取"""
        from datetime import datetime

        from core.signals import SignalBridge

        reg = SkillRegistry("skills")
        inv = CommandInvoker()
        mem = MemoryManager()
        offline = OfflinePlanner(reg, inv, mem)

        now = datetime.now()
        # 1. 純問時間／日期由本機即時讀取電腦時鐘回覆且不進快取
        for q in ("現在幾點", "現在幾點了？", "今天幾號", "今天星期幾", "time"):
            res = offline.plan_builtin_only(q)
            self.assertIsNotNone(res, f"應由本機即時回覆時間查詢：{q}")
            assert res is not None
            self.assertIn(f"{now.year} 年 {now.month:02d} 月 {now.day:02d} 日", res["reply"])
            self.assertFalse(res.get("cacheable", True))
            self.assertFalse(AgentWorker._is_cacheable(q))

        # 2. 複合時間問題不誤攔截，改交由已注入本機時間的 Gemini 回答
        self.assertIsNone(offline.plan_builtin_only("現在幾點？距離晚上7點吃飯還有多久？"))
        self.assertFalse(AgentWorker._is_cacheable("現在幾點？距離晚上7點吃飯還有多久？"))

        # 3. 驗證 _call_gemini_direct_chat 與 _call_gemini_planner 皆把本機電腦時間注入送往模型的內容
        captured_prompts: list[str] = []

        class _FakeResponse:
            text = '{"reply": "測試回覆", "tasks": []}'
            candidates = ()

        class _FakeModels:
            def generate_content(self, *, model: str, contents: str, config: Any = None):
                captured_prompts.append(contents)
                return _FakeResponse()

        class _FakeClient:
            models = _FakeModels()

        worker = AgentWorker("現在幾點？離 18:00 還有多久", SignalBridge(), reg, inv, mem)
        with patch("agent.worker._get_cached_client", return_value=(_FakeClient(), None)):
            worker._call_gemini_direct_chat("fake-key", "現在幾點？離 18:00 還有多久")
            worker._call_gemini_planner("fake-key", "幫我依現在時間排晚上的行程")

        today_iso = f"{now.year}-{now.month:02d}-{now.day:02d}"
        self.assertEqual(len(captured_prompts), 2)
        for sent in captured_prompts:
            self.assertIn("本機電腦目前真實時間：", sent)
            self.assertIn(today_iso, sent)

    def test_dip_zero_reverse_imports(self):
        """AST 靜態檢查：core/ 與 agent/ 絕不反向 import skills/ 或 ui/"""
        for pkg, forbidden in (
            ("core", {"agent", "analytics", "skills", "ui"}),
            ("agent", {"skills", "ui"}),
            ("analytics", {"agent", "skills", "ui"}),
        ):
            for py_file in (PROJECT_ROOT / pkg).glob("*.py"):
                tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
                imported: set[str] = set()
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        imported.update(a.name.split(".")[0] for a in node.names)
                    elif isinstance(node, ast.ImportFrom) and node.module:
                        imported.add(node.module.split(".")[0])
                leaked = imported & forbidden
                self.assertFalse(leaked, f"{py_file.name} 違反 DIP，反向引入了 {leaked}")


class TestSecurityAndRegressionGuards(unittest.TestCase):
    """安全邊界、容錯解析、TOCTOU 鎖定、SSRF 與日曆時區／EXDATE 回歸測試"""

    def test_tolerant_numeric_and_inline_time_parsing(self):
        # 1. LLM 帶單位字串與中文優先度不崩潰
        entry = DailyScheduleSkill._parse_task_entry(
            {"name": "運動", "duration_min": "1.5小時", "priority": "高"}, 0
        )
        assert entry is not None
        self.assertEqual(entry["duration_min"], 90)
        self.assertEqual(entry["priority"], 1)

        with patch.dict(os.environ, {"GEMINI_OFFLINE_ONLY": "1"}):
            news_res = DailyNewsBroadcastSkill().execute({"top_k": "十則"})
            self.assertFalse(news_res.success)

        with patch("webbrowser.open"):
            cal_res = GoogleCalendarSkill().execute(
                {"action": "add_web", "title": "討論", "duration_min": "1小時"}
            )
            self.assertTrue(cal_res.success)

        # 2. 「第2點筆記／3點重點／點心」不得被誤判成凌晨 02:00 / 03:00 固定時間
        for title in ("複習第2點筆記", "整理3點重點", "買下午茶點心", "讀書2小時"):
            parsed = DailyScheduleSkill._parse_task_entry(title, 0)
            assert parsed is not None
            self.assertNotIn("start_time", parsed, f"{title} 不應被誤判為固定時間：{parsed}")

        # 明確時段仍正常擷取
        afternoon = DailyScheduleSkill._parse_task_entry("下午2點半跟老師開會", 0)
        assert afternoon is not None
        self.assertEqual(afternoon.get("start_time"), "14:30")

    def test_homonymous_tasks_remove_and_update_single_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = UserPreferencesStore(Path(tmp) / "prefs.json")
            store.add_custom_task("吃藥", duration_min=15, priority=1, start_time="08:00")
            store.add_custom_task("吃藥", duration_min=15, priority=1, start_time="21:00")

            # 更新 21:00 那筆不應動到 08:00
            ok_upd, after_upd = store.update_custom_task_time(
                "吃藥", start_time="21:30", duration_min=20, match_start_time="21:00"
            )
            self.assertTrue(ok_upd)
            self.assertEqual([t["start_time"] for t in after_upd], ["08:00", "21:30"])

            # 刪除 21:30 那筆後，08:00 那筆必須保留
            ok_rm, remaining = store.remove_custom_task("吃藥", start_time="21:30")
            self.assertTrue(ok_rm)
            self.assertEqual(len(remaining), 1)
            self.assertEqual(remaining[0]["start_time"], "08:00")

    def test_organize_protected_paths_and_toctou_lock(self):
        for protected in (
            PROJECT_ROOT,
            PROJECT_ROOT / "agent",
            PROJECT_ROOT / ".venv",
            PROJECT_ROOT / ".git",
            Path.home(),
            Path.home() / "AppData",
        ):
            self.assertTrue(
                OrganizeFilesSkill._is_protected_path(protected),
                f"敏感路徑未被攔截：{protected}",
            )

        # TOCTOU：preview 核准後才插進來的新檔案不可在 execute 時被偷搬走
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "approved.txt").write_text("ok", encoding="utf-8")
            sk = OrganizeFilesSkill(history_path=d / "hist.json")
            prev = sk.preview({"target_dir": str(d)})
            assert prev is not None and prev.success

            (d / "unapproved.pdf").write_text("later", encoding="utf-8")
            exe = sk.execute({"target_dir": str(d)})
            self.assertTrue(exe.success)
            self.assertTrue((d / "unapproved.pdf").exists(), "未經預覽核准的檔案不應被搬移")
            self.assertFalse((d / "approved.txt").exists())

    def test_ast_nested_pow_dos_and_routing_precision(self):
        off = OfflinePlanner(SkillRegistry(), CommandInvoker(), MemoryManager())
        for bomb in ("算一下 (999999 ** 999) ** 999", "算一下 (10 ** 200) ** 200"):
            res = off.plan(bomb)
            self.assertIn("算式無法計算", res["reply"])

        for q in ("現在電腦時間幾點", "今天幾月幾號星期幾", "現在幾點半", "what time is it"):
            self.assertIsNotNone(off.plan_builtin_only(q), f"漏接本機時間查詢：{q}")

        for normal_chat in (
            "晚餐想吃雞排配珍奶",
            "同事上班都在摸魚",
            "我多益考了 900 分，朋友考 1200",
            "2026 新年快樂",
            "最近失眠都睡不著，好想睡覺",
        ):
            self.assertFalse(
                AgentWorker._might_need_local_tool(normal_chat),
                f"一般對話誤觸工具規劃器：{normal_chat}",
            )
        self.assertTrue(AgentWorker._might_need_local_tool("幫我查 2330.TW 走勢"))
        self.assertTrue(AgentWorker._might_need_local_tool("00878 最近表現"))

    def test_google_calendar_ssrf_tzid_and_exdate(self):
        for bad_url in (
            "http://127.0.0.1:8080/cal.ics",
            "http://localhost/cal.ics",
            "https://192.168.1.1/cal.ics",
            "http://169.254.169.254/latest/meta-data",
            "file:///C:/Windows/win.ini",
        ):
            with self.assertRaises(ValueError, msg=f"未攔截危險網址：{bad_url}"):
                GoogleCalendarSync.validate_ics_url(bad_url)

        ics_sample = (
            "BEGIN:VCALENDAR\r\n"
            "VERSION:2.0\r\n"
            "BEGIN:VEVENT\r\n"
            "DTSTART;TZID=America/New_York:20261220T090000\r\n"
            "DTEND;TZID=America/New_York:20261220T100000\r\n"
            "SUMMARY:紐約早會\r\n"
            "END:VEVENT\r\n"
            "BEGIN:VEVENT\r\n"
            "DTSTART;TZID=Asia/Taipei:20261206T150000\r\n"
            "DTEND;TZID=Asia/Taipei:20261206T160000\r\n"
            "RRULE:FREQ=WEEKLY;BYDAY=SU\r\n"
            "EXDATE;TZID=Asia/Taipei:20261220T150000\r\n"
            "SUMMARY:已取消的週日例會\r\n"
            "END:VEVENT\r\n"
            "BEGIN:VEVENT\r\n"
            "DTSTART;TZID=Asia/Taipei:20261020T180000\r\n"
            "DTEND;TZID=Asia/Taipei:20261020T190000\r\n"
            "RRULE:FREQ=MONTHLY\r\n"
            "SUMMARY:每月固定聚餐\r\n"
            "END:VEVENT\r\n"
            "END:VCALENDAR\r\n"
        )
        events = GoogleCalendarSync.parse_ics_events_for_date(
            ics_sample, target_date=date(2026, 12, 20)
        )
        by_name = {e["name"]: e["start_time"] for e in events}
        self.assertEqual(by_name.get("📆 紐約早會"), "22:00")
        self.assertNotIn("📆 已取消的週日例會", by_name)
        self.assertEqual(by_name.get("📆 每月固定聚餐"), "18:00")


if __name__ == "__main__":
    unittest.main(verbosity=2)
