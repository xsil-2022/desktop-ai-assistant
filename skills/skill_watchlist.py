from typing import Any, ClassVar

from analytics.stock_analyzer import StockAnalyzer
from analytics.user_store import UserPreferencesStore
from core.base_skill import BaseSkill, RiskLevel, SkillResult


class WatchlistSkill(BaseSkill):
    name = "manage_watchlist"
    description = "管理每日簡報的自選關注股票清單：支援新增 (add)、移除 (remove)、查看 (list)、重設預設 (reset)，並即時更新股市儀表板"
    risk_level = RiskLevel.LOW
    parameters_schema: ClassVar[dict[str, Any]] = {
        "action": "string: 'add' | 'remove' | 'list' | 'reset'",
        "tickers": "list[string] (optional): 要新增或移除的股票代號或中文名稱，例如 ['AMD', '00878', '長榮']",
    }

    def __init__(self, store: UserPreferencesStore | None = None):
        self._store = store
        self._prev_watchlist: list[tuple[str, str]] | None = None

    @property
    def is_undoable(self) -> bool:
        """僅在實際修改過自選股清單時才推入復原堆疊，純查詢 list 不佔用復原次數"""
        return self._prev_watchlist is not None

    @staticmethod
    def _normalize_list(raw: Any) -> list[str]:
        if raw is None:
            return []
        if isinstance(raw, str):
            parts = raw.replace("、", ",").replace("，", ",").split(",")
            return [p.strip() for p in parts if p.strip()]
        if isinstance(raw, (list, tuple)):
            return [str(x).strip() for x in raw if str(x).strip()]
        return []

    def execute(self, params: dict[str, Any]) -> SkillResult:
        action = str(params.get("action") or "list").strip().lower()
        targets = self._normalize_list(params.get("tickers") or params.get("ticker"))
        store = self._store or UserPreferencesStore()
        analyzer = StockAnalyzer()
        self._prev_watchlist = None

        if action == "add":
            if not targets:
                return SkillResult(
                    False, "請告訴我要加入哪些股票代號或名稱喔（例如：00878、AMD、長榮）！"
                )
            before_wl = store.get_watchlist()
            added: list[str] = []
            existed: list[str] = []
            for raw in targets:
                ticker, default_name = analyzer.normalize_ticker(raw)
                display = default_name or raw
                ok, _ = store.add_stock(ticker, display)
                label = f"{display} ({ticker})" if display.upper() != ticker.upper() else ticker
                (added if ok else existed).append(label)
            if added:
                self._prev_watchlist = before_wl
            wl = store.get_watchlist()
            stock_rows = analyzer.analyze_watchlist(wl)
            parts = []
            if added:
                parts.append(f"已將 {'、'.join(added)} 加入每日簡報自選清單！")
            if existed:
                parts.append(f"{'、'.join(existed)} 原本就在清單裡了。")
            parts.append(f"目前共追蹤 {len(wl)} 檔股票，已同步更新儀表板。")
            return SkillResult(
                True,
                " ".join(parts),
                data={
                    "summary": f"自選股清單已更新（目前追蹤 {len(wl)} 檔股票）",
                    "stocks": stock_rows,
                },
            )

        if action == "remove":
            if not targets:
                return SkillResult(False, "請告訴我要移除哪一支股票喔！")
            before_wl = store.get_watchlist()
            removed: list[str] = []
            not_found: list[str] = []
            for raw in targets:
                ticker, _ = analyzer.normalize_ticker(raw)
                ok, _ = store.remove_stock(ticker)
                if not ok:
                    ok, _ = store.remove_stock(raw)
                (removed if ok else not_found).append(raw)
            if removed:
                self._prev_watchlist = before_wl
            wl = store.get_watchlist()
            stock_rows = analyzer.analyze_watchlist(wl)
            parts = []
            if removed:
                parts.append(f"已從自選清單移除 {'、'.join(removed)}。")
            if not_found:
                parts.append(f"清單裡沒有找到 {'、'.join(not_found)}。")
            parts.append(f"目前剩餘追蹤 {len(wl)} 檔股票。")
            return SkillResult(
                bool(removed),
                " ".join(parts),
                data={
                    "summary": f"自選股清單已更新（目前追蹤 {len(wl)} 檔股票）",
                    "stocks": stock_rows,
                },
            )

        if action == "reset":
            before_wl = store.get_watchlist()
            wl = store.reset_watchlist()
            if wl != before_wl:
                self._prev_watchlist = before_wl
            stock_rows = analyzer.analyze_watchlist(wl)
            return SkillResult(
                True,
                f"已重設為預設的 {len(wl)} 檔台美股熱門追蹤清單，並同步更新儀表板！",
                data={
                    "summary": f"已重設預設自選股清單（{len(wl)} 檔）",
                    "stocks": stock_rows,
                },
            )

        wl = store.get_watchlist()
        names = "、".join([f"{n} ({t})" if n.upper() != t.upper() else t for t, n in wl])
        return SkillResult(True, f"目前每日簡報追蹤共 {len(wl)} 檔股票：{names}")

    def undo(self) -> SkillResult:
        if self._prev_watchlist is None:
            return SkillResult(False, "沒有可復原的自選股清單變更紀錄。")
        store = self._store or UserPreferencesStore()
        analyzer = StockAnalyzer()
        restored_wl = list(self._prev_watchlist)
        store.save_watchlist(restored_wl)
        self._prev_watchlist = None
        stock_rows = analyzer.analyze_watchlist(restored_wl)
        return SkillResult(
            True,
            f"已將自選股清單復原回修改前的 **{len(restored_wl)} 檔**股票並同步更新「自選股市」分頁！",
            data={
                "summary": f"已復原自選股清單（共 {len(restored_wl)} 檔股票）",
                "stocks": stock_rows,
            },
        )
