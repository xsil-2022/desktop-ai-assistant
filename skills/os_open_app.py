import subprocess
import sys
import webbrowser
from typing import Any, ClassVar
from urllib.parse import urlparse

from core.base_skill import BaseSkill, RiskLevel, SkillResult


class OpenAppSkill(BaseSkill):
    name = "open_app"
    description = "開啟電腦上的指定應用程式（支援 notepad 記事本、calc 計算機、browser 瀏覽器）"
    risk_level = RiskLevel.LOW
    parameters_schema: ClassVar[dict[str, Any]] = {
        "app_name": "string: notepad | calc | browser",
        "url": "string (optional, 當 app_name 為 browser 時開啟的網址)",
    }

    APP_ALIASES: ClassVar[dict[str, str]] = {
        "notepad": "notepad",
        "記事本": "notepad",
        "文字編輯器": "notepad",
        "calc": "calc",
        "calculator": "calc",
        "計算機": "calc",
        "browser": "browser",
        "chrome": "browser",
        "edge": "browser",
        "瀏覽器": "browser",
        "網頁": "browser",
    }

    @staticmethod
    def _sanitize_url(raw_url: Any) -> str:
        url = str(raw_url or "").strip()
        if not url:
            return "https://finance.yahoo.com"
        parsed = urlparse(url)
        if not parsed.scheme:
            url = f"https://{url}"
            parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            raise ValueError(f"基於安全考量，僅允許開啟 http/https 網址：{url}")
        return url

    def execute(self, params: dict[str, Any]) -> SkillResult:
        raw_app = str(params.get("app_name") or "notepad").strip().lower()
        app = self.APP_ALIASES.get(raw_app, raw_app)

        try:
            if app == "browser":
                url = self._sanitize_url(params.get("url"))
                webbrowser.open(url)
                return SkillResult(True, f"已為您開啟瀏覽器並前往 {url}")

            if sys.platform == "win32":
                cmd_map = {"notepad": ["notepad.exe"], "calc": ["calc.exe"]}
            elif sys.platform == "darwin":  # macOS
                cmd_map = {
                    "notepad": ["open", "-a", "TextEdit"],
                    "calc": ["open", "-a", "Calculator"],
                }
            else:
                cmd_map = {"notepad": ["gedit"], "calc": ["gnome-calculator"]}

            cmd = cmd_map.get(app)
            if not cmd:
                return SkillResult(False, f"尚未支援開啟應用程式：{raw_app}")

            subprocess.Popen(cmd)
            return SkillResult(True, f"已成功啟動 {app}。")
        except Exception as exc:
            return SkillResult(False, f"啟動 {raw_app} 失敗：{exc}")
