import math
import random
from pathlib import Path
from typing import ClassVar

from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PyQt6.QtWidgets import QApplication, QFileDialog, QMenu, QWidget

from analytics.user_store import UserPreferencesStore
from ui.news_ticker_popup import NewsTickerPopup
from ui.pet_fsm import PetForm, PetFSM, PetState


class MascotWidget(QWidget):
    # PyQt6 6.12 QtCore.pyi stub 漏標 arguments 預設值
    clicked_to_open = pyqtSignal()  # ty: ignore[missing-argument]
    request_mock_briefing = pyqtSignal()  # ty: ignore[missing-argument]
    request_news_broadcast = pyqtSignal()  # ty: ignore[missing-argument]
    request_morning_checkin = pyqtSignal()  # ty: ignore[missing-argument]
    open_news_tab_requested = pyqtSignal()  # ty: ignore[missing-argument]
    request_quit = pyqtSignal()  # ty: ignore[missing-argument]
    form_changed = pyqtSignal(str)  # ty: ignore[missing-argument]

    FORM_LABELS: ClassVar[dict[PetForm, str]] = {
        PetForm.ASSISTANT: "👩‍💼 漂亮小助理",
        PetForm.CAT: "🐱 機甲小貓",
        PetForm.BUNNY: "🐰 垂耳兔兔",
        PetForm.CHICK: "🐥 奶油小雞",
        PetForm.GHOST: "👻 星空幽靈",
    }

    FORM_GREETINGS: ClassVar[dict[PetForm, str]] = {
        PetForm.ASSISTANT: "早安老闆～專屬漂亮小助理報到！✨",
        PetForm.CAT: "喵嗚～機甲小貓就位！🐱",
        PetForm.BUNNY: "蹦蹦跳！垂耳兔兔報到 🐰",
        PetForm.CHICK: "啾啾！奶油小雞登場 🐥",
        PetForm.GHOST: "呼～星空小精靈飄來囉 👻",
    }

    FORM_SNACKS: ClassVar[dict[PetForm, str]] = {
        PetForm.ASSISTANT: "下午茶時間～草莓馬卡龍好幸福 🧁",
        PetForm.CAT: "嚼嚼～小魚乾真香 🐟",
        PetForm.BUNNY: "喀滋喀滋～甜紅蘿蔔 🥕",
        PetForm.CHICK: "啄啄～奶油玉米粒真好吃 🌽",
        PetForm.GHOST: "亮晶晶的星星糖 ✦",
    }

    _FORM_ALIASES: ClassVar[dict[str, PetForm]] = {
        "assistant": PetForm.ASSISTANT,
        "secretary": PetForm.ASSISTANT,
        "girl": PetForm.ASSISTANT,
        "助理": PetForm.ASSISTANT,
        "小助理": PetForm.ASSISTANT,
        "漂亮小助理": PetForm.ASSISTANT,
        "秘書": PetForm.ASSISTANT,
        "小姐姐": PetForm.ASSISTANT,
        "美少女": PetForm.ASSISTANT,
        "cat": PetForm.CAT,
        "貓": PetForm.CAT,
        "小貓": PetForm.CAT,
        "機甲貓": PetForm.CAT,
        "bunny": PetForm.BUNNY,
        "rabbit": PetForm.BUNNY,
        "兔": PetForm.BUNNY,
        "兔兔": PetForm.BUNNY,
        "chick": PetForm.CHICK,
        "chicken": PetForm.CHICK,
        "雞": PetForm.CHICK,
        "小雞": PetForm.CHICK,
        "雞雞": PetForm.CHICK,
        "ghost": PetForm.GHOST,
        "spirit": PetForm.GHOST,
        "幽靈": PetForm.GHOST,
        "精靈": PetForm.GHOST,
    }

    DEFAULT_ASSISTANT_SPRITE = (
        Path(__file__).resolve().parent.parent / "assets" / "assistant_sprite.png"
    )

    def __init__(self, initial_form: PetForm = PetForm.CAT):
        super().__init__()
        # 透明背景 + 無邊框 + 永遠置頂 + 不佔工作列圖示
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.fsm = PetFSM()
        self.form: PetForm = initial_form
        self._store = UserPreferencesStore()
        self._assistant_pixmap: QPixmap | None = self._load_assistant_pixmap()
        self.setFixedSize(200, 235 if self.form == PetForm.ASSISTANT else 175)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._direction = 1  # 1: 往右走, -1: 往左走
        self._frame_tick = 0.0  # 絲滑 60 FPS 浮點動畫時間軸
        self._pos_x_accum = 0.0  # 60 FPS 子像素平滑巡邏累積器
        self._speech_text = ""  # 頭頂氣泡文字
        self._speech_ttl = 0  # 氣泡剩餘顯示幀數
        self._transform_fx_ttl = 0  # 變身星光粒子剩餘幀數
        self._is_hovered = False

        # 拖曳與點擊判定變數
        self._drag_start_global: QPoint | None = None
        self._win_start_pos: QPoint | None = None
        self._is_dragging = False
        self._drag_moved = False

        # 初始定位在主螢幕右下角工作列上方
        primary_screen = QApplication.primaryScreen()
        if primary_screen is not None:
            screen = primary_screen.availableGeometry()
            self.move(screen.right() - self.width() - 50, screen.bottom() - self.height() + 1)

        # 預先快取常用字型與狀態主色，避免 paintEvent 每秒重複配置物件
        self._font_bubble = QFont("Microsoft JhengHei", 9, QFont.Weight.Bold)
        self._font_alert = QFont("Arial", 11, QFont.Weight.Bold)
        self._font_zzz = (
            QFont("Arial", 8, QFont.Weight.Bold),
            QFont("Arial", 10, QFont.Weight.Bold),
            QFont("Arial", 12, QFont.Weight.Bold),
        )
        self._state_colors: dict[PetState, QColor] = {
            PetState.IDLE: QColor("#89B4FA"),  # 柔和天藍
            PetState.PATROL: QColor("#A6E3A1"),  # 活力薄荷綠
            PetState.HAPPY: QColor("#F5C2E7"),  # 粉嫩櫻花
            PetState.PLAYING: QColor("#F9E2AF"),  # 亮眼奶油黃
            PetState.EATING: QColor("#FAB387"),  # 暖心蜜桃橘
            PetState.THINKING: QColor("#CBA6F7"),  # 夢幻思考紫
            PetState.ALERT: QColor("#F38BA8"),  # 醒目警報粉紅
            PetState.SLEEPING: QColor("#9399B2"),  # 寧靜休眠灰藍
        }

        # 智慧自適應幀率動畫迴圈（動態時 60 FPS 絲滑，待機／休眠自動降 30 FPS 節能）
        self.anim_timer = QTimer(self)
        self.anim_timer.timeout.connect(self._on_anim_tick)
        self.anim_timer.start(33)

        # 每 4.5 秒觸發一次馬可夫鏈自主行為切換
        self.fsm_timer = QTimer(self)
        self.fsm_timer.timeout.connect(self._on_fsm_tick)
        self.fsm_timer.start(4500)

        # 新聞實況寬版懸浮跑馬燈（獨立懸浮卡片，460px 完整顯示不截斷、支援懸停暫停與上下則切換）
        self._ticker_queue: list[str] = []
        self._ticker_index = 0
        self._ticker_duration_ms = 5500
        self._ticker_elapsed_ms = 0
        self._ticker_paused = False
        self._ticker_timer = QTimer(self)
        self._ticker_timer.setInterval(100)
        self._ticker_timer.timeout.connect(self._on_ticker_progress_tick)

        self._ticker_popup = NewsTickerPopup()
        self._ticker_popup.prev_clicked.connect(self._prev_ticker_item)
        self._ticker_popup.next_clicked.connect(self._next_ticker_item)
        self._ticker_popup.close_clicked.connect(self.stop_news_ticker)
        self._ticker_popup.body_clicked.connect(self.open_news_tab_requested.emit)
        self._ticker_popup.hover_changed.connect(self._on_ticker_hover_changed)

    # ---------------- 外部狀態與型態控制 ----------------
    def set_state(self, state_str: str, speech: str = ""):
        """供外部訊號切換精靈狀態與氣泡提示"""
        try:
            target = PetState(state_str.strip().lower())
        except (ValueError, AttributeError):
            target = PetState.IDLE
        self.fsm.trigger_interrupt(target)
        if speech:
            self.say(speech)
        elif target == PetState.EATING:
            self.say(self.FORM_SNACKS[self.form])
        self.update()

    def _load_assistant_pixmap(self) -> QPixmap | None:
        """載入漂亮小助理高解析透明立繪（若自訂路徑權限受限或隨身碟已拔除，安全退回內建立繪不閃退）"""
        custom = self._store.get_custom_assistant_image()
        for candidate in (Path(custom) if custom else None, self.DEFAULT_ASSISTANT_SPRITE):
            if candidate is None:
                continue
            try:
                if not candidate.is_file():
                    continue
            except OSError:
                continue
            pix = QPixmap(str(candidate))
            if not pix.isNull():
                return pix
        return None

    def _sync_widget_size(self):
        """小助理立繪使用 200x235 精緻高度，其他 Q 版寵物維持 200x175，切換時腳底自動貼齊工作列"""
        target_h = 235 if self.form == PetForm.ASSISTANT else 175
        old_h = self.height()
        if old_h != target_h:
            self.setFixedSize(200, target_h)
            self.move(self.x(), self.y() + (old_h - target_h))

    def choose_custom_assistant_image(self):
        """讓使用者自由選擇任何喜歡的 PNG／JPG 圖片作為小助理立繪"""
        file_path, _ = QFileDialog.getOpenFileName(
            None,
            "選擇漂亮小助理立繪圖片（建議使用透明背景 PNG）",
            str(self.DEFAULT_ASSISTANT_SPRITE.parent),
            "圖片檔案 (*.png *.webp *.jpg *.jpeg)",
        )
        if not file_path:
            return
        pix = QPixmap(file_path)
        if pix.isNull():
            self.say("這張圖片打不開喔，換一張試試看吧～", duration_sec=3.0)
            return
        self._store.save_custom_assistant_image(file_path)
        self._assistant_pixmap = pix
        self.set_form(PetForm.ASSISTANT.value, announce=False)
        self.say("✨ 已換上專屬新立繪囉！好漂亮～", duration_sec=3.5)

    def reset_assistant_image(self):
        """還原回內建的高質感二次元小助理立繪"""
        self._store.save_custom_assistant_image("")
        self._assistant_pixmap = self._load_assistant_pixmap()
        self.set_form(PetForm.ASSISTANT.value, announce=False)
        self.say("✨ 已還原預設漂亮小助理立繪！", duration_sec=3.0)

    def set_form(self, form_str: str, announce: bool = True):
        """切換精靈外觀型態（assistant / cat / bunny / chick / ghost / random）"""
        key = str(form_str or "").strip().lower()
        if key in ("random", "隨機"):
            others = [f for f in PetForm if f != self.form]
            target = random.choice(others)
        else:
            target = self._FORM_ALIASES.get(key)
            if target is None:
                try:
                    target = PetForm(key)
                except ValueError:
                    target = PetForm.CAT

        self.form = target
        self._sync_widget_size()
        self._transform_fx_ttl = 48
        self.fsm.trigger_interrupt(PetState.HAPPY)
        if announce:
            self.say(self.FORM_GREETINGS[target])
        self.form_changed.emit(target.value)
        if self._ticker_popup.isVisible():
            self._ticker_popup.anchor_to(self)
        self.update()

    def pet_head(self):
        """摸摸頭互動：開心撒嬌冒愛心"""
        self.fsm.trigger_interrupt(PetState.HAPPY)
        self.say(
            random.choice(("呼嚕呼嚕～好舒服 💕", "最喜歡被摸摸頭了 ✨", "嘿嘿～開心到飛起來 ♥"))
        )

    def feed_snack(self):
        """餵食專屬點心"""
        self.fsm.trigger_interrupt(PetState.EATING)
        self.say(self.FORM_SNACKS[self.form])

    def say(self, text: str, duration_sec: float = 4.0):
        """讓精靈頭頂冒出對話氣泡"""
        self._speech_text = text.replace("\n", " ").strip()
        self._speech_ttl = max(1, int(duration_sec * 60))
        self.update()

    def start_news_ticker(self, headlines: list[str]):
        """啟動小精靈上方寬版新聞跑馬燈（完整顯示整則新聞標題，每則停留 5.5 秒且支援懸停暫停）"""
        cleaned = [h.strip() for h in headlines if h and h.strip()]
        if not cleaned:
            return
        self._ticker_queue = cleaned[:10]
        self._ticker_index = 0
        self._ticker_elapsed_ms = 0
        self._ticker_paused = False
        self.fsm.trigger_interrupt(PetState.PLAYING)
        self._show_current_ticker_item()
        self._ticker_timer.start()

    def stop_news_ticker(self):
        """停止新聞跑馬燈播報並收起寬版懸浮卡片"""
        if self._ticker_timer.isActive():
            self._ticker_timer.stop()
        self._ticker_queue.clear()
        self._ticker_index = 0
        self._ticker_elapsed_ms = 0
        self._ticker_paused = False
        self._ticker_popup.hide()
        if self.fsm.current_state == PetState.PLAYING:
            self.fsm.trigger_interrupt(PetState.IDLE)
        self.update()

    def _on_ticker_hover_changed(self, hovered: bool):
        self._ticker_paused = hovered

    def _show_current_ticker_item(self):
        if not self._ticker_queue or self._ticker_index >= len(self._ticker_queue):
            self._finish_ticker()
            return
        total = len(self._ticker_queue)
        display_idx = self._ticker_index + 1
        line = self._ticker_queue[self._ticker_index]
        self._ticker_elapsed_ms = 0
        self._speech_text = f"🎙️({display_idx}/{total}) {line}"
        self._speech_ttl = int((self._ticker_duration_ms / 1000.0 + 1.0) * 60)
        self._ticker_popup.show_headline(display_idx, total, line, self)
        self.update()

    def _finish_ticker(self):
        self._ticker_timer.stop()
        self._ticker_queue.clear()
        self._ticker_index = 0
        self._ticker_elapsed_ms = 0
        self._ticker_paused = False
        self._ticker_popup.hide()
        self.fsm.trigger_interrupt(PetState.HAPPY)
        self.say("🎙️ 今日焦點播報完畢！✨", duration_sec=3.0)

    def _prev_ticker_item(self):
        if not self._ticker_queue:
            return
        self._ticker_index = max(0, self._ticker_index - 1)
        self._show_current_ticker_item()

    def _next_ticker_item(self):
        if not self._ticker_queue:
            return
        self._ticker_index += 1
        self._show_current_ticker_item()

    def _on_ticker_progress_tick(self):
        if not self._ticker_queue or self._ticker_paused:
            return
        self._ticker_elapsed_ms += self._ticker_timer.interval()
        pct = int(self._ticker_elapsed_ms * 100 / self._ticker_duration_ms)
        self._ticker_popup.set_progress(pct)
        if self._ticker_elapsed_ms >= self._ticker_duration_ms:
            self._ticker_index += 1
            self._show_current_ticker_item()

    def _on_fsm_tick(self):
        if not self._is_dragging:
            self.fsm.step_markov()
            self.update()

    def _sync_frame_rate(self):
        """動態互動與移動時維持 60 FPS，平靜待機／休眠時自動切換 30 FPS 降低 CPU 佔用"""
        needs_high_fps = (
            self._is_dragging
            or self._transform_fx_ttl > 0
            or self.fsm.current_state not in (PetState.IDLE, PetState.SLEEPING)
        )
        target_ms = 16 if needs_high_fps else 33
        if self.anim_timer.interval() != target_ms:
            self.anim_timer.setInterval(target_ms)

    def _on_anim_tick(self):
        self._sync_frame_rate()
        dt_scale = self.anim_timer.interval() / 50.0
        # 維持一致視覺節奏：16ms 前進 0.32 單位（60 FPS），33ms 前進 0.66 單位（30 FPS）
        self._frame_tick += dt_scale
        ttl_step = 1 if self.anim_timer.interval() <= 20 else 2
        if self._speech_ttl > 0:
            self._speech_ttl = max(0, self._speech_ttl - ttl_step)
            if self._speech_ttl == 0:
                self._speech_text = ""
        if self._transform_fx_ttl > 0:
            self._transform_fx_ttl = max(0, self._transform_fx_ttl - ttl_step)

        # 巡邏狀態下沿當前螢幕工作列 60 FPS 平滑滑行並自動邊界反彈
        if self.fsm.current_state == PetState.PATROL and not self._is_dragging:
            current_screen = self.screen() or QApplication.primaryScreen()
            if current_screen is not None:
                screen = current_screen.availableGeometry()
                min_x = screen.left()
                max_x = screen.left() + screen.width() - self.width()
                speed = 0.75 if self.form != PetForm.BUNNY else 1.05
                self._pos_x_accum += speed * self._direction
                step_px = int(self._pos_x_accum)
                if step_px != 0:
                    self._pos_x_accum -= step_px
                    next_x = self.x() + step_px
                    if next_x <= min_x:
                        next_x = min_x
                        self._direction = 1
                        self._pos_x_accum = 0.0
                    elif next_x >= max_x:
                        next_x = max_x
                        self._direction = -1
                        self._pos_x_accum = 0.0
                    self.move(next_x, self.y())

        self.update()

    # ---------------- 滑鼠互動（拖曳 / 單擊 / 中鍵摸頭 / 右鍵選單） ----------------
    def moveEvent(self, event):
        if self._ticker_popup.isVisible():
            self._ticker_popup.anchor_to(self)
        super().moveEvent(event)

    def closeEvent(self, event):
        self._ticker_timer.stop()
        self._ticker_popup.close()
        super().closeEvent(event)

    def enterEvent(self, event):
        self._is_hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._is_hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            self.pet_head()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self.pet_head()
                event.accept()
                return
            self._drag_start_global = event.globalPosition().toPoint()
            self._win_start_pos = self.pos()
            self._is_dragging = True
            self._drag_moved = False
            event.accept()

    def mouseMoveEvent(self, event):
        if self._is_dragging:
            if not (event.buttons() & Qt.MouseButton.LeftButton):
                self._is_dragging = False
                self._drag_moved = False
                self._drag_start_global = None
                self._win_start_pos = None
                return
            if self._drag_start_global is not None and self._win_start_pos is not None:
                cur = event.globalPosition().toPoint()
                delta = cur - self._drag_start_global
                if not self._drag_moved and math.hypot(delta.x(), delta.y()) >= 5.0:
                    self._drag_moved = True
                self.move(self._win_start_pos + delta)
                event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._drag_start_global is not None:
            end_pos = event.globalPosition().toPoint()
            dist = math.hypot(
                end_pos.x() - self._drag_start_global.x(),
                end_pos.y() - self._drag_start_global.y(),
            )
            was_moved = self._drag_moved or dist >= 5.0
            self._is_dragging = False
            self._drag_moved = False
            self._drag_start_global = None
            self._win_start_pos = None

            # 移動距離小於 5 像素判定為「點擊」
            if not was_moved:
                if self.fsm.current_state == PetState.SLEEPING:
                    self.fsm.trigger_interrupt(PetState.IDLE)
                    self.say("早安！有什麼吩咐？")
                elif self.fsm.current_state == PetState.ALERT:
                    self.fsm.trigger_interrupt(PetState.IDLE)
                self.clicked_to_open.emit()
            else:
                self.say("著陸成功！✨", duration_sec=2.0)
            event.accept()

    def contextMenuEvent(self, event):
        """右鍵快捷選單（含多型態變身與可愛互動動作）"""
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background-color: #1E1E2E; color: #CDD6F4; border: 1px solid #45475A; border-radius: 6px; padding: 4px; }"
            "QMenu::item { padding: 6px 18px; border-radius: 4px; }"
            "QMenu::item:selected { background-color: #89B4FA; color: #11111B; }"
            "QMenu::separator { height: 1px; background: #313244; margin: 4px 8px; }"
        )
        open_act = menu.addAction("💬 開啟主視窗")
        brief_act = menu.addAction("📊 立即更新每日摘要（股市指標與行程）")
        news_act = menu.addAction("📰 立即抓取 Google News RSS 新聞")
        checkin_act = menu.addAction("☀️ 立即測試 09:00 每日行程詢問")
        menu.addSeparator()

        # 外觀型態子選單
        form_menu = menu.addMenu("✨ 切換精靈型態")
        form_actions = {}
        random_form_act = custom_img_act = reset_img_act = None
        if form_menu is not None:
            for f, label in self.FORM_LABELS.items():
                prefix = "✓ " if f == self.form else "   "
                form_actions[form_menu.addAction(f"{prefix}{label}")] = f
            random_form_act = form_menu.addAction("🎲 隨機變身")
            form_menu.addSeparator()
            custom_img_act = form_menu.addAction("🖼️ 自訂小助理圖片...")
            reset_img_act = form_menu.addAction("🔄 還原預設小助理立繪")

        # 可愛互動動作子選單
        act_menu = menu.addMenu("🎀 互動動作")
        pet_act = feed_act = play_act = patrol_act = sleep_act = None
        if act_menu is not None:
            pet_act = act_menu.addAction("💕 摸摸頭")
            feed_act = act_menu.addAction("🍪 餵食點心")
            play_act = act_menu.addAction("🎵 跳舞玩耍")
            patrol_act = act_menu.addAction("🐾 開始巡邏")
            sleep_act = act_menu.addAction("💤 去睡覺")

        menu.addSeparator()
        quit_act = menu.addAction("🚪 結束程式")

        action = menu.exec(event.globalPos())
        if action is None:
            return
        if action == open_act:
            self.clicked_to_open.emit()
        elif action == brief_act:
            self.request_mock_briefing.emit()
        elif action == news_act:
            self.request_news_broadcast.emit()
        elif action == checkin_act:
            self.request_morning_checkin.emit()
        elif action in form_actions:
            self.set_form(form_actions[action].value)
        elif action == random_form_act:
            self.set_form("random")
        elif action == custom_img_act:
            self.choose_custom_assistant_image()
        elif action == reset_img_act:
            self.reset_assistant_image()
        elif action == pet_act:
            self.pet_head()
        elif action == feed_act:
            self.feed_snack()
        elif action == play_act:
            self.set_state("playing", "啦啦啦～一起搖擺 🎵")
        elif action == patrol_act:
            self.set_state("patrol", "出發巡邏工作列囉 🐾")
        elif action == sleep_act:
            self.set_state("sleeping", "晚安～呼呼大睡去 💤")
        elif action == quit_act:
            self.request_quit.emit()

    # ---------------- QPainter 可愛多型態繪製引擎 ----------------
    def _state_accent_color(self, state: PetState) -> QColor:
        return self._state_colors.get(state, self._state_colors[PetState.IDLE])

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        state = self.fsm.current_state
        t = self._frame_tick
        is_dangling = self._is_dragging and self._drag_moved

        # 動態彈跳與搖擺偏移
        sway_x = 0.0
        if is_dangling:
            bounce = math.sin(t * 0.6) * 2.0
            sway_x = math.sin(t * 0.5) * 3.0
        elif state == PetState.SLEEPING:
            bounce = math.sin(t * 0.08) * 1.0
        elif state == PetState.HAPPY:
            bounce = -abs(math.sin(t * 0.42)) * 8.0
        elif state == PetState.PLAYING:
            bounce = -abs(math.sin(t * 0.35)) * 6.0
            sway_x = math.sin(t * 0.35) * 6.0
        elif state == PetState.PATROL:
            bounce = -abs(math.sin(t * 0.35)) * (7.0 if self.form == PetForm.BUNNY else 4.5)
        elif self.form == PetForm.GHOST:
            bounce = math.sin(t * 0.18) * 4.5
        else:
            bounce = math.sin(t * 0.2) * 2.2

        cx = self.width() / 2 + sway_x
        ground_y = float(self.height() - 19)
        cy = (ground_y - 44.0) + bounce
        accent = self._state_accent_color(state)

        # 1. 地面柔和陰影（被拖曳懸空時隱藏）
        if not is_dangling:
            shadow_scale = max(0.7, 1.0 + bounce * 0.025)
            shadow_w = (62.0 if self.form == PetForm.ASSISTANT else 66.0) * shadow_scale
            shadow_h = 10.0 * shadow_scale
            painter.setBrush(QBrush(QColor(17, 17, 27, 75)))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QRectF(cx - shadow_w / 2, ground_y, shadow_w, shadow_h))

        # 2. 依目前外觀型態繪製可愛角色本體
        if self.form == PetForm.ASSISTANT:
            self._draw_assistant_sprite(
                painter, cx, ground_y, bounce, state, accent, t, is_dangling
            )
        elif self.form == PetForm.CAT:
            self._draw_cat_form(painter, cx, cy, state, accent, t, is_dangling)
        elif self.form == PetForm.BUNNY:
            self._draw_bunny_form(painter, cx, cy, state, accent, t, is_dangling)
        elif self.form == PetForm.CHICK:
            self._draw_chick_form(painter, cx, cy, state, accent, t, is_dangling)
        else:
            self._draw_ghost_form(painter, cx, cy, state, accent, t, is_dangling)

        # 3. 狀態特效粒子（愛心、音符、Zzz、思考點點、警報、變身星光）
        fx_cy = (ground_y - 120.0 + bounce) if self.form == PetForm.ASSISTANT else cy
        self._draw_state_effects(painter, cx, fx_cy, state, accent, t)

        # 4. 頭頂漫畫對話氣泡（寬版跑馬燈開啟時改由懸浮卡片顯示，避免重複遮擋）
        if self._speech_text and not self._ticker_popup.isVisible():
            self._draw_speech_bubble(painter, accent)

        painter.end()

    # ---------------- 4 種外觀型態繪製 ----------------
    def _draw_cat_form(
        self,
        painter: QPainter,
        cx: float,
        cy: float,
        state: PetState,
        accent: QColor,
        t: float,
        dangling: bool,
    ):
        # 搖擺小貓尾巴（畫在身體後方，線條圓潤不壓到手手）
        tail_dir = -self._direction
        tail_wag = (
            math.sin(t * (0.45 if state in (PetState.HAPPY, PetState.PLAYING) else 0.18)) * 7.0
        )
        tail_path = QPainterPath(QPointF(cx + tail_dir * 38, cy + 16))
        tail_path.cubicTo(
            QPointF(cx + tail_dir * 58, cy + 12 + tail_wag * 0.4),
            QPointF(cx + tail_dir * 64, cy - 12 + tail_wag),
            QPointF(cx + tail_dir * 50, cy - 18 + tail_wag),
        )
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor("#89B4FA"), 6.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawPath(tail_path)
        painter.setPen(QPen(QColor("#3B3E57"), 3.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawPath(tail_path)

        # 頭頂發光小天線
        painter.setPen(QPen(QColor("#BAC2DE"), 2.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(cx, cy - 33), QPointF(cx, cy - 46))
        pulse = (
            1.8 * math.sin(t * 0.45)
            if state in (PetState.THINKING, PetState.ALERT, PetState.HAPPY)
            else 0.0
        )
        bulb_r = 6.5 + pulse
        painter.setBrush(QBrush(QColor(accent.red(), accent.green(), accent.blue(), 80)))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(cx, cy - 49), bulb_r + 3.5, bulb_r + 3.5)
        painter.setBrush(QBrush(accent))
        painter.drawEllipse(QPointF(cx, cy - 49), bulb_r, bulb_r)

        # 圓潤貓耳（外耳 + 粉嫩內耳）
        body_grad = QLinearGradient(cx, cy - 34, cx, cy + 36)
        body_grad.setColorAt(0.0, QColor("#45475A"))
        body_grad.setColorAt(1.0, QColor("#282A3A"))
        painter.setBrush(QBrush(body_grad))
        painter.setPen(QPen(QColor("#89B4FA"), 2.4))

        for side in (-1, 1):
            ear = QPolygonF(
                [
                    QPointF(cx + side * 14, cy - 30),
                    QPointF(cx + side * 36, cy - 46),
                    QPointF(cx + side * 38, cy - 16),
                ]
            )
            painter.drawPolygon(ear)
            inner = QPolygonF(
                [
                    QPointF(cx + side * 19, cy - 28),
                    QPointF(cx + side * 32, cy - 39),
                    QPointF(cx + side * 33, cy - 21),
                ]
            )
            painter.setBrush(QBrush(QColor("#F5C2E7")))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawPolygon(inner)
            painter.setBrush(QBrush(body_grad))
            painter.setPen(QPen(QColor("#89B4FA"), 2.4))

        # 胖嘟嘟圓滾主體
        squish = 2.0 if state == PetState.SLEEPING else 0.0
        body_rect = QRectF(cx - 43 - squish, cy - 32 + squish, 86 + squish * 2, 68 - squish)
        painter.drawRoundedRect(body_rect, 31, 31)

        # 頂部柔和反光
        painter.setBrush(QBrush(QColor(255, 255, 255, 26)))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QRectF(cx - 26, cy - 28 + squish, 52, 11))

        # 可愛小手手（開心/玩耍/警報時舉高高）
        self._draw_side_paws(painter, cx, cy, state, t, QColor("#45475A"), QColor("#89B4FA"))

        # 臉部螢幕面罩
        face_rect = QRectF(cx - 33, cy - 18 + squish * 0.5, 66, 42 - squish * 0.5)
        painter.setBrush(QBrush(QColor("#11111B")))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(face_rect, 18, 18)

        # 眼睛、腮紅、小貓嘴 ω
        self._draw_face_expression(
            painter,
            cx,
            cy + 1,
            state,
            accent,
            t,
            dangling,
            eye_color=accent,
            mouth_color=accent,
            dark_face=True,
        )

        # 吃點心：小魚乾
        if state == PetState.EATING:
            self._draw_snack(painter, cx, cy + 16, t)
        # 走路小肉球腳腳
        self._draw_feet(painter, cx, cy, state, t, dangling, QColor("#89B4FA"))

    def _draw_bunny_form(
        self,
        painter: QPainter,
        cx: float,
        cy: float,
        state: PetState,
        accent: QColor,
        t: float,
        dangling: bool,
    ):
        # 背後毛茸茸小圓尾
        tail_dir = -self._direction
        painter.setBrush(QBrush(QColor("#FFF0F6")))
        painter.setPen(QPen(QColor("#F5C2E7"), 2.0))
        painter.drawEllipse(QPointF(cx + tail_dir * 42, cy + 18), 9, 9)

        # 軟萌晃動長兔耳
        ear_sway = math.sin(t * 0.25) * 4.0
        for side in (-1, 1):
            painter.save()
            painter.translate(cx + side * 18, cy - 28)
            angle = side * (14 + ear_sway) if state != PetState.SLEEPING else side * 38
            painter.rotate(angle)
            ear_grad = QLinearGradient(0, -34, 0, 4)
            ear_grad.setColorAt(0.0, QColor("#FFF7FB"))
            ear_grad.setColorAt(1.0, QColor("#F5E0EC"))
            painter.setBrush(QBrush(ear_grad))
            painter.setPen(QPen(QColor("#F5C2E7"), 2.2))
            painter.drawRoundedRect(QRectF(-9, -32, 18, 36), 9, 9)
            painter.setBrush(QBrush(QColor(243, 139, 168, 145)))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(QRectF(-4.5, -26, 9, 25), 4.5, 4.5)
            painter.restore()

        # 奶油軟綿圓滾身體
        squish = 2.0 if state == PetState.SLEEPING else 0.0
        body_grad = QLinearGradient(cx, cy - 34, cx, cy + 38)
        body_grad.setColorAt(0.0, QColor("#FFF9FC"))
        body_grad.setColorAt(1.0, QColor("#F3DCEB"))
        painter.setBrush(QBrush(body_grad))
        painter.setPen(QPen(QColor("#F5C2E7"), 2.4))
        painter.drawRoundedRect(
            QRectF(cx - 42 - squish, cy - 30 + squish, 84 + squish * 2, 66 - squish),
            32,
            32,
        )

        # 頭頂可愛小蝴蝶結髮飾
        bow_y = cy - 27 + squish
        painter.setBrush(QBrush(accent))
        painter.setPen(QPen(QColor("#F38BA8"), 1.2))
        left_bow = QPolygonF(
            [
                QPointF(cx, bow_y),
                QPointF(cx - 10, bow_y - 5),
                QPointF(cx - 10, bow_y + 5),
            ]
        )
        right_bow = QPolygonF(
            [
                QPointF(cx, bow_y),
                QPointF(cx + 10, bow_y - 5),
                QPointF(cx + 10, bow_y + 5),
            ]
        )
        painter.drawPolygon(left_bow)
        painter.drawPolygon(right_bow)
        painter.setBrush(QBrush(QColor("#FFFFFF")))
        painter.drawEllipse(QPointF(cx, bow_y), 3.0, 3.0)

        self._draw_side_paws(painter, cx, cy, state, t, QColor("#FFF5FA"), QColor("#F5C2E7"))

        # 粉紅小鼻頭 + 表情
        self._draw_face_expression(
            painter,
            cx,
            cy + 1,
            state,
            accent,
            t,
            dangling,
            eye_color=QColor("#313244"),
            mouth_color=QColor("#E67E9E"),
            dark_face=False,
            show_nose=True,
        )

        if state == PetState.EATING:
            self._draw_snack(painter, cx, cy + 16, t)
        self._draw_feet(painter, cx, cy, state, t, dangling, QColor("#F5C2E7"))

    def _draw_chick_form(
        self,
        painter: QPainter,
        cx: float,
        cy: float,
        state: PetState,
        accent: QColor,
        t: float,
        dangling: bool,
    ):
        # 頭頂三根彈跳呆毛
        tuft_sway = math.sin(t * 0.3) * 3.0
        painter.setPen(QPen(QColor("#FAB387"), 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(cx, cy - 32), QPointF(cx + tuft_sway, cy - 46))
        painter.drawLine(QPointF(cx - 4, cy - 31), QPointF(cx - 11 + tuft_sway * 0.7, cy - 42))
        painter.drawLine(QPointF(cx + 4, cy - 31), QPointF(cx + 11 + tuft_sway * 0.7, cy - 42))

        # 拍動的小翅膀
        flap = (
            math.sin(
                t
                * (
                    0.7
                    if state in (PetState.HAPPY, PetState.PLAYING, PetState.PATROL) or dangling
                    else 0.18
                )
            )
            * 18.0
        )
        for side in (-1, 1):
            painter.save()
            painter.translate(cx + side * 41, cy + 4)
            painter.rotate(side * (-15 - flap))
            painter.setBrush(QBrush(QColor("#F9E2AF")))
            painter.setPen(QPen(QColor("#FAB387"), 2.0))
            painter.drawEllipse(QRectF(-10, -7, 20, 14))
            painter.restore()

        # 鵝黃圓潤糰子身體
        squish = 2.0 if state == PetState.SLEEPING else 0.0
        body_grad = QLinearGradient(cx, cy - 34, cx, cy + 38)
        body_grad.setColorAt(0.0, QColor("#FFF6C3"))
        body_grad.setColorAt(1.0, QColor("#F9D88C"))
        painter.setBrush(QBrush(body_grad))
        painter.setPen(QPen(QColor("#FAB387"), 2.4))
        painter.drawEllipse(
            QRectF(cx - 43 - squish, cy - 32 + squish, 86 + squish * 2, 70 - squish)
        )

        # 頂部圓潤高光
        painter.setBrush(QBrush(QColor(255, 255, 255, 95)))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QRectF(cx - 22, cy - 26 + squish, 26, 10))

        # 可愛眼睛與紅臉頰
        self._draw_face_expression(
            painter,
            cx,
            cy - 1,
            state,
            accent,
            t,
            dangling,
            eye_color=QColor("#2B2523"),
            mouth_color=QColor("#E67E22"),
            dark_face=False,
            is_chick=True,
        )

        # 橘色小小尖嘴（說話或吃東西時會張合！）
        beak_open = (
            3.0
            if (self._speech_text and (t % 8) < 4) or (state == PetState.EATING and (t % 6) < 3)
            else 0.0
        )
        painter.setBrush(QBrush(QColor("#FE8019")))
        painter.setPen(QPen(QColor("#D65D0E"), 1.4))
        upper_beak = QPolygonF(
            [
                QPointF(cx - 7, cy + 5),
                QPointF(cx + 7, cy + 5),
                QPointF(cx, cy + 12 - beak_open * 0.4),
            ]
        )
        painter.drawPolygon(upper_beak)
        if beak_open > 0:
            lower_beak = QPolygonF(
                [
                    QPointF(cx - 5, cy + 8),
                    QPointF(cx + 5, cy + 8),
                    QPointF(cx, cy + 13 + beak_open),
                ]
            )
            painter.setBrush(QBrush(QColor("#F38BA8")))
            painter.drawPolygon(lower_beak)

        if state == PetState.EATING:
            self._draw_snack(painter, cx, cy + 18, t)

        self._draw_feet(painter, cx, cy, state, t, dangling, QColor("#FE8019"))

    def _draw_ghost_form(
        self,
        painter: QPainter,
        cx: float,
        cy: float,
        state: PetState,
        accent: QColor,
        t: float,
        dangling: bool,
    ):
        # 漂浮金色星星皇冠 / 光環
        crown_y = cy - 42 + math.sin(t * 0.3) * 2.0
        painter.setBrush(QBrush(QColor("#F9E2AF")))
        painter.setPen(QPen(QColor("#FAB387"), 1.6))
        crown = QPolygonF(
            [
                QPointF(cx - 13, crown_y + 8),
                QPointF(cx - 15, crown_y - 3),
                QPointF(cx - 6, crown_y + 3),
                QPointF(cx, crown_y - 7),
                QPointF(cx + 6, crown_y + 3),
                QPointF(cx + 15, crown_y - 3),
                QPointF(cx + 13, crown_y + 8),
            ]
        )
        painter.drawPolygon(crown)

        # 夢幻漸層半透明波浪精靈身體
        ghost_path = QPainterPath()
        ghost_path.moveTo(cx - 40, cy + 28)
        ghost_path.lineTo(cx - 40, cy - 4)
        ghost_path.cubicTo(
            QPointF(cx - 40, cy - 40),
            QPointF(cx + 40, cy - 40),
            QPointF(cx + 40, cy - 4),
        )
        ghost_path.lineTo(cx + 40, cy + 28)
        # 底部動畫波浪裙擺
        wave = math.sin(t * 0.35) * 4.0
        ghost_path.quadTo(QPointF(cx + 27, cy + 40 + wave), QPointF(cx + 14, cy + 29))
        ghost_path.quadTo(QPointF(cx, cy + 40 - wave), QPointF(cx - 14, cy + 29))
        ghost_path.quadTo(QPointF(cx - 27, cy + 40 + wave), QPointF(cx - 40, cy + 28))
        ghost_path.closeSubpath()

        body_grad = QLinearGradient(cx, cy - 36, cx, cy + 40)
        body_grad.setColorAt(0.0, QColor(235, 238, 255, 240))
        body_grad.setColorAt(1.0, QColor(203, 166, 247, 225))
        painter.setBrush(QBrush(body_grad))
        painter.setPen(QPen(QColor("#B4BEFE"), 2.2))
        painter.drawPath(ghost_path)

        # 小手手
        self._draw_side_paws(
            painter, cx, cy, state, t, QColor(235, 238, 255, 235), QColor("#B4BEFE")
        )

        # 臉部表情
        self._draw_face_expression(
            painter,
            cx,
            cy + 1,
            state,
            accent,
            t,
            dangling,
            eye_color=QColor("#313244"),
            mouth_color=QColor("#8839EF"),
            dark_face=False,
        )

        if state == PetState.EATING:
            self._draw_snack(painter, cx, cy + 16, t)

    def _draw_assistant_sprite(
        self,
        painter: QPainter,
        cx: float,
        ground_y: float,
        bounce: float,
        state: PetState,
        accent: QColor,
        t: float,
        dangling: bool,
    ):
        """以高質感透明二次元立繪搭配 Live2D 風格呼吸縮放、傾角擺動與方向翻轉繪製漂亮小助理"""
        if self._assistant_pixmap is None or self._assistant_pixmap.isNull():
            self._draw_ghost_form(painter, cx, ground_y - 44.0 + bounce, state, accent, t, dangling)
            return

        pix = self._assistant_pixmap
        target_h = 178.0
        aspect = pix.width() / max(1, pix.height())
        target_w = min(145.0, target_h * aspect)
        target_h = target_w / max(0.01, aspect)

        # Live2D 風格平滑呼吸與情緒動態（以腳底為錨點自然伸展）
        breath = math.sin(t * (0.08 if state == PetState.SLEEPING else 0.18))
        scale_y = 1.0 + breath * 0.018
        scale_x = 1.0 - breath * 0.008
        if state == PetState.ALERT:
            scale_x *= 1.04
            scale_y *= 1.04

        if dangling:
            tilt = math.sin(t * 0.55) * 9.0
        elif state == PetState.PLAYING:
            tilt = math.sin(t * 0.35) * 6.0
        elif state == PetState.HAPPY:
            tilt = math.sin(t * 0.45) * 4.0
        elif state == PetState.PATROL:
            tilt = self._direction * (2.2 + math.sin(t * 0.45) * 2.5)
        elif state == PetState.THINKING:
            tilt = 3.0 + math.sin(t * 0.22) * 1.5
        elif state == PetState.SLEEPING:
            tilt = -3.5
        else:
            tilt = math.sin(t * 0.09) * 1.2

        foot_y = ground_y + 4.0 + bounce

        painter.save()
        painter.translate(cx, foot_y)
        painter.rotate(tilt)
        flip_x = -1.0 if (state == PetState.PATROL and self._direction < 0) else 1.0
        painter.scale(scale_x * flip_x, scale_y)
        if state == PetState.SLEEPING:
            painter.setOpacity(0.84)

        dest = QRectF(-target_w / 2.0, -target_h, target_w, target_h)
        src = QRectF(0.0, 0.0, float(pix.width()), float(pix.height()))
        painter.drawPixmap(dest, pix, src)
        painter.restore()

        # 吃點心時在身旁飄浮一顆草莓馬卡龍
        if state == PetState.EATING:
            self._draw_snack(painter, cx + 32.0, foot_y - target_h * 0.58, t)

    # ---------------- 共用可愛五官、手腳、點心與特效 ----------------
    def _draw_side_paws(
        self,
        painter: QPainter,
        cx: float,
        cy: float,
        state: PetState,
        t: float,
        fill: QColor,
        border: QColor,
    ):
        raised = state in (PetState.HAPPY, PetState.PLAYING, PetState.ALERT)
        wave = math.sin(t * 0.5) * 5.0 if raised else math.sin(t * 0.2) * 1.5
        y_off = -4.0 if raised else 8.0
        painter.setBrush(QBrush(fill))
        painter.setPen(QPen(border, 2.0))
        painter.drawEllipse(QRectF(cx - 49, cy + y_off + wave, 14, 12))
        painter.drawEllipse(QRectF(cx + 35, cy + y_off - wave, 14, 12))

    def _draw_feet(
        self,
        painter: QPainter,
        cx: float,
        cy: float,
        state: PetState,
        t: float,
        dangling: bool,
        color: QColor,
    ):
        if dangling:
            step_l = math.sin(t * 1.15) * 5.5
        elif state == PetState.PATROL:
            step_l = math.sin(t * 0.45) * 4.0
        elif state == PetState.PLAYING:
            step_l = math.sin(t * 0.55) * 3.0
        else:
            step_l = 0.0
        step_r = -step_l
        painter.setBrush(QBrush(color))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(QRectF(cx - 25, cy + 33 + step_l, 18, 9), 4.5, 4.5)
        painter.drawRoundedRect(QRectF(cx + 7, cy + 33 + step_r, 18, 9), 4.5, 4.5)

    def _draw_face_expression(
        self,
        painter: QPainter,
        cx: float,
        cy: float,
        state: PetState,
        accent: QColor,
        t: float,
        dangling: bool,
        eye_color: QColor,
        mouth_color: QColor,
        dark_face: bool,
        show_nose: bool = False,
        is_chick: bool = False,
    ):
        look_x = (
            4.0 * self._direction
            if state == PetState.PATROL
            else (2.5 * math.sin(t * 0.08) if state == PetState.IDLE else 0.0)
        )
        is_blinking = (int(t) % 65) in (0, 1, 2)

        # 粉嫩腮紅（懸停、開心、吃東西時更紅潤！）
        blush_alpha = (
            185
            if (self._is_hovered or state in (PetState.HAPPY, PetState.EATING, PetState.PLAYING))
            else 125
        )
        painter.setBrush(QBrush(QColor(243, 139, 168, blush_alpha)))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QRectF(cx - 30, cy + 6, 12, 6.5))
        painter.drawEllipse(QRectF(cx + 18, cy + 6, 12, 6.5))

        # 眼睛繪製
        left_x = cx - 15 + look_x
        right_x = cx + 15 + look_x
        eye_y = cy - 2

        if dangling:
            # 被拎起懸空的害羞 > < 眼
            painter.setPen(QPen(eye_color, 2.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(left_x - 5, eye_y - 4), QPointF(left_x + 4, eye_y))
            painter.drawLine(QPointF(left_x + 4, eye_y), QPointF(left_x - 5, eye_y + 4))
            painter.drawLine(QPointF(right_x + 5, eye_y - 4), QPointF(right_x - 4, eye_y))
            painter.drawLine(QPointF(right_x - 4, eye_y), QPointF(right_x + 5, eye_y + 4))
        elif state == PetState.SLEEPING:
            # 彎彎熟睡眼 ︶ ︶
            painter.setPen(QPen(eye_color, 2.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawArc(QRectF(left_x - 7, eye_y - 4, 14, 10), 190 * 16, 160 * 16)
            painter.drawArc(QRectF(right_x - 7, eye_y - 4, 14, 10), 190 * 16, 160 * 16)
        elif state == PetState.HAPPY or (state == PetState.EATING and (t % 10) < 6):
            # 開心彎彎笑眼 ^ ^
            painter.setPen(QPen(eye_color, 3.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawArc(QRectF(left_x - 7, eye_y - 4, 14, 11), 15 * 16, 150 * 16)
            painter.drawArc(QRectF(right_x - 7, eye_y - 4, 14, 11), 15 * 16, 150 * 16)
        elif is_blinking and state != PetState.ALERT:
            # 自然眨眼
            painter.setPen(QPen(eye_color, 2.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(left_x - 6, eye_y), QPointF(left_x + 6, eye_y))
            painter.drawLine(QPointF(right_x - 6, eye_y), QPointF(right_x + 6, eye_y))
        elif state == PetState.PLAYING:
            # 玩耍閃亮星星眼 ✦（暗色面罩用純白對比星光，亮色臉龐用金黃星光）
            painter.setPen(Qt.PenStyle.NoPen)
            star_fill = QColor("#FFFFFF") if dark_face else QColor("#F9E2AF")
            for ex in (left_x, right_x):
                painter.setBrush(QBrush(eye_color))
                painter.drawEllipse(QPointF(ex, eye_y), 6.5, 7.2)
                self._draw_vector_star(painter, ex, eye_y, 4.6, star_fill)
        elif state == PetState.ALERT:
            # 驚訝大圓眼 + 亮點
            painter.setPen(Qt.PenStyle.NoPen)
            for ex in (left_x, right_x):
                painter.setBrush(QBrush(eye_color))
                painter.drawEllipse(QPointF(ex, eye_y), 7.2, 7.8)
                painter.setBrush(QBrush(QColor("#FFFFFF")))
                painter.drawEllipse(QPointF(ex - 2.2, eye_y - 2.5), 2.5, 2.5)
                painter.drawEllipse(QPointF(ex + 2.0, eye_y + 2.2), 1.3, 1.3)
        elif state == PetState.THINKING:
            # 認真思索小眼神
            shift = math.sin(t * 0.25) * 3.0
            painter.setPen(Qt.PenStyle.NoPen)
            for ex in (left_x + shift, right_x + shift):
                painter.setBrush(QBrush(eye_color))
                painter.drawEllipse(QPointF(ex, eye_y - 1.5), 5.8, 5.2)
                painter.setBrush(QBrush(QColor("#FFFFFF")))
                painter.drawEllipse(QPointF(ex - 1.8, eye_y - 3.0), 2.0, 2.0)
        else:
            # 水汪汪雙層高光大眼（核心可愛靈魂！）
            painter.setPen(Qt.PenStyle.NoPen)
            for ex in (left_x, right_x):
                painter.setBrush(QBrush(eye_color))
                painter.drawEllipse(QPointF(ex, eye_y), 6.0, 7.0)
                # 大高光點 + 小水光點
                shine = QColor("#FFFFFF") if not dark_face else QColor(255, 255, 255, 235)
                painter.setBrush(QBrush(shine))
                painter.drawEllipse(QPointF(ex - 2.0, eye_y - 2.4), 2.3, 2.3)
                painter.drawEllipse(QPointF(ex + 1.8, eye_y + 2.1), 1.2, 1.2)

        # 兔兔粉紅小鼻頭
        if show_nose:
            painter.setBrush(QBrush(QColor("#F38BA8")))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(cx, cy + 4.5), 3.0, 2.2)

        # 小嘴巴（小雞已單獨繪製尖嘴）
        if not is_chick:
            painter.setPen(QPen(mouth_color, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if state == PetState.SLEEPING:
                # 熟睡吹小鼻涕泡
                bubble_r = 3.2 + math.sin(t * 0.14) * 1.4
                painter.setBrush(QBrush(QColor(137, 180, 250, 120)))
                painter.setPen(QPen(QColor("#89B4FA"), 1.2))
                painter.drawEllipse(QPointF(cx + 6, cy + 9), bubble_r, bubble_r)
            elif state == PetState.ALERT or dangling:
                painter.drawEllipse(QPointF(cx, cy + 10), 3.2, 3.8)
            elif state == PetState.EATING and (t % 6) < 3:
                painter.setBrush(QBrush(QColor("#F38BA8")))
                painter.drawEllipse(QPointF(cx, cy + 10), 4.0, 3.5)
            elif state == PetState.THINKING:
                painter.drawLine(QPointF(cx - 4, cy + 10), QPointF(cx + 4, cy + 10))
            else:
                # 軟萌小貓嘴 ω
                painter.drawArc(QRectF(cx - 7, cy + 6, 7, 6), 180 * 16, 180 * 16)
                painter.drawArc(QRectF(cx, cy + 6, 7, 6), 180 * 16, 180 * 16)

    def _draw_snack(self, painter: QPainter, cx: float, cy: float, t: float):
        """依型態繪製專屬小點心（小魚乾 / 紅蘿蔔 / 玉米粒 / 星星糖）"""
        bob = math.sin(t * 0.6) * 1.8
        sy = cy + bob
        if self.form == PetForm.ASSISTANT:
            # 粉嫩草莓馬卡龍
            painter.setBrush(QBrush(QColor("#F5C2E7")))
            painter.setPen(QPen(QColor("#E67E9E"), 1.3))
            painter.drawRoundedRect(QRectF(cx - 8, sy - 5, 16, 5), 2.5, 2.5)
            painter.drawRoundedRect(QRectF(cx - 8, sy + 1, 16, 5), 2.5, 2.5)
            painter.setBrush(QBrush(QColor("#FFF5FA")))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRect(QRectF(cx - 7.5, sy - 0.5, 15, 2.2))
        elif self.form == PetForm.CAT:
            # 小魚乾
            painter.setBrush(QBrush(QColor("#89DCEB")))
            painter.setPen(QPen(QColor("#74C7EC"), 1.4))
            painter.drawEllipse(QRectF(cx - 9, sy - 4, 15, 8))
            tail = QPolygonF(
                [
                    QPointF(cx + 5, sy),
                    QPointF(cx + 11, sy - 4),
                    QPointF(cx + 11, sy + 4),
                ]
            )
            painter.drawPolygon(tail)
        elif self.form == PetForm.BUNNY:
            # 紅蘿蔔
            painter.setBrush(QBrush(QColor("#FAB387")))
            painter.setPen(QPen(QColor("#FE640B"), 1.3))
            carrot = QPolygonF(
                [QPointF(cx - 8, sy - 4), QPointF(cx - 8, sy + 4), QPointF(cx + 9, sy)]
            )
            painter.drawPolygon(carrot)
            painter.setBrush(QBrush(QColor("#A6E3A1")))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QRectF(cx - 13, sy - 4, 6, 8))
        elif self.form == PetForm.CHICK:
            # 金黃玉米餅乾
            painter.setBrush(QBrush(QColor("#F9E2AF")))
            painter.setPen(QPen(QColor("#DF8E1D"), 1.5))
            painter.drawEllipse(QPointF(cx, sy), 6.5, 5.5)
        else:
            # 亮晶晶星星糖
            painter.setBrush(QBrush(QColor("#F9E2AF")))
            painter.setPen(QPen(QColor("#FAB387"), 1.3))
            star = QPolygonF(
                [
                    QPointF(cx, sy - 7),
                    QPointF(cx + 2.2, sy - 2.2),
                    QPointF(cx + 7, sy),
                    QPointF(cx + 2.2, sy + 2.2),
                    QPointF(cx, sy + 7),
                    QPointF(cx - 2.2, sy + 2.2),
                    QPointF(cx - 7, sy),
                    QPointF(cx - 2.2, sy - 2.2),
                ]
            )
            painter.drawPolygon(star)

    @staticmethod
    def _draw_vector_star(painter: QPainter, x: float, y: float, r: float, color: QColor):
        """純向量四角星光（不依賴系統字型，永遠清晰不缺字）"""
        painter.setBrush(QBrush(color))
        painter.setPen(Qt.PenStyle.NoPen)
        inner = r * 0.34
        star = QPolygonF(
            [
                QPointF(x, y - r),
                QPointF(x + inner, y - inner),
                QPointF(x + r, y),
                QPointF(x + inner, y + inner),
                QPointF(x, y + r),
                QPointF(x - inner, y + inner),
                QPointF(x - r, y),
                QPointF(x - inner, y - inner),
            ]
        )
        painter.drawPolygon(star)

    @staticmethod
    def _draw_vector_heart(painter: QPainter, x: float, y: float, size: float, color: QColor):
        """純向量粉嫩愛心"""
        path = QPainterPath()
        path.moveTo(x, y + size * 0.45)
        path.cubicTo(
            QPointF(x - size * 1.15, y - size * 0.15),
            QPointF(x - size * 0.65, y - size * 0.95),
            QPointF(x, y - size * 0.35),
        )
        path.cubicTo(
            QPointF(x + size * 0.65, y - size * 0.95),
            QPointF(x + size * 1.15, y - size * 0.15),
            QPointF(x, y + size * 0.45),
        )
        painter.setBrush(QBrush(color))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPath(path)

    @staticmethod
    def _draw_vector_note(painter: QPainter, x: float, y: float, color: QColor):
        """純向量八分音符"""
        painter.setBrush(QBrush(color))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(x, y), 3.6, 2.7)
        painter.setPen(QPen(color, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(x + 3.0, y), QPointF(x + 3.0, y - 10.5))
        painter.drawLine(QPointF(x + 3.0, y - 10.5), QPointF(x + 8.5, y - 8.0))

    def _draw_state_effects(
        self,
        painter: QPainter,
        cx: float,
        cy: float,
        state: PetState,
        accent: QColor,
        t: float,
    ):
        # 變身爆發向量星光特效
        if self._transform_fx_ttl > 0:
            progress = 1.0 - (self._transform_fx_ttl / 48.0)
            radius = 28.0 + progress * 34.0
            alpha = int(255 * (1.0 - progress))
            color = QColor(249, 226, 175, alpha)
            for i in range(6):
                ang = i * (math.pi / 3.0) + progress * 0.9
                px = cx + math.cos(ang) * radius
                py = cy + math.sin(ang) * radius * 0.85
                self._draw_vector_star(painter, px, py, 6.5 * (1.0 - progress * 0.3), color)

        if state == PetState.HAPPY:
            # 飄浮向量粉紅愛心
            for dx, phase, sz in ((-42, 0.0, 6.5), (42, 1.8, 6.0), (0, 3.4, 5.2)):
                rise = (t * 1.4 + phase * 10) % 28
                alpha = int(235 * (1.0 - rise / 28.0))
                self._draw_vector_heart(
                    painter,
                    cx + dx,
                    cy - 22 - rise,
                    sz,
                    QColor(243, 139, 168, max(25, alpha)),
                )

        elif state == PetState.PLAYING:
            # 飄浮向量音符
            for dx, phase in ((-46, 0.0), (42, 12.0)):
                rise = (t * 1.2 + phase) % 26
                alpha = int(240 * (1.0 - rise / 26.0))
                self._draw_vector_note(
                    painter,
                    cx + dx,
                    cy - 18 - rise,
                    QColor(249, 226, 175, max(25, alpha)),
                )

        elif state == PetState.SLEEPING:
            # 漸變飄升的 z Z Z（使用預快取字型）
            for i, ch in enumerate(("z", "Z", "Z")):
                cycle = (t * 0.6 + i * 9) % 27
                alpha = int(215 * (1.0 - cycle / 27.0))
                painter.setFont(self._font_zzz[i])
                painter.setPen(QColor(180, 190, 254, max(20, alpha)))
                painter.drawText(QPointF(cx + 36 + cycle * 0.5, cy - 22 - cycle * 0.9), ch)

        elif state == PetState.THINKING:
            # 頭頂旋轉三顆發光思考點
            painter.setPen(Qt.PenStyle.NoPen)
            for i in range(3):
                phase = t * 0.35 + i * 0.9
                dy = math.sin(phase) * 4.0
                alpha = int(150 + 100 * (0.5 + 0.5 * math.sin(phase)))
                painter.setBrush(QBrush(QColor(203, 166, 247, alpha)))
                painter.drawEllipse(QPointF(cx - 14 + i * 14, cy - 52 + dy), 4.0, 4.0)

        elif state == PetState.ALERT:
            # 右上方彈跳警報驚嘆號徽章 !
            hop = abs(math.sin(t * 0.5)) * 5.0
            bx, by = cx + 40, cy - 36 - hop
            painter.setBrush(QBrush(QColor("#F38BA8")))
            painter.setPen(QPen(QColor("#FFFFFF"), 1.6))
            painter.drawEllipse(QPointF(bx, by), 10, 10)
            painter.setPen(QColor("#11111B"))
            painter.setFont(self._font_alert)
            painter.drawText(QRectF(bx - 10, by - 10, 20, 20), Qt.AlignmentFlag.AlignCenter, "!")

        elif self.form == PetForm.GHOST:
            # 幽靈型態常駐微弱星塵粒子
            painter.setPen(Qt.PenStyle.NoPen)
            for dx, dy, phase in ((-48, -14, 0.0), (48, 4, 2.0), (-44, 18, 4.0)):
                alpha = int(80 + 110 * (0.5 + 0.5 * math.sin(t * 0.25 + phase)))
                painter.setBrush(QBrush(QColor(249, 226, 175, alpha)))
                painter.drawEllipse(QPointF(cx + dx, cy + dy), 2.4, 2.4)

    def _draw_speech_bubble(self, painter: QPainter, accent: QColor):
        bubble_rect = QRectF(8, 4, self.width() - 16, 32)
        painter.setBrush(QBrush(QColor(30, 30, 46, 240)))
        painter.setPen(QPen(accent, 1.6))
        painter.drawRoundedRect(bubble_rect, 12, 12)

        # 漫畫氣泡下方小尖角
        pointer = QPolygonF(
            [
                QPointF(self.width() / 2 - 5, 35),
                QPointF(self.width() / 2 + 5, 35),
                QPointF(self.width() / 2, 42),
            ]
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPolygon(pointer)

        painter.setPen(QColor("#CDD6F4"))
        painter.setFont(self._font_bubble)
        elided = painter.fontMetrics().elidedText(
            self._speech_text,
            Qt.TextElideMode.ElideRight,
            int(bubble_rect.width() - 18),
        )
        painter.drawText(bubble_rect, Qt.AlignmentFlag.AlignCenter, elided)
