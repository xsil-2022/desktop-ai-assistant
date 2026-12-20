import ipaddress
import os
import re
import socket
import urllib.request
import uuid
import zoneinfo
from datetime import UTC, date, datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import quote, urlencode, urlparse

from analytics.schedule_optimizer import ScheduleOptimizer
from analytics.user_store import UserPreferencesStore

# 台灣標準時間（UTC+8），不依賴 tzdata 套件也能在 Windows Python 3.13 穩定運作
TAIPEI_TZ = timezone(timedelta(hours=8))

GOOGLE_CALENDAR_HOME_URL = "https://calendar.google.com/calendar/u/0/r"
GOOGLE_CALENDAR_SETTINGS_URL = "https://calendar.google.com/calendar/u/0/r/settings"
GOOGLE_CALENDAR_IMPORT_URL = "https://calendar.google.com/calendar/u/0/r/settings/export"

_WEEKDAY_MAP = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}

# 常見 Windows / IANA 時區固定偏移備援表（當環境無 tzdata 或匯出檔帶 Windows 時區名稱時使用）
_FALLBACK_TZ_HOURS: dict[str, float] = {
    "UTC": 0,
    "ETC/UTC": 0,
    "GMT": 0,
    "ASIA/TAIPEI": 8,
    "TAIPEI STANDARD TIME": 8,
    "CHINA STANDARD TIME": 8,
    "ASIA/SHANGHAI": 8,
    "ASIA/HONG_KONG": 8,
    "ASIA/SINGAPORE": 8,
    "ASIA/TOKYO": 9,
    "TOKYO STANDARD TIME": 9,
    "ASIA/SEOUL": 9,
    "KOREA STANDARD TIME": 9,
    "EUROPE/LONDON": 0,
    "EUROPE/BERLIN": 1,
    "EUROPE/PARIS": 1,
    "AMERICA/NEW_YORK": -5,
    "EASTERN STANDARD TIME": -5,
    "AMERICA/CHICAGO": -6,
    "CENTRAL STANDARD TIME": -6,
    "AMERICA/DENVER": -7,
    "MOUNTAIN STANDARD TIME": -7,
    "AMERICA/LOS_ANGELES": -8,
    "PACIFIC STANDARD TIME": -8,
    "AUSTRALIA/SYDNEY": 10,
}


