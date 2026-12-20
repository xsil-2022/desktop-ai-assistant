import heapq
import re
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, ClassVar


@dataclass
class TaskItem:
    task_id: str
    name: str
    duration_min: int  # 預估耗時（分鐘）
    priority: int = 2  # 1: 高優先, 2: 中優先, 3: 一般
    deadline_min: int = 18 * 60  # 截止時間（以 00:00 起的分鐘數計，例如 18:00 = 1080）
    depends_on: list[str] = field(default_factory=list)
    start_min: int | None = None  # 選填：使用者自選的固定開始時間（0~1439 分鐘）


class ScheduleOptimizer:
    """使用 Min-Heap + 貪婪區間排程與拓撲相依檢查，支援固定自選時段與自動補位排程"""

    BUFFER_MIN: ClassVar[int] = 10  # 相鄰任務間預設緩衝（分鐘）

    PRIORITY_BADGE: ClassVar[dict[int, str]] = {
        1: "🔥 優先處理",
        2: "✨ 適度安排",
        3: "🌿 輕鬆彈性",
    }

    _ZH_DIGITS: ClassVar[dict[str, int]] = {
        "零": 0,
        "一": 1,
        "二": 2,
        "兩": 2,
        "三": 3,
        "四": 4,
        "五": 5,
        "六": 6,
        "七": 7,
        "八": 8,
        "九": 9,
        "十": 10,
    }

    @classmethod
    def safe_int(
        cls,
        raw: Any,
        default: int,
        min_val: int | None = None,
        max_val: int | None = None,
    ) -> int:
        """容錯整數解析：支援 '12'、'10則'、'十則'、浮點數或 None，絕不拋出 ValueError"""
        val: int | None = None
        if isinstance(raw, bool):
            val = default
        elif isinstance(raw, (int, float)):
            val = int(raw)
        elif raw is not None:
            text = str(raw).strip()
            m_num = re.search(r"-?\d+(?:\.\d+)?", text)
            if m_num:
                val = int(float(m_num.group(0)))
            elif text:
                for ch, num in cls._ZH_DIGITS.items():
                    if ch in text:
                        val = num
                        break
        if val is None:
            val = default
        if min_val is not None:
            val = max(min_val, val)
        if max_val is not None:
            val = min(max_val, val)
        return val

    @classmethod
    def parse_duration_min(
        cls,
        raw: Any,
        default: int = 60,
        min_val: int = 15,
        max_val: int = 1440,
    ) -> int:
        """容錯時長解析：支援 60、'60分鐘'、'90m'、'1小時'、'1.5小時'、'半小時' 等格式"""
        if raw is None or isinstance(raw, bool):
            return max(min_val, min(max_val, default))
        if isinstance(raw, (int, float)):
            return max(min_val, min(max_val, int(raw)))
        text = str(raw).strip().lower()
        if not text:
            return max(min_val, min(max_val, default))
        if "半小時" in text or "半鐘頭" in text:
            return max(min_val, min(max_val, 30))
        m_hr = re.search(r"(\d+(?:\.\d+)?)\s*(?:小時|鐘頭|hr|hrs|hour|hours)", text)
        if m_hr:
            mins = round(float(m_hr.group(1)) * 60)
            return max(min_val, min(max_val, mins))
        return cls.safe_int(text, default=default, min_val=min_val, max_val=max_val)

    @classmethod
    def parse_priority(cls, raw: Any, default: int = 2) -> int:
        """容錯優先度解析：支援 1|2|3 或 '高'/'中'/'低'/'high'/'low' 等文字標籤"""
        if isinstance(raw, int) and not isinstance(raw, bool):
            return raw if raw in (1, 2, 3) else default
        if raw is not None:
            text = str(raw).strip().lower()
            if text in ("1", "高", "優先", "緊急", "重要", "high", "urgent", "p1"):
                return 1
            if text in ("2", "中", "適度", "普通", "medium", "normal", "p2"):
                return 2
            if text in ("3", "低", "一般", "輕鬆", "彈性", "low", "easy", "p3"):
                return 3
            m = re.search(r"[123]", text)
            if m:
                return int(m.group(0))
        return default

    @staticmethod
    def _fmt_time(total_minutes: int) -> str:
        hh = (total_minutes // 60) % 24
        mm = total_minutes % 60
        return f"{hh:02d}:{mm:02d}"

    @classmethod
    def parse_time_str(cls, raw: Any) -> int | None:
        """解析自選時間（支援 '14:30'、'8:00'、'下午2點半'、'晚上7點' 或整數分鐘）；自動排程回傳 None"""
        if raw is None:
            return None
        if isinstance(raw, int):
            return raw if 0 <= raw < 24 * 60 else None
        text = str(raw).strip()
        if not text or any(k in text.lower() for k in ("自動", "auto", "none", "不指定")):
            return None

        # 標準 HH:MM（含全形冒號）
        m = re.search(r"(\d{1,2})\s*[:：]\s*(\d{2})", text)
        if m:
            hh, mm = int(m.group(1)), int(m.group(2))
            if any(k in text for k in ("下午", "晚上", "傍晚", "pm", "PM")) and 1 <= hh <= 11:
                hh += 12
            if 0 <= hh <= 23 and 0 <= mm <= 59:
                return hh * 60 + mm
            return None

        # 中文口語時間（如「早上8點半」、「下午3點15分」、「晚上7點」），排除「第2點／3點重點／點心」等非時間語境
        m_zh = re.search(
            r"(?<![第共有這那幾列講])(\d{1,2})\s*[點時]"
            r"(?!重點|筆記|意見|建議|結論|要求|事項|問題|原因|原則|心得|看法|想法|心)"
            r"(?:\s*(半|\d{1,2})\s*分?)?",
            text,
        )
        if m_zh:
            hh = int(m_zh.group(1))
            min_tok = m_zh.group(2)
            mm = 30 if min_tok == "半" else (int(min_tok) if min_tok else 0)
            if any(k in text for k in ("下午", "晚上", "傍晚", "晚間")) and 1 <= hh <= 11:
                hh += 12
            elif "凌晨" in text and hh == 12:
                hh = 0
            if 0 <= hh <= 23 and 0 <= mm <= 59:
                return hh * 60 + mm
        return None

    @classmethod
    def extract_inline_time_str(cls, task_title: str) -> str:
        """從自然語言待辦標題擷取明確開始時間（避免把『複習第2點筆記／整理3點重點』誤判成凌晨 02:00）"""
        text = str(task_title or "").strip()
        if not text:
            return ""
        # 1. 明確 HH:MM（前後非數字）
        m_colon = re.search(
            r"(?:早上|上午|中午|下午|傍晚|晚上|晚間|凌晨)?\s*(?<!\d)\d{1,2}\s*[:：]\s*\d{2}(?!\d)",
            text,
        )
        if m_colon:
            return cls.normalize_time_str(m_colon.group(0))
        # 2. 帶有時段詞（早上／下午／晚上等）或位於句首的「X點(半/Y分)」
        m_period = re.search(
            r"(?:(?:早上|上午|中午|下午|傍晚|晚上|晚間|凌晨)\s*\d{1,2}\s*[點時](?:\s*(?:半|\d{1,2})\s*分?)?)"
            r"|(?:^\s*(?<![第共有])(\d{1,2})\s*[點時](?!重點|筆記|意見|建議|結論|要求|事項|問題|原因|原則|心得|心)(?:\s*(?:半|\d{1,2})\s*分?)?)",
            text,
        )
        if m_period:
            return cls.normalize_time_str(m_period.group(0))
        return ""

    @classmethod
    def normalize_time_str(cls, raw: Any) -> str:
        """將時間輸入標準化為 'HH:MM'，無效或自動排程則回傳空字串"""
        mins = cls.parse_time_str(raw)
        return cls._fmt_time(mins) if mins is not None else ""

    @staticmethod
    def _find_next_free_start(
        cursor: int,
        duration: int,
        blocked: list[tuple[int, int]],
    ) -> int:
        """讓彈性任務自動繞開午休與使用者自選的固定時段（不重疊）"""
        pos = cursor
        changed = True
        while changed:
            changed = False
            end_pos = pos + duration
            for b_start, b_end in blocked:
                if pos < b_end and end_pos > b_start:
                    pos = max(pos, b_end)
                    changed = True
                    break
        return pos

    def optimize_daily_schedule(
        self,
        tasks: list[TaskItem],
        day_start_min: int = 9 * 60,
        day_end_min: int = 18 * 60,
        lunch_break: tuple[int, int] = (12 * 60, 13 * 60),
    ) -> list[dict[str, str]]:
        """
        輸出相容介面表格的排程列表：
        [{"time": "09:00 - 11:00", "task": "...", "priority": "..."}]
        - 有指定 start_min 的任務固定在自選時段（不受 09:00~18:00 限制），並記錄結束時間供相依任務遵循
        - 未指定 start_min 的任務由 Min-Heap 依優先度與相依關係自動填入空檔，不會早於任何前置任務完成時間
        """
        if not tasks:
            return []

        task_map: dict[str, TaskItem] = {}
        for t in tasks:
            if t.task_id in task_map:
                raise ValueError(f"排程任務 ID 重複：{t.task_id}")
            task_map[t.task_id] = t

        adj: dict[str, list[str]] = defaultdict(list)
        in_degree: dict[str, int] = {t.task_id: 0 for t in tasks}

        for t in tasks:
            seen_deps: set[str] = set()
            for dep in t.depends_on:
                if dep in task_map and dep not in seen_deps:
                    seen_deps.add(dep)
                    adj[dep].append(t.task_id)
                    in_degree[t.task_id] += 1

        # 0. 先做 Kahn 拓撲可達性檢查，僅預占無循環相依的固定任務（避免循環任務被排入又重複報 Cycle）
        check_deg = dict(in_degree)
        reach_q: deque[str] = deque(tid for tid, deg in check_deg.items() if deg == 0)
        acyclic_ids: set[str] = set()
        while reach_q:
            tid = reach_q.popleft()
            acyclic_ids.add(tid)
            for nxt_id in adj[tid]:
                check_deg[nxt_id] -= 1
                if check_deg[nxt_id] == 0:
                    reach_q.append(nxt_id)

        break_start, break_end = lunch_break
        timed_entries: list[tuple[int, dict[str, str]]] = []
        overflow_rows: list[dict[str, str]] = []
        scheduled_ids: set[str] = set()
        pinned_blocks: list[tuple[int, int]] = []
        pinned_intervals: dict[str, tuple[int, int]] = {}
        pinned_overlap_ids: set[str] = set()

        # 1. 先預占所有無循環相依的自選固定時段，並偵測固定時段彼此是否重疊
        pinned_tasks = sorted(
            [t for t in tasks if t.start_min is not None and t.task_id in acyclic_ids],
            key=lambda x: (x.start_min or 0, x.priority, x.task_id),
        )
        for task in pinned_tasks:
            assert task.start_min is not None
            dur = max(5, int(task.duration_min))
            start_t = task.start_min
            end_t = start_t + dur
            if any(start_t < b_end and end_t > b_start for b_start, b_end in pinned_blocks):
                pinned_overlap_ids.add(task.task_id)
            pinned_intervals[task.task_id] = (start_t, end_t)
            pinned_blocks.append((start_t, end_t))

        # 2. 使用 Min-Heap + 拓撲順序安排任務：
        #    - 固定任務保留自選時段，同時記錄其結束時間並推進相依任務的最早可開始時間
        #    - 彈性任務以自身前置完成時間為下界，透過 occupied_blocks 填入最早不重疊空檔
        min_heap: list[tuple[int, int, int, str]] = []
        for t in tasks:
            if in_degree[t.task_id] == 0:
                safe_dur = max(5, int(t.duration_min))
                heapq.heappush(min_heap, (t.priority, t.deadline_min, safe_dur, t.task_id))

        has_lunch = break_end > break_start and not any(
            b_start < break_end and b_end > break_start for b_start, b_end in pinned_blocks
        )
        buf = self.BUFFER_MIN
        # 彈性任務須避開所有已占用時段（自選固定時段與已排入彈性任務皆保留前後 10 分鐘緩衝）
        occupied_blocks: list[tuple[int, int]] = sorted(
            (max(0, b_start - buf), b_end + buf) for b_start, b_end in pinned_blocks
        )

        # 記錄每個任務的實際結束時間、前置任務要求的最早開始時間，以及前置是否已順延
        task_end_min: dict[str, int] = {}
        dep_ready_min: dict[str, int] = {t.task_id: day_start_min for t in tasks}
        dep_raw_end_min: dict[str, int] = {t.task_id: 0 for t in tasks}
        dep_overflowed: set[str] = set()
        overflowed_ids: set[str] = set()
        lunch_inserted = False

        while min_heap:
            prio, deadline, duration, tid = heapq.heappop(min_heap)
            task = task_map[tid]
            scheduled_ids.add(tid)
            badge = self.PRIORITY_BADGE.get(prio, "🟢 一般")

            if task.start_min is not None:
                start_t, end_t = pinned_intervals[tid]
                notes: list[str] = []
                if tid in pinned_overlap_ids:
                    notes.append("⚠️ 時段重疊")
                if tid in dep_overflowed:
                    notes.append("⚠️ 前置已順延")
                elif start_t < dep_raw_end_min[tid]:
                    notes.append("⚠️ 早於前置任務")
                note_suffix = f" {' '.join(notes)}" if notes else ""
                timed_entries.append(
                    (
                        start_t,
                        {
                            "time": f"{self._fmt_time(start_t)} - {self._fmt_time(end_t)}",
                            "task": task.name,
                            "priority": f"{badge} · 📌 自選{note_suffix}",
                        },
                    )
                )
                # 記錄固定任務結束時間（若其前置更晚完成，亦保留傳遞相依下界）
                task_end_min[tid] = max(end_t, dep_raw_end_min[tid])
            elif tid in dep_overflowed:
                overflowed_ids.add(tid)
                overflow_rows.append(
                    {
                        "time": "順延至明日",
                        "task": f"{task.name} ({duration}分)",
                        "priority": f"{badge} / 前置任務已順延",
                    }
                )
            else:
                earliest = dep_ready_min[tid]
                # 繞開已固定的自選時段與先前排入的彈性任務
                start_t = self._find_next_free_start(earliest, duration, occupied_blocks)

                # 若彈性任務會撞到午休且使用者未在午休自選固定行程，則先排入午休緩衝並鎖定午休區間
                if (
                    has_lunch
                    and not lunch_inserted
                    and start_t < break_end
                    and (start_t + duration) > break_start
                ):
                    timed_entries.append(
                        (
                            break_start,
                            {
                                "time": f"{self._fmt_time(break_start)} - {self._fmt_time(break_end)}",
                                "task": "🍱 午餐與散步充能時間",
                                "priority": "☕ 休息緩衝",
                            },
                        )
                    )
                    lunch_inserted = True
                    occupied_blocks.append((break_start, break_end))
                    occupied_blocks.sort()
                    start_t = self._find_next_free_start(
                        max(start_t, break_end), duration, occupied_blocks
                    )

                end_t = start_t + duration

                if end_t > day_end_min:
                    overflowed_ids.add(tid)
                    overflow_rows.append(
                        {
                            "time": "順延至明日",
                            "task": f"{task.name} ({duration}分)",
                            "priority": f"{badge} / 今日時段已滿",
                        }
                    )
                else:
                    status_note = " ⚠️ 超過截止" if end_t > deadline else ""
                    timed_entries.append(
                        (
                            start_t,
                            {
                                "time": f"{self._fmt_time(start_t)} - {self._fmt_time(end_t)}",
                                "task": task.name,
                                "priority": f"{badge}{status_note}",
                            },
                        )
                    )
                    task_end_min[tid] = end_t
                    occupied_blocks.append((max(0, start_t - buf), end_t + buf))
                    occupied_blocks.sort()

            # 解鎖依賴此任務的後續任務並傳遞實際結束時間／順延狀態
            finished_at = task_end_min.get(tid)
            is_overflowed = tid in overflowed_ids or (
                task.start_min is not None and tid in dep_overflowed
            )
            for nxt_id in adj[tid]:
                if is_overflowed:
                    dep_overflowed.add(nxt_id)
                if finished_at is not None:
                    dep_raw_end_min[nxt_id] = max(dep_raw_end_min[nxt_id], finished_at)
                    dep_ready_min[nxt_id] = max(dep_ready_min[nxt_id], finished_at + buf)
                in_degree[nxt_id] -= 1
                if in_degree[nxt_id] == 0:
                    nxt = task_map[nxt_id]
                    safe_dur = max(5, int(nxt.duration_min))
                    heapq.heappush(
                        min_heap,
                        (nxt.priority, nxt.deadline_min, safe_dur, nxt.task_id),
                    )

        # 依時間先後排序所有已排定時段
        timed_entries.sort(key=lambda pair: pair[0])
        scheduled_rows = [row for _, row in timed_entries]
        scheduled_rows.extend(overflow_rows)

        # 偵測循環相依任務，避免靜默遺漏
        if len(scheduled_ids) != len(tasks):
            blocked = [t.name for t in tasks if t.task_id not in scheduled_ids]
            scheduled_rows.append(
                {
                    "time": "無法排程",
                    "task": f"循環相依未排入：{', '.join(blocked)}",
                    "priority": "⚠️ Cycle Detected",
                }
            )

        return scheduled_rows

    @staticmethod
    def get_default_tasks() -> list[TaskItem]:
        """貼近真實日常節奏的預設行程清單（工作／學習、生活瑣事與休息運動均衡安排）"""
        return [
            TaskItem(
                "t1",
                "☕ 晨間暖身：喝杯水、看一下今日重點待辦",
                30,
                priority=1,
                deadline_min=10 * 60,
            ),
            TaskItem(
                "t2",
                "🎯 上午專注時段：處理今天最重要的核心事項",
                110,
                priority=1,
                deadline_min=12 * 60,
                depends_on=["t1"],
            ),
            TaskItem("t3", "📬 整理訊息、信件與零碎生活待辦", 60, priority=2, deadline_min=15 * 60),
            TaskItem(
                "t4", "🌤️ 下午推進次要任務或個人學習／閱讀", 80, priority=2, deadline_min=17 * 60
            ),
            TaskItem(
                "t5",
                "🏃 輕度伸展運動、散步買點喜歡的點心或晚餐",
                45,
                priority=3,
                deadline_min=18 * 60,
            ),
        ]

    @classmethod
    def tasks_from_records(
        cls,
        records: list[dict[str, Any]] | None,
        prefix: str = "u",
    ) -> list[TaskItem]:
        """將儲存的任務字典列表轉換為 TaskItem 清單；若為空則回傳預設日常行程"""
        if not records:
            return cls.get_default_tasks()
        tasks = [
            TaskItem(
                task_id=f"{prefix}{i}",
                name=name,
                duration_min=cls.parse_duration_min(item.get("duration_min"), default=60),
                priority=cls.parse_priority(item.get("priority"), default=2),
                start_min=cls.parse_time_str(item.get("start_time")),
            )
            for i, item in enumerate(records)
            if isinstance(item, dict) and (name := str(item.get("name", "")).strip())
        ]
        return tasks or cls.get_default_tasks()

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
            is_active = (
                (s_min <= now_min < e_min)
                if e_min > s_min
                else (now_min >= s_min or now_min < e_min)
            )
            if is_active and current_item is None:
                current_item = label
            elif s_min > now_min and next_item is None:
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
