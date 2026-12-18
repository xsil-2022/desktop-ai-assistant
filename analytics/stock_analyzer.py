import json
import math
import os
import random
import threading
import time
import urllib.request
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from typing import Any, ClassVar
from urllib.parse import quote


class MinMaxSegmentTree:
    """線段樹：支援 O(log N) 查詢任意歷史區間 [l, r] 的最高價與最低價"""

    def __init__(self, prices: list[float]):
        self.n = len(prices)
        # 每個節點存 (區間最小值, 區間最大值)
        self._tree: list[tuple[float, float]] = [(math.inf, -math.inf)] * (4 * max(1, self.n))
        if self.n > 0:
            self._build(prices, 1, 0, self.n - 1)

    def _build(self, prices: list[float], node: int, start: int, end: int):
        if start == end:
            val = prices[start]
            self._tree[node] = (val, val)
            return
        mid = (start + end) // 2
        self._build(prices, node * 2, start, mid)
        self._build(prices, node * 2 + 1, mid + 1, end)
        left_min, left_max = self._tree[node * 2]
        right_min, right_max = self._tree[node * 2 + 1]
        self._tree[node] = (min(left_min, right_min), max(left_max, right_max))

    def query(self, left: int, right: int) -> tuple[float, float]:
        """查詢閉區間 [left, right] 的 (最低價, 最高價)，時間複雜度 O(log N)"""
        if self.n == 0:
            return 0.0, 0.0
        left = max(0, left)
        right = min(self.n - 1, right)
        if left > right:
            return 0.0, 0.0
        return self._query(1, 0, self.n - 1, left, right)

    def _query(self, node: int, start: int, end: int, left: int, right: int) -> tuple[float, float]:
        if right < start or end < left:
            return math.inf, -math.inf
        if left <= start and end <= right:
            return self._tree[node]
        mid = (start + end) // 2
        l_min, l_max = self._query(node * 2, start, mid, left, right)
        r_min, r_max = self._query(node * 2 + 1, mid + 1, end, left, right)
        return min(l_min, r_min), max(l_max, r_max)


