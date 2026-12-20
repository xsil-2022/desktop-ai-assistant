import threading
from collections.abc import Callable, Iterable
from typing import Any

from core.base_skill import BaseSkill, SkillResult


class CommandInvoker:
    """命令模式執行器：使用執行緒安全的 Undo/Redo 雙堆疊管理可復原操作（支援檔案整理、自選股、行程；遵循 DIP 由外部注入持久化紀錄與工廠）"""

    def __init__(
        self,
        hydrated_commands: Iterable[tuple[BaseSkill, dict[str, Any]]] | None = None,
        skill_factory: Callable[[type[BaseSkill]], BaseSkill] | None = None,
    ):
        self._lock = threading.RLock()
        self._undo_stack: list[tuple[BaseSkill, dict[str, Any]]] = list(hydrated_commands or ())
        self._redo_stack: list[tuple[BaseSkill, dict[str, Any]]] = []
        self._skill_factory: Callable[[type[BaseSkill]], BaseSkill] = (
            skill_factory or self._default_factory
        )

    @staticmethod
    def _default_factory(skill_cls: type[BaseSkill]) -> BaseSkill:
        return skill_cls()

    def create_skill(self, skill_cls: type[BaseSkill]) -> BaseSkill:
        """透過注入的工廠建立技能實例，維持核心層與具體外掛實作解耦"""
        return self._skill_factory(skill_cls)

    def execute_instance(self, skill_instance: BaseSkill, params: dict[str, Any]) -> SkillResult:
        """執行指定的技能實例（供高風險工具沿用已通過 preview() 核准之同一個實例，消除 TOCTOU）"""
        with self._lock:
            safe_params = dict(params) if isinstance(params, dict) else {}
            result = skill_instance.execute(safe_params)
            if result.success and skill_instance.is_undoable:
                self._undo_stack.append((skill_instance, safe_params))
                self._redo_stack.clear()
            return result

    def push_executed(self, skill_instance: BaseSkill, params: dict[str, Any] | None = None):
        """將外部（如 GUI 分頁按鈕）已完成的可復原操作同步納入雙堆疊，避免聊天室 Undo 覆蓋 UI 修改"""
        with self._lock:
            if skill_instance.is_undoable:
                safe_params = dict(params) if isinstance(params, dict) else {}
                self._undo_stack.append((skill_instance, safe_params))
                self._redo_stack.clear()

    def execute_command(self, skill_cls: type[BaseSkill], params: dict[str, Any]) -> SkillResult:
        with self._lock:
            # 每次執行獨立實例化，保留該次操作的專屬復原快照
            skill_instance = self.create_skill(skill_cls)
            return self.execute_instance(skill_instance, params)

    def undo_last(self) -> SkillResult:
        with self._lock:
            if not self._undo_stack:
                return SkillResult(False, "目前沒有可復原的操作紀錄。")

            skill_instance, params = self._undo_stack.pop()
            result = skill_instance.undo()
            if result.success:
                self._redo_stack.append((skill_instance, params))
            else:
                # 復原失敗時退回堆疊，避免紀錄遺失
                self._undo_stack.append((skill_instance, params))
            return result

    def redo_last(self) -> SkillResult:
        with self._lock:
            if not self._redo_stack:
                return SkillResult(False, "目前沒有可重做的操作。")

            skill_instance, params = self._redo_stack.pop()
            result = skill_instance.execute(params)
            if result.success:
                self._undo_stack.append((skill_instance, params))
            else:
                # 重做失敗時退回堆疊，避免紀錄遺失
                self._redo_stack.append((skill_instance, params))
            return result

    @property
    def undo_count(self) -> int:
        with self._lock:
            return len(self._undo_stack)

    @property
    def redo_count(self) -> int:
        with self._lock:
            return len(self._redo_stack)
