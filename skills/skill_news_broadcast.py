from typing import Any, ClassVar

from analytics.news_fetcher import NewsAnalyzer
from analytics.schedule_optimizer import ScheduleOptimizer
from core.base_skill import BaseSkill, RiskLevel, SkillResult


class DailyNewsBroadcastSkill(BaseSkill):
    name = "daily_news_broadcast"
    description = (
        "從 6 個 Google News RSS 頻道（頭條、台灣、全球財經、科技、國際、生活）平行抓取新聞，"
        "做標題去重與關鍵字詞頻統計，產生摘要稿並可開啟小精靈頭條跑馬燈（斷網不顯示假新聞）"
    )
    risk_level = RiskLevel.LOW
    parameters_schema: ClassVar[dict[str, Any]] = {
        "category": "string (optional): 全部 | 頭條焦點 | 台灣在地 | 全球財經 | 科技趨勢 | 國際局勢 | 生活健康",
        "query": "string (optional): 想特別關注的新聞關鍵字（如 AI、台積電、地震、美股）",
        "top_k": "int (optional): 精選呈現的新聞則數，預設 12",
        "ticker": "bool (optional): 是否同步啟動小精靈桌面頭條跑馬燈，預設 True",
        "force_refresh": "bool (optional): 是否略過快取強制重新抓取，預設 False",
    }

    CATEGORY_ALIASES: ClassVar[dict[str, str]] = {
        "全部": "全部",
        "all": "全部",
        "頭條": "頭條焦點",
        "頭條焦點": "頭條焦點",
        "焦點": "頭條焦點",
        "台灣": "台灣在地",
        "台灣在地": "台灣在地",
        "國內": "台灣在地",
        "財經": "全球財經",
        "全球財經": "全球財經",
        "商業": "全球財經",
        "股市": "全球財經",
        "科技": "科技趨勢",
        "科技趨勢": "科技趨勢",
        "ai": "科技趨勢",
        "國際": "國際局勢",
        "國際局勢": "國際局勢",
        "全球": "國際局勢",
        "生活": "生活健康",
        "健康": "生活健康",
        "生活健康": "生活健康",
    }

    def execute(self, params: dict[str, Any]) -> SkillResult:
        raw_cat = str(params.get("category") or "全部").strip()
        category = self.CATEGORY_ALIASES.get(
            raw_cat.lower(), self.CATEGORY_ALIASES.get(raw_cat, raw_cat)
        )
        if category != "全部" and category not in NewsAnalyzer.CHANNEL_FEEDS:
            category = "全部"

        query = str(params.get("query") or "").strip()
        top_k = ScheduleOptimizer.safe_int(params.get("top_k"), default=12, min_val=3, max_val=30)
        ticker = bool(params.get("ticker", params.get("speak", True)))
        force_refresh = bool(params.get("force_refresh", False))

        analyzer = NewsAnalyzer()
        payload = analyzer.build_daily_broadcast(
            category=category,
            query=query,
            top_k=top_k,
            force_refresh=force_refresh,
        )
        if not payload.get("is_live"):
            payload["auto_ticker"] = False
            err = payload.get("error") or "無法連線至 Google News RSS"
            return SkillResult(
                False,
                f"⚠️ 無法取得 Google News RSS 即時新聞：{err}\n（系統不會顯示寫死的假新聞，請確認網路後重試。）",
                data={"news_broadcast": payload},
            )

        payload["auto_ticker"] = ticker
        hot_str = "、".join([f"#{w}({c})" for w, c in payload["hot_keywords"][:5]]) or "無"
        top_lines = "\n".join(
            [
                f"  {i}. [{a['category']}] {a['title']}（{a['source']}）"
                for i, a in enumerate(payload["articles"][:5], 1)
            ]
        )
        ticker_note = "\n📺 已同步為你開啟小精靈頭條跑馬燈！" if ticker else ""
        msg = (
            f"📰 **Google News RSS 每日新聞抓取完成**（6 頻道共 {payload['total_scraped']} 則 → 去重 {payload['unique_count']} 則）\n"
            f"🔥 高頻關鍵字：{hot_str}\n"
            f"📌 精選焦點（完整清單已更新至「新聞播報」分頁）：\n{top_lines}{ticker_note}"
        )
        return SkillResult(True, msg, data={"news_broadcast": payload})
