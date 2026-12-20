import os
import webbrowser
from typing import Any, ClassVar

from analytics.google_calendar import (
    GOOGLE_CALENDAR_HOME_URL,
    GOOGLE_CALENDAR_IMPORT_URL,
    GoogleCalendarSync,
)
from analytics.schedule_optimizer import ScheduleOptimizer
from analytics.user_store import UserPreferencesStore
from core.base_skill import BaseSkill, RiskLevel, SkillResult


class GoogleCalendarSkill(BaseSkill):
    name = "google_calendar"
    description = (
        "連結與同步 Google 日曆：支援從 Google 日曆 iCal 網址同步今日活動 (sync)、"
        "一鍵用網頁把指定行程加入 Google 日曆 (add_web)、匯出整天行程 .ics 檔 (export_ics)、"
        "或直接開啟 Google 日曆網頁 (open)"
    )
    risk_level = RiskLevel.LOW
    parameters_schema: ClassVar[dict[str, Any]] = {
        "action": "string: 'sync' 同步今日日曆 | 'add_web' 網頁新增單筆活動 | 'export_ics' 匯出整天 .ics | 'open' 開啟 Google 日曆",
        "title": "string (optional, action='add_web' 時的活動名稱)",
        "start_time": "string (optional, HH:MM 如 '14:30')",
        "duration_min": "int (optional, 活動時長分鐘，預設 60)",
        "ics_url": "string (optional, 若使用者貼上 Google 日曆 iCal 私密網址則順手儲存並同步)",
    }

    def execute(self, params: dict[str, Any]) -> SkillResult:
        action = str(params.get("action") or "sync").strip().lower()
        store = UserPreferencesStore()
        optimizer = ScheduleOptimizer()

        raw_url = str(params.get("ics_url") or "").strip()
        if raw_url:
            norm_input_url = GoogleCalendarSync.normalize_ics_url(raw_url)
            try:
                GoogleCalendarSync.validate_ics_url(norm_input_url)
            except ValueError as exc:
                return SkillResult(False, f"⚠️ Google 日曆 iCal 網址無效：{exc}")
            store.save_google_calendar_url(norm_input_url)

        if action == "open":
            webbrowser.open(GOOGLE_CALENDAR_HOME_URL)
            return SkillResult(True, "已為你開啟 Google 日曆網頁版！📆")

        if action == "add_web":
            title = str(params.get("title") or "").strip()
            start_time = str(params.get("start_time") or "").strip()
            duration_min = ScheduleOptimizer.parse_duration_min(
                params.get("duration_min"), default=60
            )
            if not title:
                saved = store.get_custom_tasks()
                if saved:
                    title = str(saved[0].get("name", "今日行程"))
                    start_time = start_time or str(saved[0].get("start_time", "09:00"))
                    duration_min = ScheduleOptimizer.parse_duration_min(
                        saved[0].get("duration_min"), default=60
                    )
                else:
                    title = "今日重點行程"
            url = GoogleCalendarSync.build_add_event_url(
                title=title,
                start_time=start_time or "09:00",
                duration_min=duration_min,
            )
            webbrowser.open(url)
            return SkillResult(
                True,
                f"已開啟 Google 日曆幫你預填「{title}」（{start_time or '09:00'}／{duration_min} 分鐘），按一下「儲存」就完成同步囉！📆",
            )

        if action == "export_ics":
            tasks = optimizer.tasks_from_records(store.get_custom_tasks(), prefix="u")
            rows = optimizer.optimize_daily_schedule(tasks)
            out_path, count = GoogleCalendarSync.export_schedule_to_ics(rows)
            webbrowser.open(GOOGLE_CALENDAR_IMPORT_URL)
            return SkillResult(
                True,
                f"已將今日共 **{count} 個時段**匯出為 `{out_path.name}`（路徑：`{out_path}`），並開啟 Google 日曆匯入頁面，選取檔案即可整天匯入！📆",
            )

        # 預設：同步今日 Google 日曆活動到每日行程
        ics_url = (
            store.get_google_calendar_url() or os.getenv("GOOGLE_CALENDAR_ICS_URL", "").strip()
        )
        if not ics_url:
            return SkillResult(
                False,
                "還沒連結 Google 日曆喔！請切到「📅 每日行程」分頁點「📆 Google 日曆」貼上你的 iCal 網址，就能一鍵自動同步，或是直接選單筆加入／匯出 .ics！",
            )

        ok, msg, _events = GoogleCalendarSync.sync_configured_calendar(store=store)
        if not ok:
            return SkillResult(False, msg)

        tasks = optimizer.tasks_from_records(store.get_custom_tasks(), prefix="u")
        rows = optimizer.optimize_daily_schedule(tasks)
        return SkillResult(
            True,
            f"📆 {msg}",
            data={
                "summary": msg,
                "schedule": rows,
                "switch_tab": True,
            },
        )
