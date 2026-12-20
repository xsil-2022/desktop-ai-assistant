import math
import os
import re
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, ClassVar


@dataclass
class NewsArticle:
    title: str
    source: str
    category: str
    link: str = ""
    published: str = ""
    heat: int = 1
    score: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class NewsAnalyzer:
    """6 頻道 Google News RSS 新聞聚合引擎：RSS 平行抓取 + 倒排索引 Jaccard 去重 + 熱詞統計 + TF-IDF 排序"""

    CHANNEL_FEEDS: ClassVar[dict[str, str]] = {
        "頭條焦點": "https://news.google.com/rss?hl=zh-TW&gl=TW&ceid=TW:zh-Hant",
        "台灣在地": "https://news.google.com/rss/search?q=%E5%8F%B0%E7%81%A3+when:1d&hl=zh-TW&gl=TW&ceid=TW:zh-Hant",
        "全球財經": "https://news.google.com/rss/headlines/section/topic/BUSINESS?hl=zh-TW&gl=TW&ceid=TW:zh-Hant",
        "科技趨勢": "https://news.google.com/rss/headlines/section/topic/TECHNOLOGY?hl=zh-TW&gl=TW&ceid=TW:zh-Hant",
        "國際局勢": "https://news.google.com/rss/headlines/section/topic/WORLD?hl=zh-TW&gl=TW&ceid=TW:zh-Hant",
        "生活健康": "https://news.google.com/rss/search?q=%E7%94%9F%E6%B4%BB+%E5%81%A5%E5%BA%B7+when:1d&hl=zh-TW&gl=TW&ceid=TW:zh-Hant",
    }

    DEFAULT_RSS_URL: ClassVar[str] = CHANNEL_FEEDS["全球財經"]

    STOP_WORDS: ClassVar[set[str]] = {
        "新聞",
        "報導",
        "表示",
        "指出",
        "最新",
        "今日",
        "今年",
        "台灣",
        "台北",
        "中心",
        "記者",
        "曝光",
        "一次",
        "一次看",
        "網紅",
        "網友",
        "回應",
        "消息",
        "市場",
        "公布",
        "宣布",
        "持續",
        "相關",
        "透過",
        "成為",
        "可能",
        "大家",
        "民眾",
        "政府",
        "公司",
        "全球",
        "世界",
        "國際",
        "美國",
        "中國",
        "日本",
        "時間",
        "問題",
        "影響",
        "發展",
        "計畫",
        "合作",
        "推出",
        "啟動",
        "完成",
        "一個",
        "這個",
        "什麼",
        "怎麼",
        "如何",
        "為何",
        "為什麼",
        "原來",
        "竟然",
        "yahoo",
        "news",
        "com",
        "tw",
        "udn",
        "ltn",
        "cna",
        "ettoday",
        "setn",
    }

    _cache_lock: ClassVar[threading.RLock] = threading.RLock()
    _cached_corpus: ClassVar[list[NewsArticle]] = []
    _cached_raw_count: ClassVar[int] = 0
    _cached_cat_counts: ClassVar[dict[str, int]] = {}
    _cache_timestamp: float = 0.0
    _cache_ttl_sec: float = 300.0  # 5 分鐘 RSS 語料快取
    _fail_until: float = 0.0
    _fail_cooldown_sec: float = 60.0
    _last_error: ClassVar[str] = ""
    MAX_RSS_BYTES: ClassVar[int] = 2 * 1024 * 1024  # 單一 RSS 頻道 2 MB 回應上限

    @staticmethod
    def _tokenize(text: str) -> list[str]:
        text = text.lower()
        tokens = re.findall(r"[a-z0-9]+", text)
        for run in re.findall(r"[\u4e00-\u9fff]+", text):
            if len(run) == 1:
                tokens.append(run)
            else:
                for i in range(len(run) - 1):
                    tokens.append(run[i : i + 2])
        return tokens

    @staticmethod
    def _split_title_and_source(
        raw_title: str, default_source: str = "即時新聞"
    ) -> tuple[str, str]:
        cleaned = raw_title.strip()
        if " - " in cleaned:
            head, tail = cleaned.rsplit(" - ", 1)
            if head.strip() and 1 <= len(tail.strip()) <= 24:
                return head.strip(), tail.strip()
        return cleaned, default_source

    @classmethod
    def _fetch_single_channel(cls, category: str, url: str, limit: int = 40) -> list[NewsArticle]:
        articles: list[NewsArticle] = []
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=4) as resp:
                xml_bytes = resp.read(cls.MAX_RSS_BYTES + 1)
            if len(xml_bytes) > cls.MAX_RSS_BYTES:
                return articles
            root = ET.fromstring(xml_bytes)
            for item in root.findall(".//item")[:limit]:
                raw_title = (item.findtext("title") or "").strip()
                if not raw_title:
                    continue
                title, parsed_source = cls._split_title_and_source(raw_title)
                source_el = item.find("source")
                source = (
                    source_el.text.strip() if source_el is not None and source_el.text else ""
                ) or parsed_source
                link = (item.findtext("link") or "").strip()
                pub = (item.findtext("pubDate") or "").strip()
                articles.append(
                    NewsArticle(
                        title=title,
                        source=source,
                        category=category,
                        link=link,
                        published=pub,
                        heat=1,
                    )
                )
        except Exception:
            pass
        return articles

    @classmethod
    def _deduplicate_and_score_heat(cls, raw_articles: list[NewsArticle]) -> list[NewsArticle]:
        """利用倒排詞彙候選索引 + 2-gram Jaccard 相似度做近 O(N) 去重並計算熱度 (heat)"""
        unique: list[NewsArticle] = []
        unique_token_sets: list[set[str]] = []
        token_to_indices: dict[str, list[int]] = {}

        for art in raw_articles:
            t_set = set(cls._tokenize(art.title))
            if not t_set:
                continue

            # 僅針對至少共享 2 個詞彙的候選新聞做 Jaccard 精確比對，避免 O(N^2) 全對比
            overlap_counter: Counter[int] = Counter()
            for tok in t_set:
                for idx in token_to_indices.get(tok, ()):
                    overlap_counter[idx] += 1

            merged = False
            for idx, shared_cnt in overlap_counter.most_common(6):
                if shared_cnt < 2:
                    break
                existing_set = unique_token_sets[idx]
                union_len = len(t_set) + len(existing_set) - shared_cnt
                if union_len > 0 and (shared_cnt / union_len) >= 0.55:
                    unique[idx].heat += 1
                    merged = True
                    break

            if not merged:
                new_idx = len(unique)
                unique.append(art)
                unique_token_sets.append(t_set)
                for tok in t_set:
                    token_to_indices.setdefault(tok, []).append(new_idx)
        return unique

    def fetch_big_data_corpus(
        self, per_channel_limit: int = 40, force_refresh: bool = False
    ) -> tuple[list[NewsArticle], int, dict[str, int]]:
        """6 個 Google News RSS 頻道多執行緒平行抓取，去重後快取 5 分鐘；失敗時回傳空清單而不顯示假新聞"""
        now = time.monotonic()
        with self._cache_lock:
            if (
                not force_refresh
                and self._cached_corpus
                and (now - self._cache_timestamp) < self._cache_ttl_sec
            ):
                NewsAnalyzer._last_error = ""
                return (
                    [NewsArticle(**a.to_dict()) for a in self._cached_corpus],
                    self._cached_raw_count,
                    dict(self._cached_cat_counts),
                )
            in_cooldown = not force_refresh and now < self._fail_until

        if os.getenv("GEMINI_OFFLINE_ONLY", "").strip() == "1":
            with self._cache_lock:
                NewsAnalyzer._last_error = "目前為離線模式，未連線抓取 Google News RSS。"
            return [], 0, {}
        if in_cooldown:
            with self._cache_lock:
                NewsAnalyzer._last_error = (
                    "近期無法連線至 Google News RSS（冷卻中），請檢查網路後重試。"
                )
            return [], 0, {}

        all_raw: list[NewsArticle] = []
        cat_counts: dict[str, int] = {}

        with ThreadPoolExecutor(max_workers=len(self.CHANNEL_FEEDS)) as pool:
            futures = {
                cat: pool.submit(self._fetch_single_channel, cat, url, per_channel_limit)
                for cat, url in self.CHANNEL_FEEDS.items()
            }
            for cat, fut in futures.items():
                try:
                    items = fut.result(timeout=6)
                except Exception:
                    items = []
                cat_counts[cat] = len(items)
                all_raw.extend(items)

        if not all_raw:
            with self._cache_lock:
                NewsAnalyzer._fail_until = time.monotonic() + self._fail_cooldown_sec
                NewsAnalyzer._last_error = (
                    "無法連線至 Google News RSS（6 個頻道皆抓取失敗，請檢查網路狀態）。"
                )
            return [], 0, {}

        unique_articles = self._deduplicate_and_score_heat(all_raw)
        raw_total = len(all_raw)

        with self._cache_lock:
            NewsAnalyzer._cached_corpus = [NewsArticle(**a.to_dict()) for a in unique_articles]
            NewsAnalyzer._cached_raw_count = raw_total
            NewsAnalyzer._cached_cat_counts = dict(cat_counts)
            NewsAnalyzer._cache_timestamp = time.monotonic()
            NewsAnalyzer._last_error = ""

        return unique_articles, raw_total, cat_counts

    def fetch_headlines(self, limit: int = 15, force_refresh: bool = False) -> list[str]:
        """相容舊介面：回傳真實抓取到的新聞標題清單（離線或失敗時回傳 []）"""
        articles, _, _ = self.fetch_big_data_corpus(force_refresh=force_refresh)
        return [a.title for a in articles[:limit]]

    @classmethod
    def extract_hot_keywords(
        cls, articles: list[NewsArticle], top_k: int = 8
    ) -> list[tuple[str, int]]:
        """RSS 標題詞頻統計：找出出現頻率最高的中文 2~3 字詞組與英文代號"""
        doc_freq: Counter[str] = Counter()
        for art in articles:
            terms: set[str] = set()
            # 英文詞彙（至少 2 碼，例如 AI, NVDA, ETF, Fed）
            for eng in re.findall(r"[A-Za-z][A-Za-z0-9]{1,12}", art.title):
                low = eng.lower()
                if low not in cls.STOP_WORDS:
                    terms.add(eng.upper() if len(eng) <= 4 else eng)
            # 中文 2~3 字詞組探勘
            for run in re.findall(r"[\u4e00-\u9fff]{2,}", art.title):
                if len(run) <= 3:
                    if run not in cls.STOP_WORDS:
                        terms.add(run)
                else:
                    for i in range(len(run) - 1):
                        gram = run[i : i + 2]
                        if gram not in cls.STOP_WORDS:
                            terms.add(gram)
            for t in terms:
                doc_freq[t] += 1

        # 過濾只出現 1 次的噪點（若語料太少則放寬）
        min_count = 2 if len(articles) >= 20 else 1
        ranked = [(word, cnt) for word, cnt in doc_freq.most_common(top_k * 3) if cnt >= min_count]
        return ranked[:top_k]

    def _score_articles_tfidf(self, articles: list[NewsArticle], query: str) -> list[NewsArticle]:
        if not articles:
            return []
        tokenized_docs = [self._tokenize(a.title) for a in articles]
        query_tokens = self._tokenize(query)
        num_docs = len(articles)

        df: Counter[str] = Counter()
        for tokens in tokenized_docs:
            for t in set(tokens):
                df[t] += 1

        def to_tfidf_vector(tokens: list[str]) -> dict[str, float]:
            tf = Counter(tokens)
            total = max(1, len(tokens))
            vec: dict[str, float] = {}
            for term, count in tf.items():
                idf = math.log((num_docs + 1) / (df.get(term, 0) + 1)) + 1.0
                vec[term] = (count / total) * idf
            return vec

        def cosine_sim(v1: dict[str, float], v2: dict[str, float]) -> float:
            dot = sum(val * v2.get(k, 0.0) for k, val in v1.items())
            norm1 = math.sqrt(sum(v * v for v in v1.values()))
            norm2 = math.sqrt(sum(v * v for v in v2.values()))
            if norm1 == 0.0 or norm2 == 0.0:
                return 0.0
            return dot / (norm1 * norm2)

        q_vec = to_tfidf_vector(query_tokens) if query_tokens else {}
        scored: list[NewsArticle] = []
        for art, tokens in zip(articles, tokenized_docs, strict=True):
            sim = cosine_sim(q_vec, to_tfidf_vector(tokens)) if q_vec else 0.0
            # 綜合分數 = TF-IDF 相關度 + 跨媒體熱度加權
            art.score = round(sim + math.log1p(art.heat) * 0.15, 4)
            scored.append(art)

        if query_tokens:
            scored.sort(key=lambda a: (a.score, a.heat), reverse=True)
        else:
            scored.sort(key=lambda a: (a.heat, a.score), reverse=True)
        return scored

    def rank_top_k_tfidf(
        self,
        query: str = "台積電 半導體 AI 利率 聯準會 股市 科技",
        top_k: int = 3,
    ) -> list[tuple[float, str]]:
        """手刻 TF-IDF 與餘弦相似度排序，篩選最相關的新聞標題"""
        if top_k <= 0:
            return []
        articles, _, _ = self.fetch_big_data_corpus()
        if not articles:
            return []
        ranked = self._score_articles_tfidf(articles, query)
        return [(a.score, a.title) for a in ranked[:top_k]]

    @staticmethod
    def _build_anchor_script(
        articles: list[NewsArticle],
        total_scraped: int,
        unique_count: int,
        hot_keywords: list[tuple[str, int]],
        category: str,
    ) -> str:
        """組裝親切自然的主播新聞播報稿（供畫面閱讀與小精靈跑馬燈使用）"""
        now = datetime.now()
        hour = now.hour
        greeting = "早安" if 5 <= hour < 12 else ("午安" if 12 <= hour < 18 else "晚安")
        scope = "全頻道重點" if category == "全部" else f"「{category}」"
        kw_str = "、".join([w for w, _ in hot_keywords[:5]]) if hot_keywords else "財經與科技動態"

        lines = [
            f"各位{greeting}！今天是 {now.month} 月 {now.day} 日，以下是 6 頻道 Google News RSS 新聞整理。",
            f"本次從 6 個 Google News RSS 頻道彙整共 {total_scraped} 則快訊，經標題去重精選出 {unique_count} 則獨立新聞；高頻關鍵字：{kw_str}。",
            f"以下為本日{scope}精選焦點：",
        ]
        for idx, art in enumerate(articles[:6], 1):
            heat_tag = f"（跨 {art.heat} 頻道出現）" if art.heat >= 2 else ""
            lines.append(f"第 {idx} 則【{art.category}】：{art.title}{heat_tag}。")
        lines.append("以上為本次 RSS 新聞摘要（雙擊下方表格可開原文閱讀）。")
        return "\n".join(lines)

    def build_daily_broadcast(
        self,
        category: str = "全部",
        query: str = "",
        top_k: int = 12,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """建立 6 頻道 Google News RSS 新聞整理封包；抓取失敗時誠實回報、不顯示寫死的假新聞"""
        articles, total_scraped, cat_counts = self.fetch_big_data_corpus(
            force_refresh=force_refresh
        )
        now = datetime.now()
        ts = f"{now.month:02d}/{now.day:02d} {now.hour:02d}:{now.minute:02d}"
        cat_clean = (category or "全部").strip() or "全部"
        q_clean = (query or "").strip()

        if not articles:
            with self._cache_lock:
                err_msg = self._last_error or "無法連線至 Google News RSS。"
            return {
                "timestamp": ts,
                "category": cat_clean,
                "query": q_clean,
                "is_live": False,
                "error": err_msg,
                "total_scraped": 0,
                "unique_count": 0,
                "category_counts": {},
                "hot_keywords": [],
                "articles": [],
                "broadcast_script": (
                    f"⚠️ {err_msg}\n（系統已禁止顯示寫死的假新聞，請確認網路連線後重新抓取 RSS。）"
                ),
            }

        hot_keywords = self.extract_hot_keywords(articles, top_k=8)
        if cat_clean != "全部":
            filtered = [a for a in articles if a.category == cat_clean]
        else:
            filtered = list(articles)

        ranked = self._score_articles_tfidf(filtered, q_clean)
        selected = ranked[: max(1, int(top_k))]
        script = self._build_anchor_script(
            articles=selected,
            total_scraped=total_scraped,
            unique_count=len(articles),
            hot_keywords=hot_keywords,
            category=cat_clean,
        )
        return {
            "timestamp": ts,
            "category": cat_clean,
            "query": q_clean,
            "is_live": True,
            "error": "",
            "total_scraped": total_scraped,
            "unique_count": len(articles),
            "category_counts": cat_counts,
            "hot_keywords": hot_keywords,
            "articles": [a.to_dict() for a in selected],
            "broadcast_script": script,
        }