class StockAnalyzer:
    """股票技術分析核心引擎"""

    _cache_lock: ClassVar[threading.RLock] = threading.RLock()
    _price_cache: ClassVar[dict[tuple[str, int], tuple[float, list[float]]]] = {}
    _cache_ttl_sec: ClassVar[float] = 300.0
    _fail_until: ClassVar[float] = 0.0
    _fail_cooldown_sec: ClassVar[float] = 60.0

    KNOWN_TICKER_NAMES: ClassVar[dict[str, str]] = {
        "2330.TW": "台積電",
        "2454.TW": "聯發科",
        "2317.TW": "鴻海",
        "2308.TW": "台達電",
        "2382.TW": "廣達",
        "3231.TW": "緯創",
        "2603.TW": "長榮",
        "2881.TW": "富邦金",
        "2882.TW": "國泰金",
        "2412.TW": "中華電",
        "0050.TW": "元大台灣50",
        "0056.TW": "元大高股息",
        "00878.TW": "國泰永續高股息",
        "00919.TW": "群益台灣精選高息",
        "NVDA": "NVIDIA",
        "AAPL": "Apple",
        "TSLA": "Tesla",
        "MSFT": "Microsoft",
        "GOOGL": "Alphabet (Google)",
        "AMZN": "Amazon",
        "META": "Meta",
        "AMD": "AMD",
        "TSM": "台積電 ADR",
        "QQQ": "Nasdaq 100 ETF",
        "SPY": "S&P 500 ETF",
    }

    ALIAS_TO_TICKER: ClassVar[dict[str, str]] = {
        "台積電": "2330.TW",
        "2330": "2330.TW",
        "聯發科": "2454.TW",
        "2454": "2454.TW",
        "鴻海": "2317.TW",
        "2317": "2317.TW",
        "台達電": "2308.TW",
        "2308": "2308.TW",
        "廣達": "2382.TW",
        "2382": "2382.TW",
        "緯創": "3231.TW",
        "3231": "3231.TW",
        "長榮": "2603.TW",
        "2603": "2603.TW",
        "富邦金": "2881.TW",
        "2881": "2881.TW",
        "國泰金": "2882.TW",
        "2882": "2882.TW",
        "中華電": "2412.TW",
        "2412": "2412.TW",
        "0050": "0050.TW",
        "0056": "0056.TW",
        "00878": "00878.TW",
        "00919": "00919.TW",
        "輝達": "NVDA",
        "NVIDIA": "NVDA",
        "蘋果": "AAPL",
        "APPLE": "AAPL",
        "特斯拉": "TSLA",
        "TESLA": "TSLA",
        "微軟": "MSFT",
        "MICROSOFT": "MSFT",
        "谷歌": "GOOGL",
        "GOOGLE": "GOOGL",
        "亞馬遜": "AMZN",
        "AMAZON": "AMZN",
        "META": "META",
        "AMD": "AMD",
        "超微": "AMD",
    }

    @classmethod
    def normalize_ticker(cls, raw_ticker: str) -> tuple[str, str]:
        """將中文股名或 4 碼台股代號正規化為 (標準代號, 顯示名稱)"""
        cleaned = str(raw_ticker or "2330.TW").strip()
        upper = cleaned.upper()
        if cleaned in cls.ALIAS_TO_TICKER:
            ticker = cls.ALIAS_TO_TICKER[cleaned]
        elif upper in cls.ALIAS_TO_TICKER:
            ticker = cls.ALIAS_TO_TICKER[upper]
        elif cleaned.isdigit() and len(cleaned) in (4, 5):
            ticker = f"{cleaned}.TW"
        else:
            ticker = upper
        default_name = cls.KNOWN_TICKER_NAMES.get(ticker, "")
        return ticker, default_name

    @classmethod
    def _fetch_yahoo_chart_prices(cls, ticker: str, days: int) -> list[float]:
        """直接呼叫 Yahoo Finance v8 Chart API（0 套件啟動耗時、完全避開中文路徑 curl SSL 錯誤、8 檔平行只要 ~0.3 秒）"""
        range_param = "3mo" if days <= 65 else ("6mo" if days <= 130 else "1y")
        encoded = quote(ticker, safe=".")
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded}?range={range_param}&interval=1d"
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
                "Accept": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=4) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        results = (data.get("chart") or {}).get("result") or []
        if not results:
            return []
        quotes = ((results[0].get("indicators") or {}).get("quote") or [{}])[0]
        raw_closes = quotes.get("close") or []
        closes = [round(float(x), 2) for x in raw_closes if x is not None]
        return closes[-days:] if len(closes) >= 20 else []

    @classmethod
    def fetch_prices(cls, ticker: str = "2330.TW", days: int = 60) -> list[float]:
        """優先透過高速 Yahoo Chart API 抓真實收盤價（附 5 分鐘快取與斷網冷卻）；離線自動生成可重現走勢"""
        days = max(2, int(days))
        now = time.monotonic()
        cache_key = (ticker, days)

        with cls._cache_lock:
            cached = cls._price_cache.get(cache_key)
            if cached and (now - cached[0]) < cls._cache_ttl_sec:
                return list(cached[1])
            in_cooldown = now < cls._fail_until

        if not in_cooldown and os.getenv("GEMINI_OFFLINE_ONLY", "").strip() != "1":
            try:
                result = cls._fetch_yahoo_chart_prices(ticker, days)
                if len(result) >= 20:
                    with cls._cache_lock:
                        cls._price_cache[cache_key] = (time.monotonic(), list(result))
                    return result
            except Exception:
                with cls._cache_lock:
                    cls._fail_until = time.monotonic() + cls._fail_cooldown_sec

        # 離線備援：直接使用股票代號字串當隨機種子，避免字元總和碰撞
        rng = random.Random(f"stock-seed-{ticker}")
        base_map = {"2330": 1050.0, "2454": 1300.0, "2317": 210.0, "0050": 195.0, "NVDA": 135.0}
        base = next((v for k, v in base_map.items() if k in ticker), 220.0)
        prices = [base]
        for _ in range(days - 1):
            change_pct = rng.uniform(-0.024, 0.026)
            prices.append(round(max(10.0, prices[-1] * (1.0 + change_pct)), 2))
        return prices

    @staticmethod
    def moving_average_sliding_window(prices: list[float], k: int) -> list[float]:
        """利用雙端佇列 (Deque) 實作滑動視窗均線，總時間複雜度 O(N)"""
        if k <= 0 or len(prices) < k:
            return []
        window: deque[float] = deque()
        window_sum = 0.0
        result: list[float] = []

        for p in prices:
            window.append(p)
            window_sum += p
            if len(window) > k:
                window_sum -= window.popleft()
            if len(window) == k:
                result.append(round(window_sum / k, 2))
        return result

    @staticmethod
    def calc_max_drawdown_dp(prices: list[float]) -> tuple[float, int, int]:
        """動態規劃 O(N) 計算歷史最大回撤百分比與對應的高點/低點索引"""
        if len(prices) < 2:
            return 0.0, 0, 0

        peak_price = prices[0]
        peak_idx = 0
        max_dd = 0.0
        best_range = (0, 0)

        for i, price in enumerate(prices):
            if price > peak_price:
                peak_price = price
                peak_idx = i
            if peak_price > 0:
                drawdown = (peak_price - price) / peak_price
                if drawdown > max_dd:
                    max_dd = drawdown
                    best_range = (peak_idx, i)

        return round(max_dd * 100.0, 2), best_range[0], best_range[1]

    @staticmethod
    def best_buy_sell_dp(prices: list[float]) -> tuple[float, int, int]:
        """動態規劃 O(N) 計算區間內單次交易最大獲利比例"""
        if len(prices) < 2:
            return 0.0, 0, 0

        min_price = prices[0]
        min_idx = 0
        max_profit_pct = 0.0
        best_pair = (0, 0)

        for i, price in enumerate(prices):
            if price < min_price:
                min_price = price
                min_idx = i
            if min_price > 0:
                profit_pct = (price - min_price) / min_price
                if profit_pct > max_profit_pct:
                    max_profit_pct = profit_pct
                    best_pair = (min_idx, i)

        return round(max_profit_pct * 100.0, 2), best_pair[0], best_pair[1]

    def analyze_ticker(self, ticker: str, display_name: str = "") -> dict[str, Any]:
        """整合分析單一標的，直接輸出相容組員 A 儀表板格式的字典"""
        norm_ticker, default_name = self.normalize_ticker(ticker)
        label = (display_name or "").strip() or default_name

        prices = self.fetch_prices(norm_ticker, days=60)
        latest = prices[-1]
        prev = prices[-2] if len(prices) >= 2 else latest
        pct_change = ((latest - prev) / prev * 100.0) if prev else 0.0

        ma5_series = self.moving_average_sliding_window(prices, 5)
        ma20_series = self.moving_average_sliding_window(prices, 20)
        ma5 = ma5_series[-1] if ma5_series else latest
        ma20 = ma20_series[-1] if ma20_series else latest

        seg_tree = MinMaxSegmentTree(prices)
        low_20, high_20 = seg_tree.query(len(prices) - 20, len(prices) - 1)
        max_dd, _, _ = self.calc_max_drawdown_dp(prices)
        best_gain, _, _ = self.best_buy_sell_dp(prices)

        if ma5 > ma20 and latest >= ma5:
            trend_label = f"MA5({ma5}) 高於 MA20({ma20}) 多頭"
            advice = f"最大回撤 {max_dd}% / 偏多續抱"
        elif ma5 < ma20 and latest <= ma5:
            trend_label = f"MA5({ma5}) 低於 MA20({ma20}) 空頭"
            advice = f"最大回撤 {max_dd}% / 防禦觀望"
        else:
            trend_label = f"MA5({ma5}) 貼近 MA20({ma20}) 盤整"
            advice = f"20日區間 {low_20}~{high_20} / 區間操作"

        sign = "+" if pct_change >= 0 else ""
        formatted_name = (
            f"{label} ({norm_ticker})"
            if label and label.upper() != norm_ticker.upper()
            else norm_ticker
        )
        return {
            # 對應組員 A 表格的四個欄位
            "name": formatted_name,
            "price": f"{latest:,.2f} ({sign}{pct_change:.2f}%)",
            "ma": trend_label,
            "advice": advice,
            # 額外結構化數據供 AI 對話與報告引用
            "raw": {
                "ticker": norm_ticker,
                "latest": latest,
                "ma5": ma5,
                "ma20": ma20,
                "range_20d_low": low_20,
                "range_20d_high": high_20,
                "max_drawdown_pct": max_dd,
                "best_swing_gain_pct": best_gain,
            },
        }

    def analyze_watchlist(self, watchlist: list[tuple[str, str]]) -> list[dict[str, Any]]:
        """平行分析整個自選股清單（多檔自動啟用執行緒池）"""
        if not watchlist:
            return []
        if len(watchlist) == 1:
            ticker, name = watchlist[0]
            return [self.analyze_ticker(ticker, name)]
        with ThreadPoolExecutor(max_workers=min(6, len(watchlist))) as pool:
            return list(pool.map(lambda it: self.analyze_ticker(it[0], it[1]), watchlist))
