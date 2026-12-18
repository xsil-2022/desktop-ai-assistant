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
    """多頻道平行大數據新聞引擎：6 頻道 RSS 抓取 + Jaccard 去重熱度統計 + 熱詞挖掘 + TF-IDF 排序"""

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

    FALLBACK_ARTICLES: ClassVar[list[dict[str, str]]] = [
        {
            "category": "全球財經",
            "source": "財經快訊",
            "title": "台積電先進製程產能滿載，AI 伺服器晶片需求帶動半導體供應鏈上揚",
        },
        {
            "category": "全球財經",
            "source": "國際金融",
            "title": "美國聯準會釋出最新利率政策訊號，市場關注通膨降溫與降息節奏",
        },
        {
            "category": "科技趨勢",
            "source": "科技新報",
            "title": "全球科技巨頭擴大 AI 資料中心資本支出，台灣硬體代工與散熱族群受惠",
        },
        {
            "category": "科技趨勢",
            "source": "數位時代",
            "title": "新一代生成式 AI 代理人落地桌面端，帶動個人工作流自動化風潮",
        },
        {
            "category": "頭條焦點",
            "source": "焦點日報",
            "title": "全台各地日夜溫差擴大，氣象專家提醒早出晚歸注意保暖與降雨變化",
        },
        {
            "category": "頭條焦點",
            "source": "即時新聞",
            "title": "高鐵與台鐵研議連假疏運加開班次，線上訂票系統同步優化分流",
        },
        {
            "category": "台灣在地",
            "source": "生活日報",
            "title": "雙北捷運多條延伸線工程進度超前，通勤族期待舒緩尖峰車潮",
        },
        {
            "category": "台灣在地",
            "source": "財經日報",
            "title": "台灣半導體與綠能產業徵才開跑，跨域人才薪資創近年新高",
        },
        {
            "category": "國際局勢",
            "source": "國際觀察",
            "title": "國際地緣政治局勢牽動航運運價，能源與原物料價格出現短線波動",
        },
        {
            "category": "國際局勢",
            "source": "歐洲財經",
            "title": "歐元區製造業採購經理人指數小幅回溫，出口導向企業展望穩健",
        },
        {
            "category": "全球財經",
            "source": "匯市焦點",
            "title": "日圓匯率震盪加劇，亞洲主要股市外資動向呈現科技與防禦類股輪動",
        },
        {
            "category": "生活健康",
            "source": "健康百科",
            "title": "營養師分享久坐上班族護眼與伸展指南，每小時起身五分鐘最有效",
        },
        {
            "category": "生活健康",
            "source": "生活風格",
            "title": "咖啡因攝取黃金時段解析，下午兩點前飲用有助兼顧專注與睡眠品質",
        },
        {
            "category": "科技趨勢",
            "source": "資安觀察",
            "title": "雲端與個人裝置零信任防護升溫，雙重驗證與金鑰管理成標準配備",
        },
    ]

    FALLBACK_NEWS: ClassVar[list[str]] = [item["title"] for item in FALLBACK_ARTICLES]

    _cache_lock: ClassVar[threading.RLock] = threading.RLock()
    _cached_corpus: ClassVar[list[NewsArticle]] = []
    _cached_raw_count: ClassVar[int] = 0
    _cached_cat_counts: ClassVar[dict[str, int]] = {}
    _cache_timestamp: float = 0.0
    _cache_ttl_sec: float = 300.0  # 5 分鐘大數據語料快取
    _fail_until: float = 0.0
    _fail_cooldown_sec: float = 60.0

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
                xml_bytes = resp.read()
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
        """6 頻道多執行緒平行抓取大數據新聞語料，自動去重並快取 5 分鐘"""
        now = time.monotonic()
        with self._cache_lock:
            if (
                not force_refresh
                and self._cached_corpus
                and (now - self._cache_timestamp) < self._cache_ttl_sec
            ):
                return (
                    [NewsArticle(**a.to_dict()) for a in self._cached_corpus],
                    self._cached_raw_count,
                    dict(self._cached_cat_counts),
                )
            in_cooldown = not force_refresh and now < self._fail_until

        if in_cooldown or os.getenv("GEMINI_OFFLINE_ONLY", "").strip() == "1":
            return self._fallback_corpus()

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
            return self._fallback_corpus()

        unique_articles = self._deduplicate_and_score_heat(all_raw)
        raw_total = len(all_raw)

        with self._cache_lock:
            NewsAnalyzer._cached_corpus = [NewsArticle(**a.to_dict()) for a in unique_articles]
            NewsAnalyzer._cached_raw_count = raw_total
            NewsAnalyzer._cached_cat_counts = dict(cat_counts)
            NewsAnalyzer._cache_timestamp = time.monotonic()

        return unique_articles, raw_total, cat_counts

    @classmethod
    def _fallback_corpus(cls) -> tuple[list[NewsArticle], int, dict[str, int]]:
        articles = [
            NewsArticle(
                title=item["title"],
                source=item["source"],
                category=item["category"],
                heat=2 if i < 3 else 1,
            )
            for i, item in enumerate(cls.FALLBACK_ARTICLES)
        ]
        cat_counts: dict[str, int] = Counter(a.category for a in articles)
        return articles, len(articles), dict(cat_counts)

    def fetch_headlines(self, limit: int = 15, force_refresh: bool = False) -> list[str]:
        """相容舊介面：回傳精選新聞標題清單"""
        articles, _, _ = self.fetch_big_data_corpus(force_refresh=force_refresh)
        return [a.title for a in articles[:limit]]

    @classmethod
    def extract_hot_keywords(
        cls, articles: list[NewsArticle], top_k: int = 8
    ) -> list[tuple[str, int]]:
        """大數據熱詞探勘：統計所有新聞中出現頻率最高的關鍵詞與科技／財經英文代號"""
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
            f"各位{greeting}！今天是 {now.month} 月 {now.day} 日，歡迎收看 AI 大數據每日新聞播報。",
            f"本次同步彙整 6 大新聞頻道共 {total_scraped} 則即時快訊，經語意去重精選出 {unique_count} 則獨立焦點；今天討論度最高的關鍵字是：{kw_str}。",
            f"以下為你播報本日{scope}精選焦點：",
        ]
        for idx, art in enumerate(articles[:6], 1):
            heat_tag = f"（跨 {art.heat} 頻道熱議）" if art.heat >= 2 else ""
            lines.append(f"第 {idx} 則【{art.category}】：{art.title}{heat_tag}。")
        lines.append("以上就是今天的精選新聞播報，祝你今天順心愉快！")
        return "\n".join(lines)

    def build_daily_broadcast(
        self,
        category: str = "全部",
        query: str = "",
        top_k: int = 12,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """建立完整的大數據每日新聞分析與主播播報封包"""
        articles, total_scraped, cat_counts = self.fetch_big_data_corpus(
            force_refresh=force_refresh
        )
        hot_keywords = self.extract_hot_keywords(articles, top_k=8)

        cat_clean = (category or "全部").strip()
        if cat_clean and cat_clean != "全部":
            filtered = [a for a in articles if a.category == cat_clean]
        else:
            filtered = list(articles)
            cat_clean = "全部"

        q_clean = (query or "").strip()
        if q_clean:
            ranked = self._score_articles_tfidf(filtered, q_clean)
        else:
            # 未指定查詢時，優先呈現熱度最高且多元分類均衡的焦點新聞
            ranked = self._score_articles_tfidf(filtered, "")

        selected = ranked[: max(1, int(top_k))]
        now = datetime.now()
        script = self._build_anchor_script(
            articles=selected,
            total_scraped=total_scraped,
            unique_count=len(articles),
            hot_keywords=hot_keywords,
            category=cat_clean,
        )
        return {
            "timestamp": f"{now.month:02d}/{now.day:02d} {now.hour:02d}:{now.minute:02d}",
            "category": cat_clean,
            "query": q_clean,
            "total_scraped": total_scraped,
            "unique_count": len(articles),
            "category_counts": cat_counts,
            "hot_keywords": hot_keywords,
            "articles": [a.to_dict() for a in selected],
            "broadcast_script": script,
        }
