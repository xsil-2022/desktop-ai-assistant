from typing import Any, ClassVar

from analytics.news_fetcher import NewsAnalyzer
from analytics.stock_analyzer import StockAnalyzer
from core.base_skill import BaseSkill, RiskLevel, SkillResult


class StockReportSkill(BaseSkill):
    name = "analyze_stock_and_news"
    description = "使用滑動視窗均線、線段樹與動態規劃最大回撤分析指定股票走勢，並透過 TF-IDF 篩選相關國際財經新聞"
    risk_level = RiskLevel.LOW
    parameters_schema: ClassVar[dict[str, Any]] = {
        "ticker": "string: 股票代號，例如 2330.TW, 2454.TW, NVDA, AAPL",
        "name": "string (optional): 股票中文顯示名稱",
    }

    def execute(self, params: dict[str, Any]) -> SkillResult:
        raw_ticker = str(params.get("ticker") or "2330.TW").strip()
        raw_name = str(params.get("name") or "").strip()

        analyzer = StockAnalyzer()
        norm_ticker, default_name = analyzer.normalize_ticker(raw_ticker)
        display_name = raw_name or default_name
        report = analyzer.analyze_ticker(norm_ticker, display_name)
        raw = report["raw"]

        news_query = f"{display_name or norm_ticker} {norm_ticker} 半導體 股市 科技"
        news_hits = NewsAnalyzer().rank_top_k_tfidf(query=news_query, top_k=2)
        news_str = "\n".join([f"  • {title}" for _, title in news_hits]) or "  • 暫無相關焦點新聞"

        msg = (
            f"📈 {report['name']} 分析完成：\n"
            f"• 最新價位：{report['price']}\n"
            f"• 均線訊號：{report['ma']}\n"
            f"• 20日線段樹區間：{raw['range_20d_low']} ~ {raw['range_20d_high']}\n"
            f"• DP 最大回撤：{raw['max_drawdown_pct']}%（區間最大波段漲幅 {raw['best_swing_gain_pct']}%）\n"
            f"📰 TF-IDF 焦點情勢：\n{news_str}"
        )
        headline = news_hits[0][1] if news_hits else "已完成技術指標掃描"
        return SkillResult(
            True,
            msg,
            data={
                "summary": f"已完成 {report['name']} 技術指標分析｜焦點：{headline}",
                "stocks": [report],
                "report": report,
            },
        )
