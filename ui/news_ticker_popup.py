from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class NewsTickerPopup(QWidget):
    """懸浮在小精靈頭頂的寬版新聞播報跑馬燈（完整顯示多行標題不截斷，支援暫停與上下則切換）"""

    prev_clicked = pyqtSignal()  # ty: ignore[missing-argument]
    next_clicked = pyqtSignal()  # ty: ignore[missing-argument]
    close_clicked = pyqtSignal()  # ty: ignore[missing-argument]
    body_clicked = pyqtSignal()  # ty: ignore[missing-argument]
    hover_changed = pyqtSignal(bool)  # ty: ignore[missing-argument]

    POPUP_WIDTH = 460
    POINTER_HEIGHT = 12

    def __init__(self):
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFixedWidth(self.POPUP_WIDTH)

        self._accent = QColor("#F9E2AF")
        self._pointer_x = float(self.POPUP_WIDTH // 2)
        self._is_hovered = False

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12 + self.POINTER_HEIGHT)
        root.setSpacing(8)

        # 頂部標題列：進度頁碼 + 懸停提示 + 上一則 / 下一則 / 關閉按鈕
        header = QHBoxLayout()
        header.setSpacing(6)

        self.badge_label = QLabel("📰 每日新聞跑馬燈")
        self.badge_label.setStyleSheet(
            "color: #F9E2AF; font-size: 12px; font-weight: bold; background: transparent;"
        )

        self.hint_label = QLabel("懸停可暫停 · 點擊看完整新聞")
        self.hint_label.setStyleSheet("color: #7F849C; font-size: 11px; background: transparent;")

        btn_style = (
            "QPushButton { background-color: #2B2E45; color: #CDD6F4; border: none;"
            " border-radius: 9px; padding: 2px 7px; font-size: 11px; font-weight: bold; }"
            "QPushButton:hover { background-color: #45475A; color: #FFFFFF; }"
        )
        close_style = (
            "QPushButton { background-color: #3B2736; color: #F38BA8; border: none;"
            " border-radius: 9px; padding: 2px 7px; font-size: 11px; font-weight: bold; }"
            "QPushButton:hover { background-color: #563348; color: #FFFFFF; }"
        )

        self.prev_btn = QPushButton("◀")
        self.prev_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.prev_btn.setToolTip("上一則新聞")
        self.prev_btn.setStyleSheet(btn_style)
        self.prev_btn.clicked.connect(self.prev_clicked.emit)

        self.next_btn = QPushButton("▶")
        self.next_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.next_btn.setToolTip("下一則新聞")
        self.next_btn.setStyleSheet(btn_style)
        self.next_btn.clicked.connect(self.next_clicked.emit)

        self.close_btn = QPushButton("✕")
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.setToolTip("停止跑馬燈播報")
        self.close_btn.setStyleSheet(close_style)
        self.close_btn.clicked.connect(self.close_clicked.emit)

        header.addWidget(self.badge_label)
        header.addWidget(self.hint_label)
        header.addStretch()
        header.addWidget(self.prev_btn)
        header.addWidget(self.next_btn)
        header.addWidget(self.close_btn)
        root.addLayout(header)

        # 完整多行新聞標題區（自動換行、絕不截斷！）
        self.headline_label = QLabel("")
        self.headline_label.setWordWrap(True)
        self.headline_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.headline_label.setStyleSheet(
            "color: #F2F5FF; font-family: 'Microsoft JhengHei', 'Segoe UI', sans-serif;"
            " font-size: 14px; font-weight: 600; background: transparent;"
        )
        root.addWidget(self.headline_label)

        # 底部細緻播報倒數進度條
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(4)
        self.progress_bar.setStyleSheet(
            "QProgressBar { background-color: #2B2E45; border: none; border-radius: 2px; }"
            "QProgressBar::chunk { background-color: #F9E2AF; border-radius: 2px; }"
        )
        root.addWidget(self.progress_bar)

    def show_headline(self, index: int, total: int, text: str, anchor_widget: QWidget):
        """更新新聞內容並自動調整卡片高度與螢幕安全邊界定位"""
        self.badge_label.setText(f"📰 每日新聞跑馬燈  {index} / {total}")
        self.headline_label.setText(text)
        self.progress_bar.setValue(0)
        self.adjustSize()
        self.setFixedWidth(self.POPUP_WIDTH)
        self.anchor_to(anchor_widget)
        if not self.isVisible():
            self.show()
        self.update()

    def set_progress(self, pct: int):
        self.progress_bar.setValue(max(0, min(100, pct)))

    def anchor_to(self, anchor_widget: QWidget):
        """貼齊小精靈正上方並自動夾緊於螢幕邊界內，確保右側與頂部永不超出畫面"""
        screen = anchor_widget.screen() or QApplication.primaryScreen()
        mascot_cx = anchor_widget.x() + anchor_widget.width() / 2.0
        popup_w = self.width()
        popup_h = max(self.sizeHint().height(), 96)
        self.resize(popup_w, popup_h)

        target_x = int(mascot_cx - popup_w / 2.0)
        target_y = int(anchor_widget.y() - popup_h + 24)

        if screen is not None:
            avail = screen.availableGeometry()
            min_x = avail.left() + 12
            max_x = avail.right() - popup_w - 12
            target_x = max(min_x, min(target_x, max_x))
            min_y = avail.top() + 12
            if target_y < min_y:
                target_y = min_y

        self._pointer_x = max(28.0, min(mascot_cx - target_x, popup_w - 28.0))
        self.move(target_x, target_y)
        self.update()

    def enterEvent(self, event):
        self._is_hovered = True
        self.hint_label.setText("⏸ 已暫停翻頁（移開滑鼠繼續）")
        self.hover_changed.emit(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._is_hovered = False
        self.hint_label.setText("懸停可暫停 · 點擊看完整新聞")
        self.hover_changed.emit(False)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event is not None and event.button() == Qt.MouseButton.LeftButton:
            self.body_clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        card_h = self.height() - self.POINTER_HEIGHT
        card_rect = QRectF(1.5, 1.5, self.width() - 3.0, card_h - 3.0)

        # 圓角深色卡片主體
        painter.setBrush(QBrush(QColor(26, 28, 44, 246)))
        painter.setPen(QPen(self._accent, 1.8))
        painter.drawRoundedRect(card_rect, 15, 15)

        # 指向小精靈頭頂的動態漫畫小尖角
        px = self._pointer_x
        base_y = card_h - 2.0
        pointer = QPolygonF(
            [
                QPointF(px - 8.0, base_y),
                QPointF(px + 8.0, base_y),
                QPointF(px, base_y + self.POINTER_HEIGHT - 1.0),
            ]
        )
        painter.setBrush(QBrush(QColor(26, 28, 44, 246)))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPolygon(pointer)

        # 尖角兩側描邊讓外框一體成形
        painter.setPen(QPen(self._accent, 1.8))
        painter.drawLine(
            QPointF(px - 8.0, base_y + 0.5), QPointF(px, base_y + self.POINTER_HEIGHT - 1.0)
        )
        painter.drawLine(
            QPointF(px + 8.0, base_y + 0.5), QPointF(px, base_y + self.POINTER_HEIGHT - 1.0)
        )
        painter.end()
