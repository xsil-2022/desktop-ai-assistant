import sys

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication

from agent.worker import AgentController
from analytics.daily_cron import DailyBriefingScheduler
from core.signals import SignalBridge
from ui.main_window import MainWindow
from ui.mascot import MascotWidget
from ui.pet_fsm import PetForm


def main():
    app = QApplication(sys.argv)
    # 關閉最後一個主視窗時不結束程式，讓桌面精靈與托盤常駐
    app.setQuitOnLastWindowClosed(False)

    signals = SignalBridge()
    mascot = MascotWidget(initial_form=PetForm.ASSISTANT)

    # 組員 C：每日定時股市技術分析、大數據新聞、Min-Heap 智慧排程與 09:00 行程詢問引擎
    daily_cron = DailyBriefingScheduler(
        signals=signals,
        run_hour=8,
        run_minute=30,
        checkin_hour=9,
        checkin_minute=0,
    )

    main_window = MainWindow(signals, mascot, daily_cron=daily_cron)
    main_window.setObjectName("MainWindow")

    # 組員 B：AI Agent 控制器
    agent_controller = AgentController(
        signals=signals,
        briefing_provider=daily_cron.build_briefing_payload,
    )

    # 右鍵桌面精靈快捷動作：非同步產出簡報與立即測試 09:00 早安行程詢問
    mascot.request_mock_briefing.connect(daily_cron.trigger_async)
    mascot.request_morning_checkin.connect(daily_cron.trigger_morning_checkin_async)

    # 程式結束前確保所有背景計時器與執行緒安全停止
    app.aboutToQuit.connect(daily_cron.stop)
    app.aboutToQuit.connect(agent_controller.shutdown)

    # 先立即顯示桌面小精靈，排程器與 Gemini SDK 在顯示後 300ms 靜默背景預熱（零卡頓瞬開！）
    mascot.show()
    mascot.say("嗨！點我可以打開主視窗聊天喔 ✨")

    QTimer.singleShot(300, daily_cron.start)
    QTimer.singleShot(350, agent_controller.prewarm_async)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
