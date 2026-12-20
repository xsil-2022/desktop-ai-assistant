import html
import re
import webbrowser
from collections import deque
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

from PyQt6.QtCore import QEasingCurve, QPropertyAnimation, Qt, QTimer
from PyQt6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPushButton,
    QScrollArea,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from analytics.news_fetcher import NewsAnalyzer
from analytics.schedule_optimizer import ScheduleOptimizer
from analytics.stock_analyzer import StockAnalyzer
from analytics.user_store import UserPreferencesStore
from core.signals import SignalBridge
from ui.calendar_dialog import GoogleCalendarDialog
from ui.confirm_dialog import ConfirmDialog
from ui.mascot import MascotWidget
from ui.pet_fsm import PetState


class MainWindow(QMainWindow):
    MAX_CHAT_BUBBLES = 160

    def __init__(
        self,
        signals: SignalBridge,
        mascot: MascotWidget,
        daily_cron: Any | None = None,
        store: UserPreferencesStore | None = None,
    ):
        super().__init__()
        self.signals = signals
        self.mascot = mascot
        self.daily_cron = daily_cron
        self.store = store or UserPreferencesStore()
        self._latest_news_payload: dict[str, Any] | None = None
        self._is_quitting = False
        self._active_confirm_dialog: ConfirmDialog | None = None
        self._scroll_anim: QPropertyAnimation | None = None
        self._fade_anim: QPropertyAnimation | None = None
        self._bubble_anims: list[QPropertyAnimation] = []
        self._chat_bubble_widgets: deque[QWidget] = deque()
        self._thinking_row_widget: QWidget | None = None
        self._thinking_label: QLabel | None = None
        self._thinking_dots = 0
        self._thinking_timer = QTimer(self)
        self._thinking_timer.setInterval(350)
        self._thinking_timer.timeout.connect(self._tick_thinking_bubble)

        # 簡報推播 ALERT 狀態自動恢復計時器，避免精靈永久卡在 ALERT 狀態
        self._alert_reset_timer = QTimer(self)
        self._alert_reset_timer.setSingleShot(True)
        self._alert_reset_timer.timeout.connect(self._reset_alert_state)

        self.setWindowTitle("桌面 AI 智慧助手控制台")
        self.resize(860, 660)
        self._apply_stylesheet()

        self._init_ui()
        self._init_tray()
        self._connect_signals()

    def _apply_stylesheet(self):
        self.setStyleSheet("""
            QMainWindow, QWidget {
                background-color: #1A1B26;
                color: #D9E0EE;
                font-family: "Microsoft JhengHei", "Segoe UI", sans-serif;
                font-size: 13px;
            }
            QTabWidget::pane {
                border: 1px solid #2C2F45;
                border-radius: 16px;
                background-color: #1F2130;
                padding: 8px;
                margin-top: 6px;
            }
            QTabBar {
                qproperty-drawBase: 0;
            }
            QTabBar::tab {
                background-color: #24273A;
                color: #9AA5CE;
                padding: 10px 16px;
                border-radius: 12px;
                margin-right: 6px;
                font-weight: 600;
            }
            QTabBar::tab:hover {
                background-color: #2E324B;
                color: #CDD6F4;
            }
            QTabBar::tab:selected {
                background-color: #363C5A;
                color: #89B4FA;
                font-weight: bold;
            }
            QWidget#TabPage {
                background-color: transparent;
            }
            QScrollArea#ChatScrollArea, QWidget#ChatContainer {
                border: none;
                background-color: #161722;
                border-radius: 16px;
            }
            QScrollBar:vertical {
                background-color: transparent;
                width: 7px;
                margin: 8px 2px;
                border-radius: 3px;
            }
            QScrollBar::handle:vertical {
                background-color: #3B405C;
                min-height: 28px;
                border-radius: 3px;
            }
            QScrollBar::handle:vertical:hover {
                background-color: #585F87;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
                background: none;
                height: 0px;
            }
            QLineEdit {
                background-color: #161722;
                color: #E2E8F8;
                border: 1px solid #343852;
                border-radius: 14px;
                padding: 10px 14px;
                font-size: 13px;
                selection-background-color: #89B4FA;
                selection-color: #11111B;
            }
            QLineEdit:focus {
                border: 1.5px solid #89B4FA;
                background-color: #191B29;
            }
            QComboBox {
                background-color: #24273A;
                color: #D9E0EE;
                border: 1px solid #343852;
                border-radius: 12px;
                padding: 7px 12px;
                min-width: 92px;
            }
            QComboBox:hover {
                border-color: #89B4FA;
            }
            QComboBox::drop-down {
                border: none;
                width: 20px;
            }
            QComboBox QAbstractItemView {
                background-color: #24273A;
                color: #D9E0EE;
                border: 1px solid #45475A;
                border-radius: 8px;
                selection-background-color: #363C5A;
            }
            QComboBox QLineEdit {
                background-color: transparent;
                border: none;
                padding: 0px;
                color: #D9E0EE;
            }
            QPushButton {
                background-color: #2A2E44;
                color: #D9E0EE;
                border: 1px solid #363B57;
                border-radius: 14px;
                padding: 8px 15px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #383E5C;
                border-color: #5B6694;
            }
            QPushButton:pressed {
                background-color: #23273A;
            }
            QPushButton#PrimaryBtn {
                background-color: #89B4FA;
                color: #11111B;
                border: none;
                border-radius: 14px;
                padding: 9px 20px;
                font-weight: bold;
            }
            QPushButton#PrimaryBtn:hover {
                background-color: #A6C8FF;
            }
            QPushButton#SoftAccentBtn {
                background-color: #2E3552;
                color: #A6E3A1;
                border: 1px solid #3E4A6D;
                border-radius: 12px;
                padding: 7px 13px;
            }
            QPushButton#SoftAccentBtn:hover {
                background-color: #394366;
            }
            QPushButton#SoftDangerBtn {
                background-color: #352736;
                color: #F38BA8;
                border: 1px solid #4F364B;
                border-radius: 12px;
                padding: 7px 13px;
            }
            QPushButton#SoftDangerBtn:hover {
                background-color: #483247;
            }
            QLabel#SectionTitle {
                color: #B4BEFE;
                font-size: 13.5px;
                font-weight: bold;
                padding: 4px 2px 2px 2px;
                background-color: transparent;
            }
            QLabel#BriefingBanner {
                background-color: #161722;
                border: 1px solid #2F354F;
                padding: 12px 16px;
                border-radius: 14px;
                color: #A6E3A1;
                font-weight: 500;
            }
            QTextEdit#BroadcastScriptBox {
                background-color: #161722;
                color: #E2E8F8;
                border: 1px solid #2F354F;
                border-radius: 14px;
                padding: 10px 14px;
                font-size: 13px;
            }
            QTableWidget {
                background-color: #161722;
                alternate-background-color: #1B1D2B;
                border: 1px solid #2C2F45;
                border-radius: 14px;
                padding: 4px;
                outline: none;
                selection-background-color: #323A5C;
                selection-color: #FFFFFF;
            }
            QTableWidget::item {
                padding: 8px 10px;
                border: none;
            }
            QHeaderView::section {
                background-color: #24273A;
                color: #89B4FA;
                padding: 8px 10px;
                border: none;
                font-weight: bold;
            }
            QHeaderView::section:first {
                border-top-left-radius: 10px;
            }
            QHeaderView::section:last {
                border-top-right-radius: 10px;
            }
        """)

    def _init_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(14, 14, 14, 14)
        main_layout.setSpacing(10)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_chat_tab(), "💬 AI 夥伴對話")
        self.tabs.addTab(self._build_stocks_tab(), "📈 自選股市")
        self.tabs.addTab(self._build_schedule_tab(), "📅 每日行程")
        self.tabs.addTab(self._build_news_tab(), "📰 每日新聞")
        main_layout.addWidget(self.tabs)

    @staticmethod
    def _create_tab_page() -> tuple[QWidget, QVBoxLayout]:
        tab = QWidget()
        tab.setObjectName("TabPage")
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(10)
        return tab, layout

    @staticmethod
    def _create_table(
        headers: list[str],
        row_height: int = 36,
        column_modes: list[QHeaderView.ResizeMode] | None = None,
    ) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setShowGrid(False)
        table.setAlternatingRowColors(True)
        vheader = table.verticalHeader()
        if vheader is not None:
            vheader.setVisible(False)
            vheader.setDefaultSectionSize(row_height)
        hheader = table.horizontalHeader()
        if hheader is not None:
            if column_modes:
                for col, mode in enumerate(column_modes):
                    hheader.setSectionResizeMode(col, mode)
            else:
                hheader.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        return table

    def _build_chat_tab(self) -> QWidget:
        tab, layout = self._create_tab_page()

        # 訊息顯示捲動區
        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("ChatScrollArea")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.chat_container = QWidget()
        self.chat_container.setObjectName("ChatContainer")
        self.chat_layout = QVBoxLayout(self.chat_container)
        self.chat_layout.setContentsMargins(14, 14, 14, 14)
        self.chat_layout.setSpacing(12)
        self.chat_layout.addStretch()
        self.scroll_area.setWidget(self.chat_container)
        layout.addWidget(self.scroll_area)

        # 圓潤膠囊快捷指令列
        quick_layout = QHBoxLayout()
        quick_layout.setSpacing(8)
        quick_cmds = [
            ("📰 RSS 新聞", "幫我抓取今日 Google News RSS 新聞"),
            ("📈 股市指標", "幫我更新自選股技術指標摘要"),
            ("📅 匯報行程", "幫我匯報今天的行程"),
            ("🗂️ 整理桌面", "幫我整理桌面"),
            ("↩️ 復原", "__UNDO__"),
            ("↪️ 重做", "__REDO__"),
        ]
        for label, cmd in quick_cmds:
            btn = QPushButton(label)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            if cmd == "__UNDO__":
                btn.setToolTip("復原上一個可還原的操作（支援桌面整理、自選股增減與行程修改）")
            elif cmd == "__REDO__":
                btn.setToolTip("重做剛復原的操作；若尚未復原，則重新接收並再次執行上一句指令")
            btn.clicked.connect(lambda _, c=cmd: self._handle_quick_cmd(c))
            quick_layout.addWidget(btn)
        layout.addLayout(quick_layout)

        # 輸入框與發送按鈕
        input_layout = QHBoxLayout()
        input_layout.setSpacing(8)
        self.input_box = QLineEdit()
        self.input_box.setPlaceholderText(
            "想聊什麼或交辦什麼都可以喔～（例如：把長榮跟 AMD 加入自選股、我今天想買咖啡跟去健身房、變身小雞）"
        )
        self.input_box.returnPressed.connect(self._send_message)

        send_btn = QPushButton("發送")
        send_btn.setObjectName("PrimaryBtn")
        send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        send_btn.clicked.connect(self._send_message)

        input_layout.addWidget(self.input_box)
        input_layout.addWidget(send_btn)
        layout.addLayout(input_layout)

        self.append_chat_bubble(
            "AI 助手",
            "嗨！我在右下角陪你喔 ✨ 你可以直接跟我自然聊天，讓我幫你整理桌面、關注想看的股票，或是排出輕鬆好執行的生活行程！",
            animate=False,
        )
        return tab

    def _build_stocks_tab(self) -> QWidget:
        tab, layout = self._create_tab_page()

        # 頂部股市情報摘要 + 立即更新按鈕
        banner_row = QHBoxLayout()
        banner_row.setSpacing(8)
        self.briefing_summary = QLabel(
            "📈 資料來源：Yahoo Finance 近 60 日收盤價（僅供技術指標觀察，非投資建議；查無代號或斷網將明確提示失敗，不產生假股價）"
        )
        self.briefing_summary.setObjectName("BriefingBanner")
        self.briefing_summary.setWordWrap(True)

        refresh_btn = QPushButton("🔄 更新報價與指標")
        refresh_btn.setObjectName("PrimaryBtn")
        refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        refresh_btn.clicked.connect(self._trigger_manual_briefing)

        banner_row.addWidget(self.briefing_summary, 1)
        banner_row.addWidget(refresh_btn)
        layout.addLayout(banner_row)

        # ---- 自選股管理列 ----
        stock_title = QLabel("📈 自選股技術指標觀察（可自由增減 Yahoo Finance 追蹤標的）")
        stock_title.setObjectName("SectionTitle")
        layout.addWidget(stock_title)

        watchlist_bar = QHBoxLayout()
        watchlist_bar.setSpacing(8)
        self.stock_input = QLineEdit()
        self.stock_input.setPlaceholderText(
            "輸入股號或股名新增自選（如：00878、長榮、AMD、MSFT）..."
        )
        self.stock_input.returnPressed.connect(self._on_add_watchlist_clicked)

        add_stock_btn = QPushButton("＋ 加入自選")
        add_stock_btn.setObjectName("SoftAccentBtn")
        add_stock_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_stock_btn.clicked.connect(self._on_add_watchlist_clicked)

        del_stock_btn = QPushButton("－ 移除選取")
        del_stock_btn.setObjectName("SoftDangerBtn")
        del_stock_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        del_stock_btn.clicked.connect(self._on_remove_watchlist_clicked)

        reset_stock_btn = QPushButton("↺ 預設清單")
        reset_stock_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_stock_btn.clicked.connect(self._on_reset_watchlist_clicked)

        watchlist_bar.addWidget(self.stock_input, 1)
        watchlist_bar.addWidget(add_stock_btn)
        watchlist_bar.addWidget(del_stock_btn)
        watchlist_bar.addWidget(reset_stock_btn)
        layout.addLayout(watchlist_bar)

        self.stock_table = self._create_table(
            [
                "標的名稱",
                "收盤價 / 漲跌",
                "滑動均線 (MA5/MA20)",
                "最大回撤 / 區間觀察（非投資建議）",
            ],
            row_height=40,
        )
        layout.addWidget(self.stock_table, 1)
        return tab

    def _build_schedule_tab(self) -> QWidget:
        tab, layout = self._create_tab_page()

        # 獨立的每日行程頂部狀態卡
        self.schedule_summary = QLabel(
            "📅 目前顯示預設作息範本（新增待辦將建立你的專屬行程表；雙擊任一列改時間則可保留範本微調，隨時可按「↩️ 復原」）"
        )
        self.schedule_summary.setObjectName("BriefingBanner")
        self.schedule_summary.setWordWrap(True)
        layout.addWidget(self.schedule_summary)

        # ---- 生活化行程管理列 ----
        sched_title = QLabel("✨ 管理今日待辦與自選時間（可自選固定時段，或交給系統自動補位排程）")
        sched_title.setObjectName("SectionTitle")
        layout.addWidget(sched_title)

        # 第一列：輸入任務與新增／移除／重設按鈕
        sched_bar = QHBoxLayout()
        sched_bar.setSpacing(8)
        self.task_input = QLineEdit()
        self.task_input.setPlaceholderText(
            "新增今天想做的事（如：買咖啡、去健身房、陪朋友吃晚餐）..."
        )
        self.task_input.returnPressed.connect(self._on_add_task_clicked)

        add_task_btn = QPushButton("＋ 加入行程")
        add_task_btn.setObjectName("SoftAccentBtn")
        add_task_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_task_btn.clicked.connect(self._on_add_task_clicked)

        del_task_btn = QPushButton("－ 移除選取")
        del_task_btn.setObjectName("SoftDangerBtn")
        del_task_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        del_task_btn.clicked.connect(self._on_remove_task_clicked)

        reset_task_btn = QPushButton("↺ 預設日常")
        reset_task_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_task_btn.clicked.connect(self._on_reset_tasks_clicked)

        sched_bar.addWidget(self.task_input, 1)
        sched_bar.addWidget(add_task_btn)
        sched_bar.addWidget(del_task_btn)
        sched_bar.addWidget(reset_task_btn)
        layout.addLayout(sched_bar)

        # 第二列：自選開始時間（支援下拉選擇或手動輸入 HH:MM）、時長、步調與「套用時間到選取」
        time_bar = QHBoxLayout()
        time_bar.setSpacing(8)

        time_lbl = QLabel("⏰ 開始時間：")
        time_lbl.setObjectName("SectionTitle")
        self.task_time_box = QComboBox()
        self.task_time_box.setEditable(True)
        self.task_time_box.setMinimumWidth(135)
        self.task_time_box.addItem("🤖 自動排程", "")
        for total_min in range(6 * 60, 24 * 60, 30):
            hh, mm = divmod(total_min, 60)
            label = f"{hh:02d}:{mm:02d}"
            self.task_time_box.addItem(label, label)
        self.task_time_box.setCurrentIndex(0)
        time_edit = self.task_time_box.lineEdit()
        if time_edit is not None:
            time_edit.setPlaceholderText("自動 或 14:30")

        dur_lbl = QLabel("時長：")
        dur_lbl.setObjectName("SectionTitle")
        self.task_duration_box = QComboBox()
        for mins in (15, 30, 45, 60, 90, 120, 180):
            self.task_duration_box.addItem(f"{mins} 分鐘", mins)
        self.task_duration_box.setCurrentIndex(3)  # 預設 60 分鐘

        prio_lbl = QLabel("步調：")
        prio_lbl.setObjectName("SectionTitle")
        self.task_priority_box = QComboBox()
        self.task_priority_box.addItem("🔥 優先處理", 1)
        self.task_priority_box.addItem("✨ 適度安排", 2)
        self.task_priority_box.addItem("🌿 輕鬆彈性", 3)
        self.task_priority_box.setCurrentIndex(1)

        apply_time_btn = QPushButton("⏰ 改選取時間")
        apply_time_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        apply_time_btn.setToolTip("點選下方任一筆行程後，套用上方選擇的時間、時長與優先度")
        apply_time_btn.clicked.connect(self._on_update_task_time_clicked)

        gcal_btn = QPushButton("📆 Google 日曆")
        gcal_btn.setObjectName("PrimaryBtn")
        gcal_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        gcal_btn.setToolTip("連結 Google 日曆：自動同步今日活動、單筆新增或匯出整天 .ics")
        gcal_btn.clicked.connect(self._on_open_google_calendar_dialog)

        time_bar.addWidget(time_lbl)
        time_bar.addWidget(self.task_time_box)
        time_bar.addWidget(dur_lbl)
        time_bar.addWidget(self.task_duration_box)
        time_bar.addWidget(prio_lbl)
        time_bar.addWidget(self.task_priority_box)
        time_bar.addStretch()
        time_bar.addWidget(apply_time_btn)
        time_bar.addWidget(gcal_btn)
        layout.addLayout(time_bar)

        self.schedule_table = self._create_table(
            ["時段", "行程內容", "步調 / 優先度"],
            row_height=40,
            column_modes=[
                QHeaderView.ResizeMode.ResizeToContents,
                QHeaderView.ResizeMode.Stretch,
                QHeaderView.ResizeMode.ResizeToContents,
            ],
        )
        self.schedule_table.cellDoubleClicked.connect(self._on_schedule_row_double_clicked)
        layout.addWidget(self.schedule_table, 1)

        # 啟動時先填入預設生活行程表，畫面不空洞
        self._refresh_schedule_table_from_store()
        return tab

    def _build_news_tab(self) -> QWidget:
        tab, layout = self._create_tab_page()

        # 控制列：頻道篩選 + 關鍵字搜尋 + 抓取 6 頻道 Google News RSS + 小精靈跑馬燈 / 停止
        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(8)

        self.news_category_box = QComboBox()
        self.news_category_box.addItem("全部頻道", "全部")
        for ch_name in NewsAnalyzer.CHANNEL_FEEDS:
            self.news_category_box.addItem(ch_name, ch_name)

        self.news_query_input = QLineEdit()
        self.news_query_input.setPlaceholderText(
            "輸入關鍵字篩選 Google News RSS 新聞（如：AI、台積電、美股、天氣）..."
        )
        self.news_query_input.returnPressed.connect(
            lambda: self._trigger_news_fetch(auto_ticker=False, force_refresh=False)
        )

        fetch_btn = QPushButton("📡 抓取 RSS 新聞")
        fetch_btn.setObjectName("PrimaryBtn")
        fetch_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        fetch_btn.clicked.connect(
            lambda: self._trigger_news_fetch(auto_ticker=False, force_refresh=True)
        )

        ticker_btn = QPushButton("📺 小精靈跑馬燈")
        ticker_btn.setObjectName("SoftAccentBtn")
        ticker_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ticker_btn.clicked.connect(self._on_ticker_news_clicked)

        stop_btn = QPushButton("⏹️ 停止")
        stop_btn.setObjectName("SoftDangerBtn")
        stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        stop_btn.clicked.connect(self._on_stop_news_clicked)

        ctrl_row.addWidget(self.news_category_box)
        ctrl_row.addWidget(self.news_query_input, 1)
        ctrl_row.addWidget(fetch_btn)
        ctrl_row.addWidget(ticker_btn)
        ctrl_row.addWidget(stop_btn)
        layout.addLayout(ctrl_row)

        # RSS 抓取統計與高頻關鍵字卡片
        self.news_stats_label = QLabel(
            "📡 點「抓取 RSS 新聞」平行讀取 6 個 Google News RSS 頻道（頭條／台灣／財經／科技／國際／生活），並做標題去重與詞頻統計（離線不顯示假新聞）。"
        )
        self.news_stats_label.setObjectName("BriefingBanner")
        self.news_stats_label.setWordWrap(True)
        layout.addWidget(self.news_stats_label)

        # 文字摘要區
        script_title = QLabel(
            "📰 Google News RSS 文字摘要稿（按「小精靈跑馬燈」可讓桌面小精靈輪播頭條）"
        )
        script_title.setObjectName("SectionTitle")
        layout.addWidget(script_title)

        self.news_script_box = QTextEdit()
        self.news_script_box.setObjectName("BroadcastScriptBox")
        self.news_script_box.setReadOnly(True)
        self.news_script_box.setMaximumHeight(125)
        self.news_script_box.setPlaceholderText(
            "按下「📡 抓取 RSS 新聞」或對 AI 說「抓今日新聞」後，這裡會顯示 6 頻道 Google News RSS 摘要..."
        )
        layout.addWidget(self.news_script_box)

        # 去重後新聞列表表格
        list_title = QLabel("🔥 Google News RSS 去重與熱度清單（雙擊任一列直接用瀏覽器開啟原文）")
        list_title.setObjectName("SectionTitle")
        layout.addWidget(list_title)

        self.news_table = self._create_table(
            ["頻道分類", "熱度", "焦點新聞標題", "媒體來源"],
            row_height=38,
            column_modes=[
                QHeaderView.ResizeMode.ResizeToContents,
                QHeaderView.ResizeMode.ResizeToContents,
                QHeaderView.ResizeMode.Stretch,
                QHeaderView.ResizeMode.ResizeToContents,
            ],
        )
        self.news_table.cellDoubleClicked.connect(self._on_news_row_double_clicked)
        layout.addWidget(self.news_table, 1)

        return tab

    def _init_tray(self):
        """建立系統托盤圖示（程式常駐背景）"""
        pixmap = QPixmap(32, 32)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(QColor("#89B4FA"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(2, 2, 28, 28)
        painter.end()

        self.tray_icon = QSystemTrayIcon(QIcon(pixmap), self)
        # 必須綁定 parent 並保存參考，避免離開方法後被 Python 垃圾回收
        self.tray_menu = QMenu(self)
        show_act = QAction("開啟主視窗", self)
        show_act.triggered.connect(self.bring_to_front)
        quit_act = QAction("完全結束程式", self)
        quit_act.triggered.connect(self.quit_app)

        self.tray_menu.addAction(show_act)
        form_menu = self.tray_menu.addMenu("✨ 切換精靈型態")
        if form_menu is not None:
            for form_enum, label in self.mascot.FORM_LABELS.items():
                act = QAction(label, self)
                act.triggered.connect(lambda _, fv=form_enum.value: self.mascot.set_form(fv))
                form_menu.addAction(act)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction(quit_act)
        self.tray_icon.setContextMenu(self.tray_menu)
        self.tray_icon.activated.connect(
            lambda reason: (
                self.bring_to_front()
                if reason == QSystemTrayIcon.ActivationReason.Trigger
                else None
            )
        )
        self.tray_icon.messageClicked.connect(self.bring_to_front)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray_icon.show()

    def _connect_signals(self):
        self.mascot.clicked_to_open.connect(self.bring_to_front)
        self.mascot.open_news_tab_requested.connect(self._open_news_tab)
        self.mascot.request_news_broadcast.connect(
            lambda: self._trigger_news_fetch(auto_ticker=True, force_refresh=True)
        )
        self.mascot.request_quit.connect(self.quit_app)

        self.signals.chat_reply.connect(self._on_agent_reply)
        self.signals.pet_state_changed.connect(self.mascot.set_state)
        self.signals.pet_form_changed.connect(self.mascot.set_form)
        self.signals.request_confirmation.connect(self._on_confirm_requested)
        self.signals.daily_briefing_ready.connect(self._on_briefing_ready)
        self.signals.news_broadcast_ready.connect(self._on_news_broadcast_ready)
        self.signals.morning_schedule_checkin.connect(self._on_morning_schedule_checkin)

    # ---------------- 儀表板自選股與行程直接互動 ----------------
    def _trigger_manual_briefing(self):
        if self.daily_cron is not None:
            self.briefing_summary.setText("⏳ 正在平行抓取你所有自選股與焦點新聞，馬上就好...")
            self.daily_cron.trigger_async()
        else:
            self.mascot.request_mock_briefing.emit()

    def _on_add_watchlist_clicked(self):
        raw = self.stock_input.text().strip()
        if not raw:
            return
        self.stock_input.clear()
        before_wl = self.store.get_watchlist()
        added_names = []
        for piece in re.split(r"[、,，\s]+", raw):
            piece = piece.strip()
            if not piece:
                continue
            ticker, default_name = StockAnalyzer.normalize_ticker(piece)
            ok, _ = self.store.add_stock(ticker, default_name or piece)
            if ok:
                added_names.append(default_name or ticker)
        if added_names:
            self.signals.ui_mutation_recorded.emit(
                "watchlist", self.store, before_wl, self.store.get_watchlist()
            )
            self.briefing_summary.setText(
                f"✅ 已新增自選股：{'、'.join(added_names)}，正在更新最新行情..."
            )
            self._trigger_manual_briefing()
        else:
            self.briefing_summary.setText("ℹ️ 這支股票已經在你的自選清單裡囉！")

    def _on_remove_watchlist_clicked(self):
        row = self.stock_table.currentRow()
        if row < 0:
            self.briefing_summary.setText(
                "💡 先在下方表格點選一支想移除的股票，再按「移除選取」喔！"
            )
            return
        name_item = self.stock_table.item(row, 0)
        if name_item is None:
            return
        cell_text = name_item.text()
        match = re.search(r"\(([^)]+)\)", cell_text)
        target = match.group(1) if match else cell_text
        before_wl = self.store.get_watchlist()
        removed, wl = self.store.remove_stock(target)
        if removed:
            self.signals.ui_mutation_recorded.emit("watchlist", self.store, before_wl, wl)
            self.stock_table.removeRow(row)
            self.briefing_summary.setText(f"🗑️ 已移除 {cell_text}（目前追蹤 {len(wl)} 檔自選股）")

    def _on_reset_watchlist_clicked(self):
        before_wl = self.store.get_watchlist()
        wl = self.store.reset_watchlist()
        if wl != before_wl:
            self.signals.ui_mutation_recorded.emit("watchlist", self.store, before_wl, wl)
        self.briefing_summary.setText(f"↺ 已恢復預設 {len(wl)} 檔自選股清單，正在更新行情...")
        self._trigger_manual_briefing()

    def _refresh_schedule_table_from_store(self):
        optimizer = ScheduleOptimizer()
        tasks = optimizer.tasks_from_records(self.store.get_custom_tasks())
        rows = optimizer.optimize_daily_schedule(tasks)
        self._populate_schedule_table(rows)

    def _resolve_selected_start_time(self) -> tuple[str, bool]:
        """讀取自選時間欄位：回傳 (標準化 HH:MM 或空字串, 是否有效)"""
        raw_text = self.task_time_box.currentText().strip()
        if not raw_text or any(k in raw_text.lower() for k in ("自動", "auto", "不指定")):
            return "", True
        norm = ScheduleOptimizer.normalize_time_str(raw_text)
        if not norm:
            self.schedule_summary.setText(
                f"⚠️ 時間格式「{raw_text}」看不懂喔，請輸入如 09:30、14:15、晚上7點，或選「🤖 自動排程」！"
            )
            return "", False
        return norm, True

    def _extract_row_start_hhmm(self, row: int) -> str:
        time_item = self.schedule_table.item(row, 0)
        if time_item is None:
            return ""
        m = re.match(r"(\d{2}:\d{2})", time_item.text().strip())
        return m.group(1) if m else ""

    def _on_add_task_clicked(self):
        name = self.task_input.text().strip()
        if not name:
            return
        start_time, ok = self._resolve_selected_start_time()
        if not ok:
            return
        self.task_input.clear()
        priority = int(self.task_priority_box.currentData() or 2)
        duration = int(self.task_duration_box.currentData() or 60)
        before_tasks = self.store.get_custom_tasks()
        after_tasks = self.store.add_custom_task(
            name=name, duration_min=duration, priority=priority, start_time=start_time
        )
        self.signals.ui_mutation_recorded.emit("schedule", self.store, before_tasks, after_tasks)
        self._refresh_schedule_table_from_store()
        time_note = f"固定 {start_time} 開始" if start_time else "自動排程"
        switch_hint = "（已由預設範本切換為你的專屬行程表）" if not before_tasks else ""
        self.schedule_summary.setText(
            f"📅 已加入「{name}」（{time_note}／{duration} 分鐘）並重新排好行程！{switch_hint}"
        )

    def _on_update_task_time_clicked(self):
        """修改表格中選取行程的開始時間、時長與步調（預設行程也能直接客製化時間）"""
        row = self.schedule_table.currentRow()
        if row < 0:
            self.schedule_summary.setText(
                "💡 先在下方表格點選一項行程，選好上方時間再按「⏰ 改選取時間」喔！"
            )
            return
        task_item = self.schedule_table.item(row, 1)
        if task_item is None:
            return
        raw_name = re.sub(r"\s*\(\d+分\)$", "", task_item.text()).strip()
        if "午餐與散步充能時間" in raw_name:
            self.schedule_summary.setText(
                "🍱 系統午休時段會自動避開您的自選行程；若中午有事直接新增一筆 12:00 的自選行程即可！"
            )
            return

        row_start = self._extract_row_start_hhmm(row)
        start_time, ok = self._resolve_selected_start_time()
        if not ok:
            return
        priority = int(self.task_priority_box.currentData() or 2)
        duration = int(self.task_duration_box.currentData() or 60)
        before_tasks = self.store.get_custom_tasks()

        # 若使用者目前是預設行程狀態，先把預設行程連同目前顯示的開始時間一起鎖定存檔，
        # 避免只改其中一項時間卻讓其餘行程跟著跑位！
        if not before_tasks:
            optimizer = ScheduleOptimizer()
            default_items = optimizer.get_default_tasks()
            rendered_rows = optimizer.optimize_daily_schedule(default_items)
            time_by_name: dict[str, str] = {}
            for r_row in rendered_rows:
                m_start = re.match(r"(\d{2}:\d{2})", str(r_row.get("time", "")))
                if m_start:
                    time_by_name[str(r_row.get("task", "")).strip()] = m_start.group(1)
            defaults = [
                {
                    "name": t.name,
                    "duration_min": t.duration_min,
                    "priority": t.priority,
                    **({"start_time": time_by_name[t.name]} if t.name in time_by_name else {}),
                }
                for t in default_items
            ]
            self.store.save_custom_tasks(defaults)

        updated, after_tasks = self.store.update_custom_task_time(
            raw_name,
            start_time=start_time,
            duration_min=duration,
            priority=priority,
            match_start_time=row_start,
        )
        if updated:
            self.signals.ui_mutation_recorded.emit(
                "schedule", self.store, before_tasks, after_tasks
            )
            self._refresh_schedule_table_from_store()
            time_note = f"固定 {start_time}" if start_time else "自動排程"
            self.schedule_summary.setText(
                f"⏰ 已將「{raw_name}」更新為【{time_note}／{duration} 分鐘】並重新排序！"
            )
        else:
            self.schedule_summary.setText(f"ℹ️ 找不到可修改的行程項目「{raw_name}」。")

    def _on_schedule_row_double_clicked(self, row: int, _col: int):
        """雙擊行程列時將該列開始時間帶入上方自選時間欄，方便快速微調"""
        time_item = self.schedule_table.item(row, 0)
        task_item = self.schedule_table.item(row, 1)
        if time_item is None or task_item is None:
            return
        match = re.match(r"(\d{2}:\d{2})", time_item.text().strip())
        if match:
            self.task_time_box.setCurrentText(match.group(1))
        self.schedule_summary.setText(
            f"✏️ 已選取「{task_item.text()}」— 調整上方時間／時長後按「⏰ 改選取時間」即可更新！"
        )

    def _on_remove_task_clicked(self):
        row = self.schedule_table.currentRow()
        if row < 0:
            self.schedule_summary.setText(
                "💡 先在下方表格點選一項想移除的自訂行程，再按「移除選取」喔！"
            )
            return
        task_item = self.schedule_table.item(row, 1)
        if task_item is None:
            return
        raw_name = re.sub(r"\s*\(\d+分\)$", "", task_item.text()).strip()
        row_start = self._extract_row_start_hhmm(row)
        before_tasks = self.store.get_custom_tasks()
        removed, remaining = self.store.remove_custom_task(raw_name, start_time=row_start)
        if removed:
            self.signals.ui_mutation_recorded.emit("schedule", self.store, before_tasks, remaining)
            self._refresh_schedule_table_from_store()
            if remaining:
                self.schedule_summary.setText(f"🗑️ 已移除「{raw_name}」並重新排程！")
            else:
                self.schedule_summary.setText("🗑️ 自訂待辦已清空，已自動切回預設輕鬆生活行程。")
        else:
            self.schedule_summary.setText(
                "ℹ️ 這筆是預設範例或系統午休時段；新增自訂待辦後即可自由移除單一項目喔！"
            )

    def _on_reset_tasks_clicked(self):
        before_tasks = self.store.get_custom_tasks()
        self.store.clear_custom_tasks()
        if before_tasks:
            self.signals.ui_mutation_recorded.emit("schedule", self.store, before_tasks, [])
        self._refresh_schedule_table_from_store()
        self.schedule_summary.setText("↺ 已恢復預設的輕鬆生活日常行程表！")

    def _get_current_schedule_rows(self) -> list[dict[str, str]]:
        optimizer = ScheduleOptimizer()
        tasks = optimizer.tasks_from_records(self.store.get_custom_tasks())
        return optimizer.optimize_daily_schedule(tasks)

    def _get_selected_schedule_event(self) -> dict[str, Any] | None:
        row = self.schedule_table.currentRow()
        if row < 0:
            return None
        time_item = self.schedule_table.item(row, 0)
        task_item = self.schedule_table.item(row, 1)
        if time_item is None or task_item is None:
            return None
        m = re.match(r"(\d{2}):(\d{2})\s*-\s*(\d{2}):(\d{2})", time_item.text().strip())
        if m:
            sh, sm, eh, em = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
            start_m = sh * 60 + sm
            end_m = eh * 60 + em
            if end_m <= start_m:
                end_m += 24 * 60
            dur = max(15, end_m - start_m)
            start_time = f"{sh:02d}:{sm:02d}"
        else:
            start_time = "09:00"
            dur = 60
        return {
            "task": re.sub(r"\s*\(\d+分\)$", "", task_item.text()).strip(),
            "start_time": start_time,
            "duration_min": dur,
        }

    def _on_open_google_calendar_dialog(self):
        def _after_sync(msg: str):
            self._refresh_schedule_table_from_store()
            self.schedule_summary.setText(f"📆 {msg}")

        dlg = GoogleCalendarDialog(
            store=self.store,
            get_schedule_rows=self._get_current_schedule_rows,
            get_selected_row=self._get_selected_schedule_event,
            on_schedule_synced=_after_sync,
            parent=self,
        )
        dlg.exec()

    def _on_morning_schedule_checkin(self, data: dict):
        """每天早上 09:00 自動跳出詢問今日行程，同步顯示 Google 日曆活動並聚焦對話框"""
        if "schedule" in data and isinstance(data["schedule"], list):
            self._populate_schedule_table(data["schedule"])
            if data.get("calendar_synced") and data.get("calendar_event_count", 0) > 0:
                self.schedule_summary.setText(
                    f"📆 已於早安 09:00 自動同步 Google 日曆今日 {data['calendar_event_count']} 筆活動！"
                )

        msg = str(
            data.get("message")
            or "☀️ 早安！現在是早上 9:00 囉～今天想怎麼安排每日行程呢？直接跟我說就可以喔！"
        )
        speech = str(data.get("speech") or "☀️ 早安 9 點囉！今天想怎麼排行程呢？")

        self.tabs.setCurrentIndex(0)
        self.append_chat_bubble("AI 助手", msg)
        self.mascot.set_state("happy", speech)
        self.bring_to_front()
        self.input_box.setFocus()

        if self.tray_icon.isVisible():
            self.tray_icon.showMessage(
                "☀️ 早安！09:00 每日行程詢問",
                "今天想安排哪些行程呢？點擊立即告訴 AI 小精靈吧！",
                QSystemTrayIcon.MessageIcon.Information,
                5000,
            )

    def _populate_schedule_table(self, schedules: list[dict[str, Any]]):
        self.schedule_table.setRowCount(len(schedules))
        for r, item in enumerate(schedules):
            self.schedule_table.setItem(r, 0, QTableWidgetItem(str(item.get("time", ""))))
            self.schedule_table.setItem(r, 1, QTableWidgetItem(str(item.get("task", ""))))
            self.schedule_table.setItem(r, 2, QTableWidgetItem(str(item.get("priority", ""))))

    # ---------------- 視窗絲滑動畫與互動邏輯 ----------------
    def bring_to_front(self):
        was_hidden = not self.isVisible() or self.isMinimized()
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()

        if was_hidden:
            if self._fade_anim is not None:
                self._fade_anim.stop()
            self.setWindowOpacity(0.0)
            anim = QPropertyAnimation(self, b"windowOpacity", self)
            anim.setDuration(220)
            anim.setStartValue(0.0)
            anim.setEndValue(1.0)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._fade_anim = anim
            anim.start()

    def quit_app(self):
        """安全結束程式：停止跑馬燈、關閉確認視窗、停止計時器並隱藏托盤圖示"""
        self._is_quitting = True
        self._remove_thinking_bubble()
        self.mascot.stop_news_ticker()
        if self._active_confirm_dialog is not None:
            self._active_confirm_dialog.reject()
        self._alert_reset_timer.stop()
        self.mascot.anim_timer.stop()
        self.mascot.fsm_timer.stop()
        self.tray_icon.hide()
        self.mascot.close()
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    # ---------------- 6 頻道 Google News RSS 抓取與小精靈跑馬燈 ----------------
    def _trigger_news_fetch(self, auto_ticker: bool = False, force_refresh: bool = False):
        category = str(self.news_category_box.currentData() or "全部")
        query = self.news_query_input.text().strip()
        self.news_stats_label.setText(
            "⏳ 正在平行抓取 6 個 Google News RSS 頻道並做標題去重與關鍵字統計..."
        )
        if self.daily_cron is not None:
            self.daily_cron.trigger_news_async(
                category=category,
                query=query,
                top_k=15,
                auto_ticker=auto_ticker,
                force_refresh=force_refresh,
            )
        else:
            payload = NewsAnalyzer().build_daily_broadcast(
                category=category, query=query, top_k=15, force_refresh=force_refresh
            )
            payload["auto_ticker"] = auto_ticker and bool(payload.get("is_live"))
            payload["switch_tab"] = True
            self._on_news_broadcast_ready(payload)

    def _on_news_broadcast_ready(self, data: dict):
        self._latest_news_payload = data
        total = data.get("total_scraped", 0)
        unique = data.get("unique_count", 0)
        ts = data.get("timestamp", "")
        is_live = data.get("is_live", bool(data.get("articles")))
        err_msg = str(data.get("error") or "")

        if not is_live:
            self.news_stats_label.setText(
                f"⚠️ 【{ts} Google News RSS 抓取失敗】{err_msg or '無法連線至 Google News RSS。'}\n"
                "（系統未顯示寫死的假新聞，請檢查網路連線後重試。）"
            )
        else:
            hot_kws = data.get("hot_keywords", [])
            hot_str = "  ".join([f"#{w}({c})" for w, c in hot_kws[:7]]) or "暫無高頻詞"
            self.news_stats_label.setText(
                f"📊 【{ts} Google News RSS】6 頻道共抓取 {total} 則 → 標題去重 {unique} 則獨立新聞\n"
                f"🔥 高頻關鍵字：{hot_str}"
            )

        script = str(data.get("broadcast_script", ""))
        self.news_script_box.setPlainText(script)

        articles = data.get("articles", [])
        self.news_table.setRowCount(len(articles))
        for r, art in enumerate(articles):
            cat_item = QTableWidgetItem(str(art.get("category", "")))
            heat_val = int(art.get("heat", 1))
            heat_text = f"🔥×{heat_val}" if heat_val >= 2 else "✨ 1"
            heat_item = QTableWidgetItem(heat_text)
            title_item = QTableWidgetItem(str(art.get("title", "")))
            link = str(art.get("link", ""))
            title_item.setData(Qt.ItemDataRole.UserRole, link)
            if link:
                title_item.setToolTip(f"雙擊開啟原文：{link}")
            src_item = QTableWidgetItem(str(art.get("source", "")))

            self.news_table.setItem(r, 0, cat_item)
            self.news_table.setItem(r, 1, heat_item)
            self.news_table.setItem(r, 2, title_item)
            self.news_table.setItem(r, 3, src_item)

        if data.get("switch_tab"):
            self.tabs.setCurrentIndex(3)

        if not is_live or not articles:
            self.mascot.set_state("idle", "目前無法連線抓 RSS 新聞喔 ⚠️")
        elif data.get("auto_ticker") or data.get("auto_speak"):
            self._start_mascot_ticker(data)
        else:
            self.mascot.set_state("happy", f"已抓取 {total} 則 RSS 新聞 📰")

    def _open_news_tab(self):
        self.tabs.setCurrentIndex(3)
        self.bring_to_front()

    def _start_mascot_ticker(self, data: dict):
        headlines: list[str] = []
        for art in data.get("articles", [])[:10]:
            title = str(art.get("title", "")).strip()
            if not title:
                continue
            cat = str(art.get("category", "")).strip()
            src = str(art.get("source", "")).strip()
            prefix = f"【{cat}】" if cat else ""
            suffix = f"（{src}）" if src else ""
            headlines.append(f"{prefix}{title}{suffix}")
        if headlines:
            self.mascot.start_news_ticker(headlines)

    def _on_ticker_news_clicked(self):
        if self._latest_news_payload is None:
            self._trigger_news_fetch(auto_ticker=True, force_refresh=False)
            return
        self._start_mascot_ticker(self._latest_news_payload)

    def _on_stop_news_clicked(self):
        self.mascot.stop_news_ticker()
        self.mascot.say("已暫停新聞跑馬燈囉～", duration_sec=2.0)

    def _on_news_row_double_clicked(self, row: int, _col: int):
        title_item = self.news_table.item(row, 2)
        if title_item is None:
            return
        url = str(title_item.data(Qt.ItemDataRole.UserRole) or "").strip()
        if not url:
            return
        parsed = urlparse(url)
        if parsed.scheme in ("http", "https"):
            webbrowser.open(url)

    def _reset_alert_state(self):
        if self.mascot.fsm.current_state == PetState.ALERT:
            self.mascot.set_state("idle")

    def _scroll_chat_to_bottom(self):
        scrollbar = self.scroll_area.verticalScrollBar()
        if scrollbar is None:
            return
        target = scrollbar.maximum()
        current = scrollbar.value()
        if target <= current:
            scrollbar.setValue(target)
            return
        if self._scroll_anim is not None:
            self._scroll_anim.stop()
        anim = QPropertyAnimation(scrollbar, b"value", self)
        anim.setDuration(260)
        anim.setStartValue(current)
        anim.setEndValue(target)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._scroll_anim = anim
        anim.start()

    def _handle_quick_cmd(self, cmd: str):
        if cmd == "__UNDO__":
            self.append_chat_bubble("你", "復原上一步操作")
            self.signals.user_requested_undo.emit()
        elif cmd == "__REDO__":
            self.append_chat_bubble("你", "重做上一步操作")
            self.signals.user_requested_redo.emit()
        else:
            self.input_box.setText(cmd)
            self._send_message()

    def _send_message(self):
        text = self.input_box.text().strip()
        if not text:
            return
        self.input_box.clear()
        self.append_chat_bubble("你", text)
        if text.lower() not in (
            "復原",
            "復原上一步",
            "undo",
            "重做",
            "重做上一步",
            "redo",
            "再試一次",
            "重新執行",
            "重跑",
            "retry",
        ):
            self._show_thinking_bubble()
        self.signals.user_sent_message.emit(text)

    def _show_thinking_bubble(self):
        """發送訊息後立即顯示動態思考中氣泡，讓介面體感毫秒級回饋"""
        self._remove_thinking_bubble()
        wrapper = QWidget()
        wrapper.setObjectName("TabPage")
        row = QHBoxLayout(wrapper)
        row.setContentsMargins(0, 0, 0, 0)
        label = QLabel("💭 正在思考與處理中…")
        label.setStyleSheet(
            "background-color: #202334;"
            "border: 1px dashed #3B4261;"
            "color: #9AA5CE;"
            "padding: 9px 14px; border-radius: 14px; font-size: 12.5px;"
        )
        row.addWidget(label)
        row.addStretch()
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, wrapper)
        self._thinking_row_widget = wrapper
        self._thinking_label = label
        self._thinking_dots = 0
        self._thinking_timer.start()
        QTimer.singleShot(0, self._scroll_chat_to_bottom)

    def _tick_thinking_bubble(self):
        if self._thinking_label is None:
            self._thinking_timer.stop()
            return
        self._thinking_dots = (self._thinking_dots + 1) % 4
        dots = "." * self._thinking_dots
        self._thinking_label.setText(f"💭 正在思考與處理中{dots}")

    def _remove_thinking_bubble(self):
        self._thinking_timer.stop()
        if self._thinking_row_widget is not None:
            self.chat_layout.removeWidget(self._thinking_row_widget)
            self._thinking_row_widget.deleteLater()
            self._thinking_row_widget = None
            self._thinking_label = None

    @staticmethod
    def _format_bubble_html(message: str) -> str:
        """先做 HTML 跳脫防注入，再安全轉換常見的 **粗體** 與 `行內程式碼` 樣式"""
        safe = html.escape(message)
        safe = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", safe)
        safe = re.sub(
            r"`([^`]+)`",
            r"<span style='background-color:#161722;color:#F9E2AF;padding:2px 5px;border-radius:4px;'>\1</span>",
            safe,
        )
        return safe.replace("\n", "<br>")

    def append_chat_bubble(self, sender: str, message: str, animate: bool = True):
        is_user = sender == "你"
        time_str = datetime.now().strftime("%H:%M")
        safe_sender = html.escape(sender)
        safe_message = self._format_bubble_html(message)

        row_widget = QWidget()
        row_widget.setObjectName("TabPage")
        row = QHBoxLayout(row_widget)
        row.setContentsMargins(0, 0, 0, 0)
        bubble = QLabel(
            f"<b style='color:{'#A6E3A1' if is_user else '#89B4FA'};'>{safe_sender}</b> "
            f"<span style='color:#6C7086;font-size:11px;'>{time_str}</span><br>{safe_message}"
        )
        bubble.setTextFormat(Qt.TextFormat.RichText)
        bubble.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        bubble.setWordWrap(True)
        bubble.setMaximumWidth(560)
        if is_user:
            bubble.setStyleSheet(
                "background-color: #2A3352;"
                "border: 1px solid #3E4C7A;"
                "padding: 11px 16px; border-radius: 16px; font-size: 13px; color: #ECEFF8;"
            )
            row.addStretch()
            row.addWidget(bubble)
        else:
            bubble.setStyleSheet(
                "background-color: #232638;"
                "border: 1px solid #333852;"
                "padding: 11px 16px; border-radius: 16px; font-size: 13px; color: #DDE4F4;"
            )
            row.addWidget(bubble)
            row.addStretch()

        # 插入在底部 stretch（或思考氣泡）之前，並限制最大氣泡數避免長時間常駐累積記憶體
        insert_idx = max(0, self.chat_layout.count() - 1)
        if self._thinking_row_widget is not None:
            insert_idx = max(0, insert_idx - 1)
        self.chat_layout.insertWidget(insert_idx, row_widget)
        self._chat_bubble_widgets.append(row_widget)
        while len(self._chat_bubble_widgets) > self.MAX_CHAT_BUBBLES:
            oldest = self._chat_bubble_widgets.popleft()
            self.chat_layout.removeWidget(oldest)
            oldest.deleteLater()

        if animate and self.isVisible():
            effect = QGraphicsOpacityEffect(bubble)
            effect.setOpacity(0.0)
            bubble.setGraphicsEffect(effect)
            anim = QPropertyAnimation(effect, b"opacity", bubble)
            anim.setDuration(200)
            anim.setStartValue(0.0)
            anim.setEndValue(1.0)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)

            def _clear_effect(b: QLabel = bubble, a: QPropertyAnimation = anim):
                b.setGraphicsEffect(None)
                if a in self._bubble_anims:
                    self._bubble_anims.remove(a)

            anim.finished.connect(_clear_effect)
            self._bubble_anims.append(anim)
            anim.start()

        QTimer.singleShot(0, self._scroll_chat_to_bottom)

    def _on_agent_reply(self, sender: str, message: str):
        self._remove_thinking_bubble()
        self.append_chat_bubble(sender, message)
        self.mascot.say(message)

    def _on_confirm_requested(self, warning_text: str):
        self._alert_reset_timer.stop()
        self.mascot.set_state("alert", "請確認操作！")
        parent = self if self.isVisible() else None
        dialog = ConfirmDialog(warning_text, parent)
        self._active_confirm_dialog = dialog
        try:
            approved = dialog.exec() == ConfirmDialog.DialogCode.Accepted
        finally:
            self._active_confirm_dialog = None
        self.signals.confirmation_responded.emit(approved)

    def _on_briefing_ready(self, data: dict):
        summary = data.get("summary")
        has_stocks = "stocks" in data and isinstance(data["stocks"], list)
        has_schedule = "schedule" in data and isinstance(data["schedule"], list)

        # 支援局部更新：僅在 data 含 stocks 時更新自選股市分頁
        if has_stocks:
            if summary:
                self.briefing_summary.setText(f"🔔 {summary}")
            stocks = data["stocks"]
            self.stock_table.setRowCount(len(stocks))
            for r, item in enumerate(stocks):
                self.stock_table.setItem(r, 0, QTableWidgetItem(str(item.get("name", ""))))
                self.stock_table.setItem(r, 1, QTableWidgetItem(str(item.get("price", ""))))
                self.stock_table.setItem(r, 2, QTableWidgetItem(str(item.get("ma", ""))))
                self.stock_table.setItem(r, 3, QTableWidgetItem(str(item.get("advice", ""))))

        # 支援局部更新：僅在 data 含 schedule 時更新每日行程分頁
        if has_schedule:
            if summary and not has_stocks:
                self.schedule_summary.setText(f"📅 {summary}")
            elif has_schedule:
                self.schedule_summary.setText(
                    f"📅 今日行程已同步更新（共 {len(data['schedule'])} 個時段）"
                )
            self._populate_schedule_table(data["schedule"])

        if summary and not has_stocks and not has_schedule:
            self.briefing_summary.setText(f"🔔 {summary}")

        should_switch = bool(data.get("switch_tab", True))
        if should_switch:
            if has_schedule and not has_stocks:
                self.tabs.setCurrentIndex(2)
            else:
                self.tabs.setCurrentIndex(1)
            self.mascot.set_state("alert", "最新資料送達囉！")
            self._alert_reset_timer.start(5000)
            if self.tray_icon.isVisible():
                self.tray_icon.showMessage(
                    "每日 AI 簡報已就緒",
                    str(summary or "自選股市或今日生活行程已更新至對應分頁。"),
                    QSystemTrayIcon.MessageIcon.Information,
                    4000,
                )

    def closeEvent(self, event):
        """關閉視窗時只隱藏到系統托盤，精靈繼續在桌面待命"""
        if self._is_quitting:
            event.accept()
            return
        event.ignore()
        self.hide()
        self.mascot.say("我還在右下角陪你喔！")
