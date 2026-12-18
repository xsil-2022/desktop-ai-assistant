from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)


class ConfirmDialog(QDialog):
    """高風險本機檔案操作確認視窗（目前用於資料夾分類整理前之 Dry-Run 預覽確認）"""

    def __init__(self, warning_text: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("高風險本機檔案操作確認")
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
        self.setMinimumWidth(480)
        self.setMaximumHeight(540)
        self.setStyleSheet("""
            QDialog {
                background-color: #1E1E2E;
                color: #CDD6F4;
                border: 2px solid #F38BA8;
                border-radius: 10px;
                font-family: "Microsoft JhengHei", "Segoe UI", sans-serif;
            }
            QLabel#TitleLabel {
                color: #F38BA8;
                font-size: 16px;
                font-weight: bold;
                padding-bottom: 4px;
            }
            QScrollArea#PreviewScroll, QWidget#PreviewContainer {
                background-color: #181825;
                border: 1px solid #313244;
                border-radius: 8px;
            }
            QScrollBar:vertical {
                background-color: #181825;
                width: 8px;
                margin: 4px 2px;
                border-radius: 4px;
            }
            QScrollBar::handle:vertical {
                background-color: #45475A;
                min-height: 24px;
                border-radius: 4px;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 0px;
            }
            QLabel#BodyLabel {
                color: #CDD6F4;
                background-color: transparent;
                font-size: 13px;
                padding: 10px;
            }
            QPushButton#ApproveBtn {
                background-color: #A6E3A1;
                color: #11111B;
                font-weight: bold;
                padding: 8px 16px;
                border: none;
                border-radius: 6px;
            }
            QPushButton#ApproveBtn:hover {
                background-color: #94E2D5;
            }
            QPushButton#DenyBtn {
                background-color: #45475A;
                color: #CDD6F4;
                padding: 8px 16px;
                border: none;
                border-radius: 6px;
            }
            QPushButton#DenyBtn:hover {
                background-color: #585B70;
            }
        """)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        title = QLabel("⚠️ 偵測到高風險系統操作請求")
        title.setObjectName("TitleLabel")

        scroll = QScrollArea()
        scroll.setObjectName("PreviewScroll")
        scroll.setWidgetResizable(True)
        scroll.setMaximumHeight(360)

        container = QWidget()
        container.setObjectName("PreviewContainer")
        container_layout = QVBoxLayout(container)
        container_layout.setContentsMargins(2, 2, 2, 2)

        body = QLabel(warning_text)
        body.setObjectName("BodyLabel")
        body.setWordWrap(True)
        body.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        container_layout.addWidget(body)
        container_layout.addStretch()

        scroll.setWidget(container)

        btn_layout = QHBoxLayout()
        deny_btn = QPushButton("拒絕操作")
        deny_btn.setObjectName("DenyBtn")
        deny_btn.setDefault(True)
        deny_btn.clicked.connect(self.reject)

        approve_btn = QPushButton("確認預覽並允許執行")
        approve_btn.setObjectName("ApproveBtn")
        approve_btn.clicked.connect(self.accept)

        btn_layout.addStretch()
        btn_layout.addWidget(deny_btn)
        btn_layout.addWidget(approve_btn)

        layout.addWidget(title)
        layout.addWidget(scroll)
        layout.addLayout(btn_layout)
