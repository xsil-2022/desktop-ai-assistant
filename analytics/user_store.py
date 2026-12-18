import json
import threading
from pathlib import Path
from typing import Any

DEFAULT_WATCHLIST: list[tuple[str, str]] = [
    ("2330.TW", "台積電"),
    ("2454.TW", "聯發科"),
    ("2317.TW", "鴻海"),
    ("2308.TW", "台達電"),
    ("0050.TW", "元大台灣50"),
    ("NVDA", "NVIDIA"),
    ("AAPL", "Apple"),
    ("TSLA", "Tesla"),
]


class UserPreferencesStore:
    """持久化管理使用者的自選股清單與每日自訂待辦行程"""

    DEFAULT_STORE_PATH = Path(__file__).resolve().parent.parent / "logs" / "user_preferences.json"
    _lock = threading.RLock()

    def __init__(self, store_path: Path | None = None):
        self.store_path = store_path or self.DEFAULT_STORE_PATH

    def _read(self) -> dict[str, Any]:
        with self._lock:
            if not self.store_path.is_file():
                return {}
            try:
                data = json.loads(self.store_path.read_text(encoding="utf-8"))
                return data if isinstance(data, dict) else {}
            except (OSError, json.JSONDecodeError):
                return {}

    def _write(self, data: dict[str, Any]):
        with self._lock:
            try:
                self.store_path.parent.mkdir(parents=True, exist_ok=True)
                self.store_path.write_text(
                    json.dumps(data, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            except OSError:
                pass

    # ---------------- 自選股清單 ----------------
    def get_watchlist(self) -> list[tuple[str, str]]:
        data = self._read()
        raw = data.get("watchlist")
        if isinstance(raw, list) and raw:
            result: list[tuple[str, str]] = []
            for item in raw:
                if isinstance(item, (list, tuple)) and len(item) >= 2:
                    ticker = str(item[0]).strip().upper()
                    name = str(item[1]).strip()
                    if ticker:
                        result.append((ticker, name))
            if result:
                return result
        return list(DEFAULT_WATCHLIST)

    def save_watchlist(self, watchlist: list[tuple[str, str]]):
        data = self._read()
        data["watchlist"] = [[t, n] for t, n in watchlist]
        self._write(data)

    def add_stock(self, ticker: str, name: str) -> tuple[bool, list[tuple[str, str]]]:
        norm_t = ticker.strip().upper()
        wl = self.get_watchlist()
        if any(t.upper() == norm_t for t, _ in wl):
            return False, wl
        wl.append((norm_t, name.strip() or norm_t))
        self.save_watchlist(wl)
        return True, wl

    def remove_stock(self, target: str) -> tuple[bool, list[tuple[str, str]]]:
        key = target.strip().lower()
        wl = self.get_watchlist()
        new_wl = [
            (t, n)
            for t, n in wl
            if t.lower() != key and n.lower() != key and t.lower().replace(".tw", "") != key
        ]
        if len(new_wl) == len(wl):
            return False, wl
        self.save_watchlist(new_wl)
        return True, new_wl

    def reset_watchlist(self) -> list[tuple[str, str]]:
        wl = list(DEFAULT_WATCHLIST)
        self.save_watchlist(wl)
        return wl

    # ---------------- 每日自訂待辦 ----------------
    def get_custom_tasks(self) -> list[dict[str, Any]]:
        data = self._read()
        raw = data.get("custom_tasks")
        if isinstance(raw, list):
            return [x for x in raw if isinstance(x, dict) and str(x.get("name", "")).strip()]
        return []

    def save_custom_tasks(self, tasks: list[dict[str, Any]]):
        data = self._read()
        data["custom_tasks"] = tasks
        self._write(data)

    def add_custom_task(
        self,
        name: str,
        duration_min: int = 60,
        priority: int = 2,
        start_time: str = "",
    ) -> list[dict[str, Any]]:
        tasks = self.get_custom_tasks()
        entry: dict[str, Any] = {
            "name": name.strip(),
            "duration_min": max(15, int(duration_min)),
            "priority": priority if priority in (1, 2, 3) else 2,
        }
        if start_time.strip():
            entry["start_time"] = start_time.strip()
        tasks.append(entry)
        self.save_custom_tasks(tasks)
        return tasks

    def update_custom_task_time(
        self,
        name: str,
        start_time: str = "",
        duration_min: int | None = None,
        priority: int | None = None,
    ) -> tuple[bool, list[dict[str, Any]]]:
        """更新指定自訂行程的開始時間（空字串代表改回自動排程）、時長或優先度"""
        key = name.strip()
        tasks = self.get_custom_tasks()
        updated = False
        for item in tasks:
            if str(item.get("name", "")).strip() == key:
                if start_time.strip():
                    item["start_time"] = start_time.strip()
                else:
                    item.pop("start_time", None)
                if duration_min is not None:
                    item["duration_min"] = max(15, int(duration_min))
                if priority is not None and priority in (1, 2, 3):
                    item["priority"] = priority
                updated = True
                break
        if updated:
            self.save_custom_tasks(tasks)
        return updated, tasks

    def remove_custom_task(self, name: str) -> tuple[bool, list[dict[str, Any]]]:
        key = name.strip()
        tasks = self.get_custom_tasks()
        new_tasks = [t for t in tasks if str(t.get("name", "")).strip() != key]
        if len(new_tasks) == len(tasks):
            return False, tasks
        self.save_custom_tasks(new_tasks)
        return True, new_tasks

    def clear_custom_tasks(self):
        self.save_custom_tasks([])

    # ---------------- Google 日曆同步設定 ----------------
    def get_google_calendar_url(self) -> str:
        data = self._read()
        return str(data.get("google_calendar_ics_url") or "").strip()

    def save_google_calendar_url(self, ics_url: str):
        data = self._read()
        cleaned = ics_url.strip()
        if cleaned:
            data["google_calendar_ics_url"] = cleaned
        else:
            data.pop("google_calendar_ics_url", None)
        self._write(data)

    # ---------------- 自訂小助理立繪圖片 ----------------
    def get_custom_assistant_image(self) -> str:
        data = self._read()
        return str(data.get("custom_assistant_image") or "").strip()

    def save_custom_assistant_image(self, image_path: str):
        data = self._read()
        cleaned = image_path.strip()
        if cleaned:
            data["custom_assistant_image"] = cleaned
        else:
            data.pop("custom_assistant_image", None)
        self._write(data)
