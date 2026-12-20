from PyQt6.QtCore import QObject, pyqtSignal


class SignalBridge(QObject):
    # 注：PyQt6 6.12 QtCore.pyi 的 pyqtSignal.__init__ stub 漏標 arguments 預設值，故加註 ty ignore
    # A -> B：使用者發送對話指令
    user_sent_message = pyqtSignal(str)  # ty: ignore[missing-argument]
    # A -> B：使用者點擊「復原上一步」按鈕
    user_requested_undo = pyqtSignal()  # ty: ignore[missing-argument]
    # A -> B：使用者點擊「重做」按鈕
    user_requested_redo = pyqtSignal()  # ty: ignore[missing-argument]
    # A -> B：使用者在確認視窗按下「允許 (True)」或「拒絕 (False)」
    confirmation_responded = pyqtSignal(bool)  # ty: ignore[missing-argument]
    # A -> B：使用者透過 GUI 分頁手動修改行程或自選股時同步寫入 Undo Stack (類別, store, 修改前快照, 修改後快照)
    ui_mutation_recorded = pyqtSignal(str, object, object, object)  # ty: ignore[missing-argument]

    # B -> A：回傳對話訊息 (發送者名稱, 訊息內容)
    chat_reply = pyqtSignal(str, str)  # ty: ignore[missing-argument]
    # B / C -> A：切換精靈狀態 ("idle", "patrol", "sleeping", "happy", "playing", "eating", "thinking", "alert")
    pet_state_changed = pyqtSignal(str)  # ty: ignore[missing-argument]
    # B -> A：切換精靈外觀型態 ("assistant", "cat", "bunny", "chick", "ghost", "random")
    pet_form_changed = pyqtSignal(str)  # ty: ignore[missing-argument]
    # B -> A：高風險本機檔案操作確認請求
    request_confirmation = pyqtSignal(str)  # ty: ignore[missing-argument]

    # C -> A：每日定時股票與行程簡報完成
    daily_briefing_ready = pyqtSignal(dict)  # ty: ignore[missing-argument]
    # C -> A：6 頻道 Google News RSS 新聞抓取與摘要完成
    news_broadcast_ready = pyqtSignal(dict)  # ty: ignore[missing-argument]
    # C -> A：每天早上 09:00 定時詢問今日行程（含 Google 日曆自動同步結果）
    morning_schedule_checkin = pyqtSignal(dict)  # ty: ignore[missing-argument]