class _SafeExternalRedirectHandler(urllib.request.HTTPRedirectHandler):
    """防止惡意網址透過 HTTP 301/302 轉址繞過 SSRF 檢查連往 127.0.0.1 或內網"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        GoogleCalendarSync.validate_ics_url(newurl, resolve_dns=True)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class GoogleCalendarSync:
    """Google 日曆整合引擎：支援一鍵網頁新增、整天 .ics 匯出，以及 iCal 私密網址即時同步今日行程"""

    DEFAULT_EXPORT_PATH = Path(__file__).resolve().parent.parent / "logs" / "today_schedule.ics"
    MAX_ICS_BYTES: ClassVar[int] = 5 * 1024 * 1024  # 5 MB 回應上限，防止異常大檔耗盡記憶體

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
    def _check_ip_is_public(ip_str: str):
        ip_obj = ipaddress.ip_address(ip_str)
        if (
            ip_obj.is_loopback
            or ip_obj.is_private
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        ):
            raise ValueError(f"基於安全考量，禁止連線至本機或內網位址（{ip_str}）")

    @classmethod
    def validate_ics_url(cls, raw_url: str, resolve_dns: bool = False) -> str:
        """檢查 iCal 網址協定與目標主機，封鎖 localhost 與私有內網位址（防範 SSRF）"""
        url = cls.normalize_ics_url(raw_url)
        if not url:
            raise ValueError("尚未設定 Google 日曆 iCal 網址")
        parsed = urlparse(url)
        if parsed.scheme.lower() not in ("http", "https"):
            raise ValueError("Google 日曆 iCal 網址必須以 https:// 或 webcal:// 開頭")
        host = (parsed.hostname or "").strip().lower()
        if not host:
            raise ValueError("Google 日曆 iCal 網址缺少有效的主機名稱")
        if host in ("localhost", "localhost.localdomain") or host.endswith((".local", ".internal")):
            raise ValueError("基於安全考量，禁止連線至本機或內部網域名稱")

        # 若直接輸入 IP 位址，立即檢查是否為本機或私網
        try:
            cls._check_ip_is_public(host)
        except ValueError as exc:
            if "禁止連線" in str(exc):
                raise
            # 非 IP 字串（一般網域名稱），若需實際連線則進一步檢查 DNS 解析結果
            if resolve_dns:
                port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
                try:
                    infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
                except socket.gaierror as dns_exc:
                    raise ConnectionError(f"無法解析日曆伺服器網域（{host}）") from dns_exc
                for info in infos:
                    cls._check_ip_is_public(str(info[4][0]))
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
    def _resolve_tzinfo(tzid: str | None) -> tzinfo:
        cleaned = (tzid or "").strip().strip('"')
        if not cleaned:
            return TAIPEI_TZ
        try:
            return zoneinfo.ZoneInfo(cleaned)
        except Exception:
            offset_hr = _FALLBACK_TZ_HOURS.get(cleaned.upper())
            if offset_hr is not None:
                return timezone(timedelta(hours=offset_hr))
            return TAIPEI_TZ

    @staticmethod
    def _extract_param(key_part: str, param_name: str) -> str:
        target = param_name.upper() + "="
        for seg in key_part.split(";")[1:]:
            if seg.strip().upper().startswith(target):
                return seg.strip().split("=", 1)[1].strip().strip('"')
        return ""

    @classmethod
    def _parse_ics_dt(cls, raw_val: str, tzid: str | None = None) -> tuple[datetime | None, bool]:
        """解析 iCal 時間值並依 TZID 正確換算為台北時間，回傳 (台北時間 datetime, 是否全天事件)"""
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
        # 指定 TZID 或本地時間 YYYYMMDDTHHMMSS
        m_loc = re.fullmatch(r"(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})", val)
        if m_loc:
            src_tz = cls._resolve_tzinfo(tzid)
            dt_loc = datetime(
                int(m_loc.group(1)),
                int(m_loc.group(2)),
                int(m_loc.group(3)),
                int(m_loc.group(4)),
                int(m_loc.group(5)),
                int(m_loc.group(6)),
                tzinfo=src_tz,
            )
            return dt_loc.astimezone(TAIPEI_TZ), False
        return None, False

    @classmethod
    def _rrule_matches_date(cls, start_dt: datetime, rrule: str, target_day: date) -> bool:
        """支援常見的 Google 日曆重複規則（每日／每週／每月／每年重複、UNTIL、COUNT、BYDAY）"""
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

        if freq == "MONTHLY":
            months_diff = (target_day.year - start_day.year) * 12 + (
                target_day.month - start_day.month
            )
            if months_diff < 0 or months_diff % interval != 0 or target_day.day != start_day.day:
                return False
            return count_limit is None or (months_diff // interval) < count_limit

        if freq == "YEARLY":
            years_diff = target_day.year - start_day.year
            if (
                years_diff < 0
                or years_diff % interval != 0
                or (target_day.month, target_day.day) != (start_day.month, start_day.day)
            ):
                return False
            return count_limit is None or (years_diff // interval) < count_limit

        return False

    @classmethod
    def parse_ics_events_for_date(
        cls,
        ics_text: str,
        target_date: date | None = None,
    ) -> list[dict[str, Any]]:
        """從 iCal 文字解析出指定日期的所有 Google 日曆行程（含 TZID 換算、EXDATE 取消過濾與 RECURRENCE-ID 改期覆蓋）"""
        day = target_date or datetime.now(TAIPEI_TZ).date()
        lines = cls._unfold_ics_lines(ics_text)

        raw_vevents: list[dict[str, Any]] = []
        in_event = False
        cur: dict[str, Any] = {}

        for line in lines:
            upper = line.strip().upper()
            if upper == "BEGIN:VEVENT":
                in_event = True
                cur = {"EXDATES": []}
                continue
            if upper == "END:VEVENT" and in_event:
                in_event = False
                raw_vevents.append(cur)
                continue
            if in_event and ":" in line:
                key_part, val_part = line.split(":", 1)
                base_key = key_part.split(";", 1)[0].strip().upper()
                tzid = cls._extract_param(key_part, "TZID")
                val_clean = val_part.strip()
                if base_key == "EXDATE":
                    cur["EXDATES"].append((val_clean, tzid))
                elif base_key in ("DTSTART", "DTEND", "RECURRENCE-ID"):
                    cur[base_key] = (val_clean, tzid)
                elif base_key in ("SUMMARY", "RRULE", "STATUS", "UID"):
                    cur[base_key] = val_clean

        # 先收集所有單次改期覆蓋（UID + RECURRENCE-ID 原日期），避免原母體重複規則在同一天重複出現
        overridden_uid_dates: set[tuple[str, date]] = set()
        for ev in raw_vevents:
            uid = str(ev.get("UID") or "")
            rec_pair = ev.get("RECURRENCE-ID")
            if uid and isinstance(rec_pair, tuple):
                rec_dt, _ = cls._parse_ics_dt(rec_pair[0], rec_pair[1])
                if rec_dt is not None:
                    overridden_uid_dates.add((uid, rec_dt.date()))

        events: list[dict[str, Any]] = []
        for cur in raw_vevents:
            if str(cur.get("STATUS") or "").upper() == "CANCELLED":
                continue
            summary = cls._ics_unescape(str(cur.get("SUMMARY") or ""))
            if not summary:
                continue
            dtstart_pair = cur.get("DTSTART")
            if not isinstance(dtstart_pair, tuple):
                continue
            start_dt, is_all_day = cls._parse_ics_dt(dtstart_pair[0], dtstart_pair[1])
            if start_dt is None:
                continue

            dtend_pair = cur.get("DTEND")
            end_dt = (
                cls._parse_ics_dt(dtend_pair[0], dtend_pair[1])[0]
                if isinstance(dtend_pair, tuple)
                else None
            )

            exdates: set[date] = set()
            for ex_raw, ex_tz in cur.get("EXDATES", []):
                for tok in ex_raw.split(","):
                    ex_dt, _ = cls._parse_ics_dt(tok, ex_tz)
                    if ex_dt is not None:
                        exdates.add(ex_dt.date())

            uid = str(cur.get("UID") or "")
            is_override_instance = "RECURRENCE-ID" in cur
            rrule_str = str(cur.get("RRULE") or "")

            if is_all_day and end_dt is not None and end_dt.date() > start_dt.date():
                matches = start_dt.date() <= day < end_dt.date()
            else:
                matches = start_dt.date() == day

            if not matches and rrule_str:
                matches = cls._rrule_matches_date(start_dt, rrule_str, day)

            if matches and not is_override_instance:
                if day in exdates:
                    continue
                if rrule_str and uid and (uid, day) in overridden_uid_dates:
                    continue
            if not matches:
                continue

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

        events.sort(key=lambda e: str(e.get("start_time", "99:99")))
        return events

    @classmethod
    def fetch_today_events_from_ics_url(
        cls,
        ics_url: str,
        target_date: date | None = None,
        timeout: float = 8.0,
    ) -> list[dict[str, Any]]:
        """透過 Google 日曆 iCal 私密網址抓取今日行程（含 SSRF 內網阻擋與 5 MB 回應大小上限）"""
        url = cls.validate_ics_url(ics_url, resolve_dns=True)
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Desktop-AI-Assistant/1.0 (GoogleCalendarSync)"},
        )
        opener = urllib.request.build_opener(_SafeExternalRedirectHandler)
        with opener.open(req, timeout=timeout) as resp:
            raw_bytes = resp.read(cls.MAX_ICS_BYTES + 1)
        if len(raw_bytes) > cls.MAX_ICS_BYTES:
            raise ValueError("iCal 回應檔案超過 5 MB 安全上限，已中止讀取")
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
