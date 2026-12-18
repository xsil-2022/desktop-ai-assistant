import os
import re
import urllib.request
import uuid
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

from analytics.schedule_optimizer import ScheduleOptimizer
from analytics.user_store import UserPreferencesStore

# 台灣標準時間（UTC+8），不依賴 tzdata 套件也能在 Windows Python 3.13 穩定運作
TAIPEI_TZ = timezone(timedelta(hours=8))

GOOGLE_CALENDAR_HOME_URL = "https://calendar.google.com/calendar/u/0/r"
GOOGLE_CALENDAR_SETTINGS_URL = "https://calendar.google.com/calendar/u/0/r/settings"
GOOGLE_CALENDAR_IMPORT_URL = "https://calendar.google.com/calendar/u/0/r/settings/export"

_WEEKDAY_MAP = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}


class GoogleCalendarSync:
    """Google 日曆整合引擎：支援一鍵網頁新增、整天 .ics 匯出，以及 iCal 私密網址即時同步今日行程"""

    DEFAULT_EXPORT_PATH = Path(__file__).resolve().parent.parent / "logs" / "today_schedule.ics"

    @staticmethod
    def normalize_ics_url(raw_url: str) -> str:
        """支援貼上 https:// 或 webcal:// 格式的 Google 日曆 iCal 網址"""
        url = str(raw_url or "").strip()
        if not url:
            return ""
        if url.lower().startswith("webcal://"):
            url = "https://" + url[len("webcal://") :]
        return url

    @staticmethod
    def build_add_event_url(
        title: str,
        start_time: str,
        duration_min: int = 60,
        target_date: date | None = None,
        details: str = "由「桌面 AI 智慧助手」建立的每日行程",
    ) -> str:
        """產生 Google 日曆官方快速新增活動連結（免金鑰、一鍵開啟並自動帶入日期與時段）"""
        day = target_date or datetime.now(TAIPEI_TZ).date()
        start_min = ScheduleOptimizer.parse_time_str(start_time)
        if start_min is None:
            start_min = 9 * 60
        start_dt = datetime(day.year, day.month, day.day, start_min // 60, start_min % 60)
        end_dt = start_dt + timedelta(minutes=max(15, int(duration_min)))
        dates_param = f"{start_dt.strftime('%Y%m%dT%H%M%S')}/{end_dt.strftime('%Y%m%dT%H%M%S')}"
        query = urlencode(
            {
                "action": "TEMPLATE",
                "text": title.strip() or "今日行程",
                "dates": dates_param,
                "details": details,
                "ctz": "Asia/Taipei",
            },
            quote_via=quote,
        )
        return f"https://calendar.google.com/calendar/render?{query}"

    @staticmethod
    def _ics_escape(text: str) -> str:
        return (
            text.replace("\\", "\\\\")
            .replace(";", r"\;")
            .replace(",", r"\,")
            .replace("\r\n", r"\n")
            .replace("\n", r"\n")
        )

    @classmethod
    def export_schedule_to_ics(
        cls,
        rows: list[dict[str, str]],
        target_date: date | None = None,
        output_path: Path | None = None,
    ) -> tuple[Path, int]:
        """將今日排定好的行程表匯出為標準 RFC-5545 .ics 檔（可直接匯入 Google 日曆）"""
        day = target_date or datetime.now(TAIPEI_TZ).date()
        out_path = output_path or cls.DEFAULT_EXPORT_PATH
        out_path.parent.mkdir(parents=True, exist_ok=True)

        dtstamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        lines = [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//Desktop AI Assistant//Daily Schedule//ZH",
            "CALSCALE:GREGORIAN",
            "X-WR-CALNAME:桌面 AI 每日行程",
            "X-WR-TIMEZONE:Asia/Taipei",
        ]

        exported_count = 0
        for row in rows:
            time_str = str(row.get("time", "")).strip()
            task_name = str(row.get("task", "")).strip()
            priority = str(row.get("priority", "")).strip()
            m = re.match(r"(\d{2}):(\d{2})\s*-\s*(\d{2}):(\d{2})", time_str)
            if not m or not task_name:
                continue

            sh, sm, eh, em = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
            start_dt = datetime(day.year, day.month, day.day, sh, sm)
            end_dt = datetime(day.year, day.month, day.day, eh, em)
            if end_dt <= start_dt:
                end_dt += timedelta(days=1)

            uid = f"{uuid.uuid4().hex}@desktop-ai-assistant"
            lines.extend(
                [
                    "BEGIN:VEVENT",
                    f"UID:{uid}",
                    f"DTSTAMP:{dtstamp}",
                    f"DTSTART;TZID=Asia/Taipei:{start_dt.strftime('%Y%m%dT%H%M%S')}",
                    f"DTEND;TZID=Asia/Taipei:{end_dt.strftime('%Y%m%dT%H%M%S')}",
                    f"SUMMARY:{cls._ics_escape(task_name)}",
                    f"DESCRIPTION:{cls._ics_escape(f'步調：{priority}（由桌面 AI 智慧助手匯出）')}",
                    "END:VEVENT",
                ]
            )
            exported_count += 1

        lines.append("END:VCALENDAR")
        out_path.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
        return out_path, exported_count

    # ---------------- iCal (.ics) 解析與即時同步 ----------------
    @staticmethod
    def _unfold_ics_lines(ics_text: str) -> list[str]:
        raw_lines = ics_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        unfolded: list[str] = []
        for line in raw_lines:
            if line.startswith((" ", "\t")) and unfolded:
                unfolded[-1] += line[1:]
            else:
                unfolded.append(line)
        return unfolded

    @staticmethod
    def _ics_unescape(text: str) -> str:
        return (
            text.replace(r"\n", " ")
            .replace(r"\N", " ")
            .replace(r"\,", ",")
            .replace(r"\;", ";")
            .replace(r"\\", "\\")
            .strip()
        )

    @staticmethod
    def _parse_ics_dt(raw_val: str) -> tuple[datetime | None, bool]:
        """解析 iCal 時間值，回傳 (台北時間 datetime, 是否全天事件)"""
        val = raw_val.strip()
        # 全天事件 YYYYMMDD
        if re.fullmatch(r"\d{8}", val):
            dt = datetime(int(val[0:4]), int(val[4:6]), int(val[6:8]), 9, 0, tzinfo=TAIPEI_TZ)
            return dt, True
        # UTC 時間 YYYYMMDDTHHMMSSZ
        m_utc = re.fullmatch(r"(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z", val)
        if m_utc:
            dt_utc = datetime(
                int(m_utc.group(1)),
                int(m_utc.group(2)),
                int(m_utc.group(3)),
                int(m_utc.group(4)),
                int(m_utc.group(5)),
                int(m_utc.group(6)),
                tzinfo=UTC,
            )
            return dt_utc.astimezone(TAIPEI_TZ), False
        # 本地／指定時區時間 YYYYMMDDTHHMMSS
        m_loc = re.fullmatch(r"(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})", val)
        if m_loc:
            dt_loc = datetime(
                int(m_loc.group(1)),
                int(m_loc.group(2)),
                int(m_loc.group(3)),
                int(m_loc.group(4)),
                int(m_loc.group(5)),
                int(m_loc.group(6)),
                tzinfo=TAIPEI_TZ,
            )
            return dt_loc, False
        return None, False

    @classmethod
    def _rrule_matches_date(cls, start_dt: datetime, rrule: str, target_day: date) -> bool:
        """支援常見的 Google 日曆重複規則（每日／每週重複、UNTIL、COUNT、BYDAY）"""
        start_day = start_dt.date()
        if target_day < start_day:
            return False
        parts: dict[str, str] = {}
        for seg in rrule.split(";"):
            if "=" in seg:
                k, v = seg.split("=", 1)
                parts[k.strip().upper()] = v.strip().upper()

        freq = parts.get("FREQ", "")
        interval = max(1, int(parts["INTERVAL"])) if parts.get("INTERVAL", "").isdigit() else 1

        if "UNTIL" in parts:
            until_dt, _ = cls._parse_ics_dt(parts["UNTIL"])
            if until_dt is not None and target_day > until_dt.date():
                return False

        count_limit = int(parts["COUNT"]) if parts.get("COUNT", "").isdigit() else None
        delta_days = (target_day - start_day).days

        if freq == "DAILY":
            if delta_days % interval != 0:
                return False
            return count_limit is None or (delta_days // interval) < count_limit

        if freq == "WEEKLY":
            weeks_diff = (
                (target_day - timedelta(days=target_day.weekday()))
                - (start_day - timedelta(days=start_day.weekday()))
            ).days // 7
            if weeks_diff < 0 or weeks_diff % interval != 0:
                return False
            if "BYDAY" in parts:
                allowed = {
                    _WEEKDAY_MAP[d[-2:]]
                    for d in parts["BYDAY"].split(",")
                    if d[-2:] in _WEEKDAY_MAP
                }
                if target_day.weekday() not in allowed:
                    return False
            elif target_day.weekday() != start_day.weekday():
                return False
            return count_limit is None or (weeks_diff // interval) < count_limit

        return False

    @classmethod
    def parse_ics_events_for_date(
        cls,
        ics_text: str,
        target_date: date | None = None,
    ) -> list[dict[str, Any]]:
        """從 iCal 文字解析出指定日期的所有 Google 日曆行程，轉為系統任務格式"""
        day = target_date or datetime.now(TAIPEI_TZ).date()
        lines = cls._unfold_ics_lines(ics_text)

        events: list[dict[str, Any]] = []
        in_event = False
        cur: dict[str, str] = {}

        for line in lines:
            upper = line.strip().upper()
            if upper == "BEGIN:VEVENT":
                in_event = True
                cur = {}
                continue
            if upper == "END:VEVENT" and in_event:
                in_event = False
                if cur.get("STATUS", "").upper() == "CANCELLED":
                    continue
                summary = cls._ics_unescape(cur.get("SUMMARY", ""))
                if not summary:
                    continue
                start_dt, is_all_day = cls._parse_ics_dt(cur.get("DTSTART", ""))
                if start_dt is None:
                    continue

                matches = start_dt.date() == day
                if not matches and cur.get("RRULE"):
                    matches = cls._rrule_matches_date(start_dt, cur["RRULE"], day)
                if not matches:
                    continue

                end_dt, _ = cls._parse_ics_dt(cur.get("DTEND", ""))
                if is_all_day:
                    start_str = "09:00"
                    dur_min = 60
                else:
                    start_str = f"{start_dt.hour:02d}:{start_dt.minute:02d}"
                    if end_dt is not None and end_dt > start_dt:
                        dur_min = max(15, min(720, int((end_dt - start_dt).total_seconds() // 60)))
                    else:
                        dur_min = 60

                display_name = summary if summary.startswith("📆") else f"📆 {summary}"
                events.append(
                    {
                        "name": display_name,
                        "duration_min": dur_min,
                        "priority": 1,
                        "start_time": start_str,
                        "source": "google_calendar",
                    }
                )
                continue

            if in_event and ":" in line:
                key_part, val_part = line.split(":", 1)
                base_key = key_part.split(";", 1)[0].strip().upper()
                if base_key in ("SUMMARY", "DTSTART", "DTEND", "RRULE", "STATUS"):
                    cur[base_key] = val_part.strip()

        events.sort(key=lambda e: str(e.get("start_time", "99:99")))
        return events

    @classmethod
    def fetch_today_events_from_ics_url(
        cls,
        ics_url: str,
        target_date: date | None = None,
        timeout: float = 8.0,
    ) -> list[dict[str, Any]]:
        """透過 Google 日曆 iCal 私密網址抓取今日行程"""
        url = cls.normalize_ics_url(ics_url)
        if not url:
            raise ValueError("尚未設定 Google 日曆 iCal 網址")
        if not url.lower().startswith(("http://", "https://")):
            raise ValueError("Google 日曆 iCal 網址必須以 https:// 或 webcal:// 開頭")

        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Desktop-AI-Assistant/1.0 (GoogleCalendarSync)"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw_bytes = resp.read()
        ics_text = raw_bytes.decode("utf-8-sig", errors="replace")
        return cls.parse_ics_events_for_date(ics_text, target_date=target_date)

    @staticmethod
    def merge_calendar_events_into_store(
        store: UserPreferencesStore,
        calendar_events: list[dict[str, Any]],
    ) -> tuple[int, list[dict[str, Any]]]:
        """將同步到的 Google 日曆行程合併進使用者每日行程（自動去重、保留既有自訂行程）"""
        existing = store.get_custom_tasks()
        seen_keys = {
            (str(it.get("name", "")).strip(), str(it.get("start_time", "")).strip())
            for it in existing
        }
        added = 0
        merged = list(existing)
        for ev in calendar_events:
            key = (str(ev.get("name", "")).strip(), str(ev.get("start_time", "")).strip())
            if key not in seen_keys:
                merged.append(ev)
                seen_keys.add(key)
                added += 1
        if added > 0:
            store.save_custom_tasks(merged)
        return added, merged

    @classmethod
    def sync_configured_calendar(
        cls,
        store: UserPreferencesStore | None = None,
        target_date: date | None = None,
    ) -> tuple[bool, str, list[dict[str, Any]]]:
        """若已設定 iCal 網址（UI 設定檔或 .env），自動同步今日 Google 日曆行程"""
        pref = store or UserPreferencesStore()
        url = pref.get_google_calendar_url() or os.getenv("GOOGLE_CALENDAR_ICS_URL", "").strip()
        if not url:
            return False, "尚未連結 Google 日曆 iCal 網址。", []
        try:
            events = cls.fetch_today_events_from_ics_url(url, target_date=target_date)
        except Exception as exc:
            return False, f"同步 Google 日曆失敗：{exc}", []

        if not events:
            return True, "已連線 Google 日曆，今天日曆上目前沒有排定活動喔！", []

        added, _ = cls.merge_calendar_events_into_store(pref, events)
        if added > 0:
            return (
                True,
                f"已從 Google 日曆同步今日共 {len(events)} 筆活動（新加入 {added} 筆至每日行程）！",
                events,
            )
        return True, f"Google 日曆今日 {len(events)} 筆活動都已經在你的每日行程裡囉！", events
