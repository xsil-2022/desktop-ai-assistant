from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, ClassVar


class RiskLevel(Enum):
    LOW = "LOW"  # 查詢資料、開啟一般軟體：直接執行
    HIGH = "HIGH"  # 移動/刪除檔案、系統修改：強制觸發組員 A 確認視窗


@dataclass
class SkillResult:
    success: bool
    message: str
    data: dict[str, Any] = field(default_factory=dict)
    chart_path: str | None = None


class BaseSkill(ABC):
    name: str = ""
    description: str = ""
    parameters_schema: ClassVar[dict[str, Any]] = {}
    risk_level: RiskLevel = RiskLevel.LOW

    @property
    def is_undoable(self) -> bool:
        """自動判斷此技能是否實作了自訂 undo()，避免不可復原的工具卡住 Undo Stack"""
        return type(self).undo is not BaseSkill.undo

    def preview(self, params: dict[str, Any]) -> SkillResult | None:
        """選填：高風險技能可覆寫此方法進行 Dry-Run 預演，讓確認視窗顯示完整變更預覽"""
        return None

    @abstractmethod
    def execute(self, params: dict[str, Any]) -> SkillResult:
        """執行核心操作"""
        pass

    def undo(self) -> SkillResult:
        """覆寫此方法即可自動獲得雙堆疊復原能力"""
        return SkillResult(False, f"工具 {self.name} 不支援復原操作。")
