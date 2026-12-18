from typing import Any, ClassVar

from analytics.news_fetcher import NewsAnalyzer
from analytics.stock_analyzer import StockAnalyzer
from core.base_skill import BaseSkill, RiskLevel, SkillResult


class StockReportSkill(BaseSkill):
    name = "analyze_stock_and_news"
    description = (
        "向 Yahoo Finance 抓取近 60 日收盤價，計算滑動均線與動態規劃最大回撤（僅供指標觀察，非投資建議），"
        "並透過 Google News RSS TF-IDF 篩選相關新聞"
    )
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

        if not report.get("ok"):
            err = report.get("error") or "無法取得歷史收盤價"
            msg = (
                f"⚠️ 無法取得 {report['name']} 的 Yahoo Finance 真實報價：{err}\n"
                "（系統不會以亂數編造股價或投資建議，請確認股票代號正確且網路連線正常。）"
            )
            return SkillResult(
                False,
                msg,
                data={
                    "summary": f"⚠️ {report['name']} 報價抓取失敗（未產生模擬價格）",
                    "stocks": [report],
                    "report": report,
                },
            )

        news_query = f"{display_name or norm_ticker} {norm_ticker} 半導體 股市 科技"
        news_hits = NewsAnalyzer().rank_top_k_tfidf(query=news_query, top_k=2)
        news_str = (
            "\n".join([f"  • {title}" for _, title in news_hits])
            or "  • 暫無符合條件的 Google News RSS 新聞（或目前離線）"
        )

        msg = (
            f"📈 {report['name']} 技術指標查詢完成（資料來源：Yahoo Finance 近 60 日收盤價，僅供學習參考、非投資建議）：\n"
            f"• 最新收盤：{report['price']}\n"
            f"• 均線觀察：{report['ma']}\n"
            f"• 近 20 日區間：{raw['range_20d_low']} ~ {raw['range_20d_high']}\n"
            f"• 60 日最大回撤：{raw['max_drawdown_pct']}%（區間最大單次波段漲幅 {raw['best_swing_gain_pct']}%）\n"
            f"📰 Google News RSS 相關標題：\n{news_str}"
        )
        headline = news_hits[0][1] if news_hits else "已完成收盤價指標計算"
        return SkillResult(
            True,
            msg,
            data={
                "summary": f"已完成 {report['name']} 指標查詢｜相關新聞：{headline}",
                "stocks": [report],
                "report": report,
            },
        )
