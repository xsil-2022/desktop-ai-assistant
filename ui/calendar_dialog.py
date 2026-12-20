import contextlib
import os
import subprocess
import sys
import threading
import webbrowser
from collections.abc import Callable
from typing import Any

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from analytics.google_calendar import (
    GOOGLE_CALENDAR_HOME_URL,
    GOOGLE_CALENDAR_IMPORT_URL,
    GOOGLE_CALENDAR_SETTINGS_URL,
    GoogleCalendarSync,
)
from analytics.user_store import UserPreferencesStore


class GoogleCalendarDialog(QDialog):
    """Google 日曆雙向連結設定與同步視窗（免 Google Cloud 申請即可同步與匯出）"""

    _sync_finished = pyqtSignal(int, bool, str)  # ty: ignore[missing-argument]

    def __init__(
        self,
        store: UserPreferencesStore,
        get_schedule_rows: Callable[[], list[dict[str, str]]],
        get_selected_row: Callable[[], dict[str, Any] | None],
        on_schedule_synced: Callable[[str], None],
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.store = store
        self._get_schedule_rows = get_schedule_rows
        self._get_selected_row = get_selected_row
        self._on_schedule_synced = on_schedule_synced
        self._sync_in_progress = False
        self._sync_seq = 0
        self._closed = False
        self._cancel_event = threading.Event()
        self._sync_thread: threading.Thread | None = None
        self._sync_finished.connect(self._on_sync_finished)

        self.setWindowTitle("📆 連結與同步 Google 日曆")
        self.setMinimumWidth(600)
        self.setStyleSheet("""
            QDialog {
                background-color: #1A1B26;
                color: #D9E0EE;
                font-family: "Microsoft JhengHei", "Segoe UI", sans-serif;
                font-size: 13px;
            }
            QLabel#CardTitle {
                color: #89B4FA;
                font-size: 14px;
                font-weight: bold;
            }
            QLabel#HintText {
                color: #A6ADC8;
                font-size: 12px;
                line-height: 1.4;
            }
            QLabel#StatusBox {
                background-color: #161722;
                border: 1px solid #2F354F;
                border-radius: 12px;
                padding: 10px 12px;
                color: #A6E3A1;
            }
            QLineEdit {
                background-color: #161722;
                color: #E2E8F8;
                border: 1px solid #343852;
                border-radius: 12px;
                padding: 9px 12px;
            }
            QLineEdit:focus {
                border: 1.5px solid #89B4FA;
            }
            QPushButton {
                background-color: #2A2E44;
                color: #D9E0EE;
                border: 1px solid #363B57;
                border-radius: 12px;
                padding: 8px 14px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #383E5C;
            }
            QPushButton#PrimaryBtn {
                background-color: #89B4FA;
                color: #11111B;
                border: none;
                font-weight: bold;
            }
            QPushButton#PrimaryBtn:hover {
                background-color: #A6C8FF;
            }
            QPushButton#AccentBtn {
                background-color: #2E3552;
                color: #A6E3A1;
                border: 1px solid #3E4A6D;
            }
            QPushButton#AccentBtn:hover {
                background-color: #394366;
            }
            QPushButton:disabled {
                background-color: #25283B;
                color: #6C7086;
                border: 1px solid #2F334D;
            }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        # ---- 區塊 1：從 Google 日曆拉取今日行程（iCal 私密網址） ----
        pull_title = QLabel("🔄 1. 從 Google 日曆自動同步今日行程（拉取）")
        pull_title.setObjectName("CardTitle")
        layout.addWidget(pull_title)

        guide = QLabel(
            "取得方式：點右側「開啟設定」→ 左側點選你的日曆 → 滑到底部「整合日曆」→ 複製「iCal 格式的私密網址」貼在下方即可，之後每天早上 09:00 也會自動幫你同步！"
        )
        guide.setObjectName("HintText")
        guide.setWordWrap(True)
        layout.addWidget(guide)

        url_row = QHBoxLayout()
        url_row.setSpacing(8)
        self.ics_url_input = QLineEdit()
        self.ics_url_input.setPlaceholderText(
            "貼上 https://calendar.google.com/calendar/ical/.../basic.ics"
        )
        self.ics_url_input.setText(self.store.get_google_calendar_url())

        open_settings_btn = QPushButton("🌐 開啟設定")
        open_settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        open_settings_btn.clicked.connect(lambda: webbrowser.open(GOOGLE_CALENDAR_SETTINGS_URL))

        url_row.addWidget(self.ics_url_input, 1)
        url_row.addWidget(open_settings_btn)
        layout.addLayout(url_row)

        pull_btn_row = QHBoxLayout()
        pull_btn_row.setSpacing(8)
        self.save_sync_btn = QPushButton("🔄 儲存網址並立即同步今日行程")
        self.save_sync_btn.setObjectName("PrimaryBtn")
        self.save_sync_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_sync_btn.clicked.connect(self._on_save_and_sync)

        open_cal_btn = QPushButton("📆 開啟 Google 日曆")
        open_cal_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        open_cal_btn.clicked.connect(lambda: webbrowser.open(GOOGLE_CALENDAR_HOME_URL))

        pull_btn_row.addWidget(self.save_sync_btn, 1)
        pull_btn_row.addWidget(open_cal_btn)
        layout.addLayout(pull_btn_row)

        # ---- 區塊 2：把本機排好的每日行程送到 Google 日曆 ----
        push_title = QLabel("📤 2. 將本機排好的每日行程送到 Google 日曆（推送）")
        push_title.setObjectName("CardTitle")
        layout.addWidget(push_title)

        push_row = QHBoxLayout()
        push_row.setSpacing(8)

        add_one_btn = QPushButton("➕ 將選取行程加到 Google 日曆")
        add_one_btn.setObjectName("AccentBtn")
        add_one_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_one_btn.clicked.connect(self._on_add_selected_to_web)

        export_all_btn = QPushButton("📥 匯出整天 .ics 並開啟匯入頁")
        export_all_btn.setObjectName("AccentBtn")
        export_all_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        export_all_btn.clicked.connect(self._on_export_all_ics)

        push_row.addWidget(add_one_btn, 1)
        push_row.addWidget(export_all_btn, 1)
        layout.addLayout(push_row)

        # 狀態回饋框
        self.status_label = QLabel(
            "💡 免申請金鑰就能立即把單筆／整天行程送去 Google 日曆；貼上 iCal 網址還能自動把 Google 日曆活動拉進來！"
        )
        self.status_label.setObjectName("StatusBox")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        # 底部關閉鈕
        footer = QHBoxLayout()
        footer.addStretch()
        close_btn = QPushButton("完成關閉")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.accept)
        footer.addWidget(close_btn)
        layout.addLayout(footer)

    def _set_sync_ui_busy(self, busy: bool):
        self._sync_in_progress = busy
        self.save_sync_btn.setEnabled(not busy)
        self.ics_url_input.setEnabled(not busy)
        self.save_sync_btn.setText("⏳ 同步中..." if busy else "🔄 儲存網址並立即同步今日行程")

    def _on_save_and_sync(self):
        if self._sync_in_progress:
            return
        raw = self.ics_url_input.text().strip()
        norm = GoogleCalendarSync.normalize_ics_url(raw)
        if not norm:
            self.store.save_google_calendar_url("")
            self.status_label.setText("🗑️ 已清除 Google 日曆 iCal 同步網址。")
            return
        try:
            norm = GoogleCalendarSync.validate_ics_url(norm)
        except ValueError as exc:
            self.status_label.setText(f"⚠️ {exc}")
            return
        self.store.save_google_calendar_url(norm)
        self.ics_url_input.setText(norm)
        self.status_label.setText("⏳ 正在背景從 Google 日曆抓取今日活動（畫面可照常操作）...")
        self._set_sync_ui_busy(True)
        self._sync_seq += 1
        seq = self._sync_seq
        cancel_event = self._cancel_event

        def _worker():
            try:
                ok, msg, _ = GoogleCalendarSync.sync_configured_calendar(store=self.store)
            except Exception as exc:
                ok, msg = False, f"同步 Google 日曆失敗：{exc}"
            if cancel_event.is_set():
                return
            # 若對話框在網路回應前已關閉銷毀，安全忽略避免崩潰
            with contextlib.suppress(RuntimeError):
                self._sync_finished.emit(seq, ok, msg)

        self._sync_thread = threading.Thread(
            target=_worker,
            name="GoogleCalendarSyncThread",
            daemon=True,
        )
        self._sync_thread.start()

    def _on_sync_finished(self, seq: int, ok: bool, msg: str):
        if self._closed or seq != self._sync_seq:
            return
        self._set_sync_ui_busy(False)
        icon = "✅" if ok else "⚠️"
        self.status_label.setText(f"{icon} {msg}")
        if ok:
            self._on_schedule_synced(msg)

    def done(self, a0: int):
        self._closed = True
        self._cancel_event.set()
        super().done(a0)

    def _on_add_selected_to_web(self):
        selected = self._get_selected_row()
        if selected is None:
            rows = self._get_schedule_rows()
            if not rows:
                self.status_label.setText("ℹ️ 目前今日行程表是空的，先新增一筆行程再送去日曆喔！")
                return
            selected = rows[0]

        title = str(selected.get("task", "今日行程"))
        start_time = str(selected.get("start_time", "09:00"))
        duration_min = int(selected.get("duration_min", 60))
        url = GoogleCalendarSync.build_add_event_url(
            title=title, start_time=start_time, duration_min=duration_min
        )
        webbrowser.open(url)
        self.status_label.setText(
            f"✅ 已在瀏覽器開啟 Google 日曆並預填「{title}」（{start_time}／{duration_min} 分鐘），按「儲存」就完成！"
        )

    def _on_export_all_ics(self):
        rows = self._get_schedule_rows()
        if not rows:
            self.status_label.setText("ℹ️ 目前沒有可匯出的排定行程時段。")
            return
        out_path, count = GoogleCalendarSync.export_schedule_to_ics(rows)
        webbrowser.open(GOOGLE_CALENDAR_IMPORT_URL)
        if sys.platform == "win32":
            # 若路徑本身包含逗號，explorer /select, 會解析錯位，改為安全開啟所在資料夾
            if "," in str(out_path):
                with contextlib.suppress(OSError):
                    os.startfile(str(out_path.parent))
            else:
                subprocess.Popen(["explorer.exe", f"/select,{out_path}"])
        self.status_label.setText(
            f"✅ 已匯出共 {count} 筆行程至 {out_path.name}，並開啟 Google 日曆匯入頁與檔案位置！"
        )
