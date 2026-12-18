import re
from datetime import datetime
from typing import Any, ClassVar

from analytics.schedule_optimizer import ScheduleOptimizer
from analytics.user_store import UserPreferencesStore
from core.base_skill import BaseSkill, RiskLevel, SkillResult


class DailyScheduleSkill(BaseSkill):
    name = "optimize_daily_schedule"
    description = (
        "查詢／匯報使用者目前排好的每日行程（mode='view'，不改動原行程），"
        "或在明確要求時新增 (append)、重排 (replace)、重設 (reset) 生活行程"
    )
    risk_level = RiskLevel.LOW
    parameters_schema: ClassVar[dict[str, Any]] = {
        "custom_tasks": (
            "list (optional): 待辦任務清單，每項可為字串或物件 "
            "{'name': '去健身房', 'duration_min': 60, 'priority': 1|2|3, 'start_time': '14:30' (選填, HH:MM 固定時段)}；"
            "若使用者只是要『查看／匯報今天行程』請務必留空並將 mode 設為 'view'"
        ),
        "mode": (
            "string (optional): 'view' 唯讀查詢與匯報現有行程（未提供 custom_tasks 時的預設）"
            " | 'append' 追加到現有行程（有既有自訂行程時的預設）"
            " | 'replace' 明確全部取代 | 'reset' 恢復預設日常作息"
        ),
    }

    def __init__(self, store: UserPreferencesStore | None = None):
        self._store = store
        self._prev_tasks: list[dict[str, Any]] | None = None

    @property
    def is_undoable(self) -> bool:
        """僅在實際修改過行程清單時才推入復原堆疊，純查詢 view 不佔用復原堆疊"""
        return self._prev_tasks is not None

    @staticmethod
    def format_schedule_report(rows: list[dict[str, str]], is_view_only: bool = True) -> str:
        """將現有行程表格式化為清晰、帶目前時間進度提醒的文字匯報"""
        if not rows:
            return (
                "📅 目前今天還沒有安排任何行程喔～你可以到「📅 每日行程」分頁自由新增並自選時間！"
            )

        now = datetime.now()
        now_min = now.hour * 60 + now.minute
        current_item: str | None = None
        next_item: str | None = None

        for r in rows:
            m = re.match(r"(\d{2}):(\d{2})\s*-\s*(\d{2}):(\d{2})", str(r.get("time", "")))
            if not m:
                continue
            s_min = int(m.group(1)) * 60 + int(m.group(2))
            e_min = int(m.group(3)) * 60 + int(m.group(4))
            label = f"{r['time']}「{r['task']}」"
            if s_min <= now_min < e_min and current_item is None:
                current_item = label
            elif s_min >= now_min and next_item is None:
                next_item = label

        lines = [f"  • {r['time']}｜{r['task']}（{r['priority']}）" for r in rows]
        header = (
            f"📅 幫你匯報今天已排好的行程（共 {len(rows)} 個時段）："
            if is_view_only
            else "📅 今日智慧行程表已更新完成："
        )
        parts = [header, "\n".join(lines)]
        if is_view_only:
            if current_item:
                parts.append(f"⏰ 目前正在進行：{current_item}")
            if next_item:
                parts.append(f"🔜 接下來即將進行：{next_item}")
            elif not current_item:
                parts.append("🌙 今天的表定行程都已經告一段落囉，好好放鬆休息吧！")
        return "\n".join(parts)

    @staticmethod
    def _parse_task_entry(raw: Any, idx: int) -> dict[str, Any] | None:
        if isinstance(raw, dict):
            name = str(raw.get("name") or raw.get("task") or "").strip()
            if not name:
                return None
            dur = max(15, int(raw.get("duration_min") or 60))
            prio = int(raw.get("priority") or (1 if idx == 0 else 2))
            prio = prio if prio in (1, 2, 3) else 2
            entry: dict[str, Any] = {"name": name, "duration_min": dur, "priority": prio}
            start_time = ScheduleOptimizer.normalize_time_str(
                raw.get("start_time") or raw.get("time")
            )
            if start_time:
                entry["start_time"] = start_time
            return entry
        name = str(raw or "").strip()
        if not name:
            return None
        entry = {"name": name, "duration_min": 60, "priority": 1 if idx == 0 else 2}
        inline_time = ScheduleOptimizer.normalize_time_str(name)
        if inline_time:
            entry["start_time"] = inline_time
        return entry

    def execute(self, params: dict[str, Any]) -> SkillResult:
        optimizer = ScheduleOptimizer()
        store = self._store or UserPreferencesStore()
        raw_mode = str(params.get("mode") or "").strip().lower()
        custom = params.get("custom_tasks")
        self._prev_tasks = None

        if isinstance(custom, str) and custom.strip():
            custom = [p.strip() for p in re.split(r"[、,，\n;；]+", custom) if p.strip()]

        has_custom = isinstance(custom, list) and bool(custom)
        if raw_mode:
            mode = raw_mode
        elif not has_custom:
            mode = "view"
        else:
            mode = "append" if store.get_custom_tasks() else "replace"

        is_view_only = mode == "view"

        if mode == "view":
            tasks = optimizer.tasks_from_records(store.get_custom_tasks(), prefix="u")
        elif mode == "reset":
            before = store.get_custom_tasks()
            if before:
                self._prev_tasks = before
            store.clear_custom_tasks()
            tasks = optimizer.get_default_tasks()
        elif has_custom:
            before = store.get_custom_tasks()
            parsed = [
                entry
                for i, item in enumerate(custom)
                if (entry := self._parse_task_entry(item, i)) is not None
            ]
            if parsed:
                self._prev_tasks = before
                if mode == "append" and before:
                    combined = before + parsed
                    store.save_custom_tasks(combined)
                    source_list = combined
                else:
                    store.save_custom_tasks(parsed)
                    source_list = parsed
                tasks = optimizer.tasks_from_records(source_list, prefix="c")
            else:
                is_view_only = True
                tasks = optimizer.tasks_from_records(before, prefix="u")
        else:
            is_view_only = True
            tasks = optimizer.tasks_from_records(store.get_custom_tasks(), prefix="u")

        rows = optimizer.optimize_daily_schedule(tasks)
        msg = self.format_schedule_report(rows, is_view_only=is_view_only)
        return SkillResult(
            True,
            msg,
            data={
                "summary": (
                    f"已匯報今日行程（共 {len(rows)} 個時段）"
                    if is_view_only
                    else f"已為你安排好 {len(rows)} 個時段的今日生活與工作行程。"
                ),
                "schedule": rows,
                "switch_tab": not is_view_only,
            },
        )

    def undo(self) -> SkillResult:
        if self._prev_tasks is None:
            return SkillResult(False, "沒有可復原的行程表變更紀錄。")
        optimizer = ScheduleOptimizer()
        store = self._store or UserPreferencesStore()
        restored = [dict(item) for item in self._prev_tasks]
        store.save_custom_tasks(restored)
        self._prev_tasks = None
        tasks = optimizer.tasks_from_records(restored, prefix="u")
        rows = optimizer.optimize_daily_schedule(tasks)
        return SkillResult(
            True,
            f"已將今日行程表復原回修改前的狀態（共 {len(rows)} 個時段），並同步更新「每日行程」分頁！",
            data={
                "summary": f"已復原每日行程表（共 {len(rows)} 個時段）",
                "schedule": rows,
                "switch_tab": True,
            },
        )
