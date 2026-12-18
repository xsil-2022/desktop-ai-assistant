import threading
from datetime import datetime
from typing import Any

from PyQt6.QtCore import QObject, QTimer

from analytics.google_calendar import GoogleCalendarSync
from analytics.news_fetcher import NewsAnalyzer
from analytics.schedule_optimizer import ScheduleOptimizer, TaskItem
from analytics.stock_analyzer import StockAnalyzer
from analytics.user_store import UserPreferencesStore
from core.signals import SignalBridge


class DailyBriefingScheduler(QObject):
    """每日定時情報與行程排程引擎（支援動態自選股、平行加速抓取與自訂生活行程）"""

    def __init__(
        self,
        signals: SignalBridge,
        watchlist: list[tuple[str, str]] | None = None,
        run_hour: int = 8,
        run_minute: int = 30,
        checkin_hour: int = 9,
        checkin_minute: int = 0,
        store: UserPreferencesStore | None = None,
    ):
        super().__init__()
        self.signals = signals
        self.store = store or UserPreferencesStore()
        self._explicit_watchlist = watchlist
        self.run_hour = run_hour
        self.run_minute = run_minute
        self.checkin_hour = checkin_hour
        self.checkin_minute = checkin_minute

        self.stock_analyzer = StockAnalyzer()
        self.news_analyzer = NewsAnalyzer()
        self.scheduler_opt = ScheduleOptimizer()

        self._ap_scheduler = None
        self._qt_timer = None
        self._last_run_date = ""
        self._last_checkin_date = ""
        self._run_lock = threading.Lock()
        self._news_lock = threading.Lock()
        self._checkin_lock = threading.Lock()
        self._stopped = False

    @property
    def watchlist(self) -> list[tuple[str, str]]:
        if self._explicit_watchlist is not None:
            return self._explicit_watchlist
        return self.store.get_watchlist()

    def start(self):
        """啟動每日背景定時任務（延遲載入 APScheduler 以加速啟動）"""
        self._stopped = False
        try:
            from apscheduler.schedulers.background import BackgroundScheduler
        except ImportError:
            BackgroundScheduler = None

        if BackgroundScheduler is not None:
            self._ap_scheduler = BackgroundScheduler()
            self._ap_scheduler.add_job(
                self.trigger_now,
                trigger="cron",
                hour=self.run_hour,
                minute=self.run_minute,
                id="daily_ai_briefing",
                replace_existing=True,
            )
            self._ap_scheduler.add_job(
                self.trigger_morning_checkin_now,
                trigger="cron",
                hour=self.checkin_hour,
                minute=self.checkin_minute,
                id="morning_schedule_checkin",
                replace_existing=True,
            )
            self._ap_scheduler.start()
        else:
            # 備援：每 30 秒檢查一次系統時間（觸發時改由背景執行緒跑網路抓取，不卡頓 UI）
            self._qt_timer = QTimer(self)
            self._qt_timer.timeout.connect(self._check_qt_schedule)
            self._qt_timer.start(30_000)

    def stop(self):
        self._stopped = True
        if self._ap_scheduler is not None:
            self._ap_scheduler.shutdown(wait=False)
            self._ap_scheduler = None
        if self._qt_timer is not None:
            self._qt_timer.stop()
            self._qt_timer = None

    def _check_qt_schedule(self):
        now = datetime.now()
        today = now.strftime("%Y-%m-%d")
        if (
            now.hour == self.run_hour
            and now.minute == self.run_minute
            and self._last_run_date != today
        ):
            self._last_run_date = today
            self.trigger_async()
        if (
            now.hour == self.checkin_hour
            and now.minute == self.checkin_minute
            and self._last_checkin_date != today
        ):
            self._last_checkin_date = today
            self.trigger_morning_checkin_async()

    def _load_today_tasks(self) -> list[TaskItem]:
        return self.scheduler_opt.tasks_from_records(self.store.get_custom_tasks())

    def build_briefing_payload(self) -> dict[str, Any]:
        """平行計算所有自選股技術指標、TF-IDF 新聞與今日生活行程簡報"""
        current_watchlist = self.watchlist
        stock_rows = self.stock_analyzer.analyze_watchlist(current_watchlist)

        query_terms = " ".join(name for _, name in current_watchlist[:6]) + " 股市 半導體 科技 利率"
        top_news = self.news_analyzer.rank_top_k_tfidf(query=query_terms, top_k=2)
        schedule_rows = self.scheduler_opt.optimize_daily_schedule(self._load_today_tasks())

        ok_count = sum(1 for r in stock_rows if r.get("ok"))
        stock_status = (
            f"取得 {ok_count}/{len(stock_rows)} 檔 Yahoo Finance 收盤價（僅供指標參考）"
            if ok_count > 0
            else f"⚠️ 0/{len(stock_rows)} 檔無法連線 Yahoo Finance（未產生模擬價格）"
        )
        headline_text = (
            " ｜ ".join([title for _, title in top_news])
            if top_news
            else "無法連線 Google News RSS（未顯示假新聞）"
        )
        now = datetime.now()
        summary = (
            f"【{now.month:02d}/{now.day:02d} {now.hour:02d}:{now.minute:02d} 每日摘要】"
            f"{stock_status}｜RSS：{headline_text}"
        )
        return {
            "summary": summary,
            "stocks": stock_rows,
            "schedule": schedule_rows,
        }

    def trigger_now(self) -> dict[str, Any]:
        """同步產出今日摘要與 6 頻道 Google News RSS 新聞並推播至儀表板（適用於背景執行緒或測試）"""
        payload = self.build_briefing_payload()
        news_payload = self.news_analyzer.build_daily_broadcast(top_k=15)
        if not self._stopped:
            # PyQt6 pyqtSignal 具備跨執行緒安全機制，會自動切回主執行緒更新畫面
            self.signals.news_broadcast_ready.emit(news_payload)
            self.signals.daily_briefing_ready.emit(payload)
        return payload

    def trigger_news_async(
        self,
        category: str = "全部",
        query: str = "",
        top_k: int = 15,
        auto_ticker: bool = False,
        force_refresh: bool = False,
    ):
        """非阻塞觸發：在背景執行緒抓取 6 頻道 Google News RSS 並推送至新聞分頁"""
        if not self._news_lock.acquire(blocking=False):
            return

        if not self._stopped:
            self.signals.pet_state_changed.emit("thinking")

        def _worker():
            try:
                news_payload = self.news_analyzer.build_daily_broadcast(
                    category=category,
                    query=query,
                    top_k=top_k,
                    force_refresh=force_refresh,
                )
                news_payload["auto_ticker"] = auto_ticker and bool(news_payload.get("is_live"))
                news_payload["switch_tab"] = True
                if not self._stopped:
                    self.signals.news_broadcast_ready.emit(news_payload)
            finally:
                self._news_lock.release()

        threading.Thread(target=_worker, name="RssNewsFetchThread", daemon=True).start()

    def trigger_async(self):
        """非阻塞觸發：在背景執行緒執行股市與 RSS 抓取，完全不卡頓畫面"""
        if not self._run_lock.acquire(blocking=False):
            return

        if not self._stopped:
            self.signals.pet_state_changed.emit("thinking")

        def _worker():
            try:
                self.trigger_now()
            finally:
                self._run_lock.release()

        thread = threading.Thread(target=_worker, name="DailyBriefingThread", daemon=True)
        thread.start()

    # ---------------- 每天早上 09:00 每日行程貼心詢問 ----------------
    def build_morning_checkin_payload(self) -> dict[str, Any]:
        """每天 09:00 同步 Google 日曆（若已連結）並組裝早安行程詢問訊息"""
        weekdays = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")
        now = datetime.now()
        date_label = f"{now.month} 月 {now.day} 日（{weekdays[now.weekday()]}）"

        cal_synced = False
        cal_events: list[dict[str, Any]] = []
        if self.store.get_google_calendar_url():
            cal_synced, _, cal_events = GoogleCalendarSync.sync_configured_calendar(
                store=self.store
            )

        schedule_rows = self.scheduler_opt.optimize_daily_schedule(self._load_today_tasks())
        saved_custom = self.store.get_custom_tasks()

        lines = [
            f"☀️ **早安！現在是 {self.checkin_hour:02d}:{self.checkin_minute:02d}（{date_label}）囉！**"
        ]
        if cal_synced and cal_events:
            ev_lines = [
                f"  • {ev.get('start_time', '09:00')}｜{ev.get('name', '')}"
                for ev in cal_events[:5]
            ]
            lines.append("📆 我剛幫你從 **Google 日曆**同步到今天已排好的活動：")
            lines.append("\n".join(ev_lines))
        elif saved_custom:
            lines.append(f"📋 你目前在「📅 每日行程」裡已經存了 {len(saved_custom)} 項待辦。")

        lines.append(
            "✨ **今天還想安排哪些行程呢？**\n"
            "直接打字告訴我就好（例如：`下午 2 點半去健身房、晚上 7 點跟朋友吃晚餐`），\n"
            "或是切到「📅 每日行程」分頁自選時間，也能一鍵同步到 Google 日曆喔！"
        )

        return {
            "message": "\n".join(lines),
            "speech": "☀️ 早安 9 點囉！今天想怎麼排行程呢？",
            "date_label": date_label,
            "calendar_synced": cal_synced,
            "calendar_event_count": len(cal_events),
            "schedule": schedule_rows,
        }

    def trigger_morning_checkin_now(self) -> dict[str, Any]:
        """同步觸發 09:00 早安行程詢問並發送訊號給主視窗與小精靈"""
        payload = self.build_morning_checkin_payload()
        if not self._stopped:
            self.signals.morning_schedule_checkin.emit(payload)
        return payload

    def trigger_morning_checkin_async(self):
        """非阻塞觸發早安行程詢問（供右鍵測試與背景排程使用）"""
        if not self._checkin_lock.acquire(blocking=False):
            return

        def _worker():
            try:
                self.trigger_morning_checkin_now()
            finally:
                self._checkin_lock.release()

        threading.Thread(target=_worker, name="MorningCheckinThread", daemon=True).start()
