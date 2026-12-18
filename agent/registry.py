import importlib
import inspect
import logging
import pkgutil

from core.base_skill import BaseSkill

logger = logging.getLogger(__name__)


class SkillRegistry:
    """自動掃描 skills/ 目錄並註冊所有 BaseSkill 子類別"""

    def __init__(self, package_name: str = "skills"):
        self._skills: dict[str, type[BaseSkill]] = {}
        self.load_errors: dict[str, str] = {}
        self.package_name = package_name

    def discover(self):
        self._skills.clear()
        self.load_errors.clear()
        try:
            package = importlib.import_module(self.package_name)
        except ModuleNotFoundError as exc:
            self.load_errors[self.package_name] = str(exc)
            logger.warning("找不到技能套件目錄 %s：%s", self.package_name, exc)
            return

        for _, module_name, is_pkg in pkgutil.iter_modules(package.__path__):
            if is_pkg or module_name.startswith("_"):
                continue
            full_name = f"{self.package_name}.{module_name}"
            try:
                module = importlib.import_module(full_name)
            except Exception as exc:
                # 單一外掛載入失敗時不中斷其他正常技能的自動註冊
                self.load_errors[full_name] = str(exc)
                logger.warning("載入技能模組 %s 失敗：%s", full_name, exc)
                continue

            for _, obj in inspect.getmembers(module, inspect.isclass):
                if (
                    issubclass(obj, BaseSkill)
                    and obj is not BaseSkill
                    and not inspect.isabstract(obj)
                    and getattr(obj, "name", "")
                ):
                    self._skills[obj.name] = obj

    def get(self, name: str) -> type[BaseSkill] | None:
        return self._skills.get(name)

    def list_names(self) -> list[str]:
        return list(self._skills.keys())

    def list_schemas(self) -> list[dict]:
        """輸出給 LLM 閱讀的工具說明書清單"""
        schemas = []
        for skill_cls in self._skills.values():
            schemas.append(
                {
                    "name": skill_cls.name,
                    "description": skill_cls.description,
                    "risk_level": skill_cls.risk_level.value,
                    "parameters": skill_cls.parameters_schema,
                }
            )
        return schemas
