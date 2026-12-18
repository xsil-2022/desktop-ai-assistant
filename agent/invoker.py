import threading
from pathlib import Path
from typing import Any

from core.base_skill import BaseSkill, SkillResult
from skills.os_organize_files import OrganizeFilesSkill


class CommandInvoker:
    """命令模式執行器：使用執行緒安全的 Undo/Redo 雙堆疊管理可復原的電腦操作（支援跨重啟持久化）"""

    def __init__(
        self,
        persist_history: bool = False,
        history_path: Path | None = None,
    ):
        self._lock = threading.RLock()
        self._undo_stack: list[tuple[BaseSkill, dict[str, Any]]] = []
        self._redo_stack: list[tuple[BaseSkill, dict[str, Any]]] = []
        self._history_path: Path | None = (
            history_path
            if history_path is not None
            else (OrganizeFilesSkill.DEFAULT_HISTORY_PATH if persist_history else None)
        )
        if persist_history and self._history_path is not None:
            self._hydrate_persisted_undo()

    def _hydrate_persisted_undo(self):
        """從磁碟載入尚未復原的檔案整理紀錄，重開程式後依然可復原"""
        with self._lock:
            for skill_instance, params in OrganizeFilesSkill.load_persisted_batches(
                self._history_path
            ):
                self._undo_stack.append((skill_instance, params))

    def _instantiate_skill(self, skill_cls: type[BaseSkill]) -> BaseSkill:
        if issubclass(skill_cls, OrganizeFilesSkill):
            return skill_cls(history_path=self._history_path)
        return skill_cls()

    def execute_command(self, skill_cls: type[BaseSkill], params: dict[str, Any]) -> SkillResult:
        with self._lock:
            # 每次執行獨立實例化，保留該次操作的專屬復原快照
            skill_instance = self._instantiate_skill(skill_cls)
            safe_params = dict(params) if isinstance(params, dict) else {}
            result = skill_instance.execute(safe_params)
            # 僅將支援 undo() 的操作推入雙堆疊，避免像 open_app 等不可復原工具卡住復原堆疊
            if result.success and skill_instance.is_undoable:
                self._undo_stack.append((skill_instance, safe_params))
                self._redo_stack.clear()
            return result

    def undo_last(self) -> SkillResult:
        with self._lock:
            if not self._undo_stack:
                return SkillResult(False, "目前沒有可復原的電腦操作紀錄。")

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
