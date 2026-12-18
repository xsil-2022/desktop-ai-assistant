import random
from enum import Enum


class PetForm(Enum):
    """桌面精靈可切換外觀型態"""

    CAT = "cat"  # 🐱 機甲小貓
    BUNNY = "bunny"  # 🐰 垂耳兔兔
    CHICK = "chick"  # 🐥 奶油小雞
    GHOST = "ghost"  # 👻 星空幽靈
    ASSISTANT = "assistant"  # 👩‍💼 漂亮小助理


class PetState(Enum):
    IDLE = "idle"  # 待機呼吸
    PATROL = "patrol"  # 沿工作列左右巡邏
    SLEEPING = "sleeping"  # 閒置打瞌睡
    HAPPY = "happy"  # 開心撒嬌 / 慶祝
    PLAYING = "playing"  # 哼歌搖擺 / 賣萌玩耍
    EATING = "eating"  # 吃專屬點心充能
    THINKING = "thinking"  # AI 運算中（中斷狀態）
    ALERT = "alert"  # 高風險確認 / 簡報通知（中斷狀態）


class PetFSM:
    """桌面精靈有限狀態機 + 馬可夫鏈隨機行為控制器"""

    AUTONOMOUS_STATES = (
        PetState.IDLE,
        PetState.PATROL,
        PetState.SLEEPING,
        PetState.HAPPY,
        PetState.PLAYING,
        PetState.EATING,
    )

    def __init__(self):
        self.current_state: PetState = PetState.IDLE

        # 馬可夫鏈狀態轉移機率矩陣（僅用於自主行為狀態，每列總和皆為 1.0）
        self.transition_matrix: dict[PetState, dict[PetState, float]] = {
            PetState.IDLE: {
                PetState.IDLE: 0.35,
                PetState.PATROL: 0.25,
                PetState.PLAYING: 0.15,
                PetState.EATING: 0.10,
                PetState.HAPPY: 0.05,
                PetState.SLEEPING: 0.10,
            },
            PetState.PATROL: {
                PetState.PATROL: 0.40,
                PetState.IDLE: 0.30,
                PetState.PLAYING: 0.15,
                PetState.EATING: 0.10,
                PetState.SLEEPING: 0.05,
            },
            PetState.SLEEPING: {
                PetState.SLEEPING: 0.65,
                PetState.IDLE: 0.25,
                PetState.EATING: 0.10,
                PetState.PATROL: 0.00,
            },
            PetState.HAPPY: {
                PetState.IDLE: 0.45,
                PetState.PLAYING: 0.30,
                PetState.PATROL: 0.15,
                PetState.HAPPY: 0.10,
            },
            PetState.PLAYING: {
                PetState.IDLE: 0.35,
                PetState.PATROL: 0.25,
                PetState.HAPPY: 0.15,
                PetState.EATING: 0.15,
                PetState.PLAYING: 0.10,
            },
            PetState.EATING: {
                PetState.HAPPY: 0.40,
                PetState.IDLE: 0.35,
                PetState.SLEEPING: 0.15,
                PetState.EATING: 0.10,
            },
        }

    def is_autonomous(self) -> bool:
        """判斷目前是否處於可自由隨機切換的狀態"""
        return self.current_state in self.AUTONOMOUS_STATES

    def step_markov(self) -> PetState:
        """依據轉移機率矩陣抽樣下一個自主狀態，時間複雜度 O(S)"""
        if not self.is_autonomous():
            return self.current_state

        probs = self.transition_matrix[self.current_state]
        rand_val = random.random()
        cumulative = 0.0
        for next_state, weight in probs.items():
            if weight <= 0:
                continue
            cumulative += weight
            if rand_val <= cumulative:
                self.current_state = next_state
                return self.current_state

        return self.current_state

    def trigger_interrupt(self, new_state: PetState) -> PetState:
        """外部事件強制切換狀態（點擊喚醒、摸摸頭、餵食、AI 思考、警報推播）"""
        self.current_state = new_state
        return self.current_state
