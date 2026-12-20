import json
import math
import os
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from typing import Any, ClassVar
from urllib.parse import quote


class MinMaxSegmentTree:
    """
    線段樹：O(N) 建樹，支援 O(log N) 查詢任意歷史區間 [l, r] 的最高價與最低價。
    註：若只需對少量資料（如 60 天）做單次區間查詢，直接使用內建 min()/max() 即可；
    此資料結構係供高頻多次歷史區間查詢與 benchmark.py 複雜度對照實驗（N >= 2,000 時顯著加速）。
    """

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
    MAX_CHART_BYTES: ClassVar[int] = 1 * 1024 * 1024  # 1 MB 回應上限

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
        """直接呼叫 Yahoo Finance v8 Chart API 取得歷史日收盤價（查無代號與網路失敗分開回報）"""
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
        try:
            with urllib.request.urlopen(req, timeout=4) as resp:
                raw_bytes = resp.read(cls.MAX_CHART_BYTES + 1)
            if len(raw_bytes) > cls.MAX_CHART_BYTES:
                raise ConnectionError("Yahoo Finance 回應資料超過 1 MB 安全上限")
            data = json.loads(raw_bytes.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in (400, 404):
                raise LookupError(f"Yahoo Finance 查無股票代號「{ticker}」") from exc
            raise ConnectionError(f"Yahoo Finance 回應錯誤（HTTP {exc.code}）") from exc
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise ConnectionError(f"無法連線至 Yahoo Finance（{exc}）") from exc

        chart = data.get("chart") or {}
        if chart.get("error"):
            desc = (chart["error"] or {}).get("description") or f"查無代號「{ticker}」"
            raise LookupError(f"Yahoo Finance 查無資料：{desc}")
        results = chart.get("result") or []
        if not results:
            raise LookupError(f"Yahoo Finance 查無股票代號「{ticker}」")
        quotes = ((results[0].get("indicators") or {}).get("quote") or [{}])[0]
        raw_closes = quotes.get("close") or []
        closes = [round(float(x), 2) for x in raw_closes if x is not None]
        if len(closes) < 20:
            raise LookupError(f"「{ticker}」可用歷史收盤價不足 20 筆（實際 {len(closes)} 筆）")
        return closes[-days:]

    @classmethod
    def fetch_prices_with_status(
        cls, ticker: str = "2330.TW", days: int = 60
    ) -> tuple[list[float], str | None]:
        """向 Yahoo Finance 抓取真實歷史收盤價（附 5 分鐘快取）；失敗時明確回傳錯誤，絕不以亂數偽造股價"""
        days = max(2, int(days))
        now = time.monotonic()
        cache_key = (ticker, days)

        with cls._cache_lock:
            cached = cls._price_cache.get(cache_key)
            if cached and (now - cached[0]) < cls._cache_ttl_sec:
                return list(cached[1]), None
            in_cooldown = now < cls._fail_until

        if os.getenv("GEMINI_OFFLINE_ONLY", "").strip() == "1":
            return [], "目前為離線模式，未連線至 Yahoo Finance 取得報價"
        if in_cooldown:
            return [], "近期連線 Yahoo Finance 失敗（冷卻中），請檢查網路後重試"

        try:
            result = cls._fetch_yahoo_chart_prices(ticker, days)
            with cls._cache_lock:
                cls._price_cache[cache_key] = (time.monotonic(), list(result))
            return result, None
        except LookupError as exc:
            # 單一無效代號（例如 NOTAREALSTOCK）不應觸發全域斷網冷卻，避免影響其他正常標的
            return [], str(exc)
        except ConnectionError as exc:
            with cls._cache_lock:
                cls._fail_until = time.monotonic() + cls._fail_cooldown_sec
            return [], str(exc)

    @classmethod
    def fetch_prices(cls, ticker: str = "2330.TW", days: int = 60) -> list[float]:
        """回傳真實歷史收盤價；若查無代號或離線則回傳空串列 []（不編造假價格）"""
        prices, _ = cls.fetch_prices_with_status(ticker=ticker, days=days)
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
        """整合分析單一標的（資料來源：Yahoo Finance 近 60 日收盤價；失敗時明確回報、不編造數據）"""
        norm_ticker, default_name = self.normalize_ticker(ticker)
        label = (display_name or "").strip() or default_name
        formatted_name = (
            f"{label} ({norm_ticker})"
            if label and label.upper() != norm_ticker.upper()
            else norm_ticker
        )

        prices, err = self.fetch_prices_with_status(norm_ticker, days=60)
        if not prices:
            reason = err or "無法取得歷史收盤價"
            return {
                "name": formatted_name,
                "price": "無法取得報價",
                "ma": "資料未取得",
                "advice": f"⚠️ {reason}（不產生模擬價格）",
                "ok": False,
                "error": reason,
                "raw": {
                    "ticker": norm_ticker,
                    "ok": False,
                    "error": reason,
                    "source": "Yahoo Finance (unavailable)",
                },
            }

        latest = prices[-1]
        prev = prices[-2] if len(prices) >= 2 else latest
        pct_change = ((latest - prev) / prev * 100.0) if prev else 0.0

        ma5_series = self.moving_average_sliding_window(prices, 5)
        ma20_series = self.moving_average_sliding_window(prices, 20)
        ma5 = ma5_series[-1] if ma5_series else latest
        ma20 = ma20_series[-1] if ma20_series else latest

        # 單次 20 日極值直接用內建 min/max 即可（MinMaxSegmentTree 留作大量區間多次查詢用途）
        recent_20 = prices[-20:]
        low_20, high_20 = min(recent_20), max(recent_20)
        max_dd, _, _ = self.calc_max_drawdown_dp(prices)
        best_gain, _, _ = self.best_buy_sell_dp(prices)

        if ma5 > ma20 and latest >= ma5:
            trend_label = f"MA5({ma5}) > MA20({ma20})｜均線偏強"
        elif ma5 < ma20 and latest <= ma5:
            trend_label = f"MA5({ma5}) < MA20({ma20})｜均線偏弱"
        else:
            trend_label = f"MA5({ma5}) ≈ MA20({ma20})｜均線震盪"

        # 明確僅呈現客觀技術指標，不提供買賣投資建議
        advice = f"60日回撤 {max_dd}%｜20日 {low_20}~{high_20}（僅供指標參考）"
        sign = "+" if pct_change >= 0 else ""

        return {
            "name": formatted_name,
            "price": f"{latest:,.2f} ({sign}{pct_change:.2f}%)",
            "ma": trend_label,
            "advice": advice,
            "ok": True,
            "error": "",
            "raw": {
                "ticker": norm_ticker,
                "ok": True,
                "source": "Yahoo Finance (1d close)",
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
