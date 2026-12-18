import ctypes
import json
import os
import shutil
import stat
import sys
import threading
import uuid
from collections import defaultdict
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar

from core.base_skill import BaseSkill, RiskLevel, SkillResult


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", wintypes.BYTE * 8),
    ]


class OrganizeFilesSkill(BaseSkill):
    name = "organize_files"
    description = (
        "安全整理真實桌面或指定資料夾檔案：自動保留桌面捷徑與系統隱藏檔、"
        "支援依類型或月份分類、條件篩選、搬移前預覽，以及跨重啟完整復原"
    )
    risk_level = RiskLevel.HIGH
    parameters_schema: ClassVar[dict[str, Any]] = {
        "target_dir": "string (optional): 目標資料夾，預設為真實系統桌面 (desktop / downloads / documents / pictures 或完整路徑)",
        "mode": "string (optional): 'type' 依檔案類型分類（預設）或 'date' 依修改年月（YYYY-MM）歸檔",
        "categories": "list[string] (optional): 僅整理指定分類，例如 ['圖片素材']、['文件與簡報']",
        "extensions": "list[string] (optional): 僅整理指定副檔名，例如 ['.pdf', '.png']",
        "include_shortcuts": "bool (optional): 是否連同桌面捷徑 (.lnk/.url) 一併歸檔，預設 False（保留捷徑在桌面）",
    }

    DEFAULT_HISTORY_PATH = Path(__file__).resolve().parent.parent / "logs" / "organize_history.json"
    MAX_HISTORY_BATCHES = 20
    _history_lock = threading.RLock()

    # Windows Known Folder GUIDs（正確對應 OneDrive 重導向後的真實系統路徑）
    _KNOWN_FOLDER_GUIDS: ClassVar[dict[str, tuple[str, str]]] = {
        "desktop": ("{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}", "Desktop"),
        "downloads": ("{374DE290-123F-4565-9164-39C4925E467B}", "Downloads"),
        "documents": ("{FDD39AD0-238F-46AF-ADB4-6C85480369C7}", "Documents"),
        "pictures": ("{33E28130-4E1E-4676-835A-98395C3BC3BB}", "Pictures"),
    }

    _FOLDER_ALIASES: ClassVar[dict[str, str]] = {
        "": "desktop",
        "desktop": "desktop",
        "桌面": "desktop",
        "我的桌面": "desktop",
        "真實桌面": "desktop",
        "downloads": "downloads",
        "download": "downloads",
        "下載": "downloads",
        "下載資料夾": "downloads",
        "documents": "documents",
        "document": "documents",
        "文件": "documents",
        "我的文件": "documents",
        "pictures": "pictures",
        "picture": "pictures",
        "圖片": "pictures",
        "我的圖片": "pictures",
    }

    # O(1) 完整常見副檔名雜湊分類表
    EXT_CATEGORY_MAP: ClassVar[dict[str, str]] = {
        # 文件與簡報
        ".pdf": "文件與簡報",
        ".doc": "文件與簡報",
        ".docx": "文件與簡報",
        ".ppt": "文件與簡報",
        ".pptx": "文件與簡報",
        ".odt": "文件與簡報",
        ".rtf": "文件與簡報",
        ".pages": "文件與簡報",
        ".key": "文件與簡報",
        # 試算表與數據
        ".xls": "試算表與數據",
        ".xlsx": "試算表與數據",
        ".csv": "試算表與數據",
        ".tsv": "試算表與數據",
        ".parquet": "試算表與數據",
        ".numbers": "試算表與數據",
        # 文字與筆記
        ".txt": "文字與筆記",
        ".md": "文字與筆記",
        ".log": "文字與筆記",
        ".epub": "文字與筆記",
        # 圖片素材
        ".png": "圖片素材",
        ".jpg": "圖片素材",
        ".jpeg": "圖片素材",
        ".gif": "圖片素材",
        ".webp": "圖片素材",
        ".bmp": "圖片素材",
        ".svg": "圖片素材",
        ".ico": "圖片素材",
        ".heic": "圖片素材",
        ".tif": "圖片素材",
        ".tiff": "圖片素材",
        # 影音媒體
        ".mp4": "影音媒體",
        ".mkv": "影音媒體",
        ".mov": "影音媒體",
        ".avi": "影音媒體",
        ".wmv": "影音媒體",
        ".webm": "影音媒體",
        ".mp3": "影音媒體",
        ".wav": "影音媒體",
        ".flac": "影音媒體",
        ".m4a": "影音媒體",
        ".aac": "影音媒體",
        ".ogg": "影音媒體",
        # 壓縮檔
        ".zip": "壓縮檔",
        ".rar": "壓縮檔",
        ".7z": "壓縮檔",
        ".tar": "壓縮檔",
        ".gz": "壓縮檔",
        ".bz2": "壓縮檔",
        ".xz": "壓縮檔",
        ".iso": "壓縮檔",
        # 程式碼與設定
        ".py": "程式碼與設定",
        ".js": "程式碼與設定",
        ".ts": "程式碼與設定",
        ".jsx": "程式碼與設定",
        ".tsx": "程式碼與設定",
        ".html": "程式碼與設定",
        ".css": "程式碼與設定",
        ".scss": "程式碼與設定",
        ".json": "程式碼與設定",
        ".yaml": "程式碼與設定",
        ".yml": "程式碼與設定",
        ".xml": "程式碼與設定",
        ".toml": "程式碼與設定",
        ".ini": "程式碼與設定",
        ".sql": "程式碼與設定",
        ".java": "程式碼與設定",
        ".c": "程式碼與設定",
        ".cpp": "程式碼與設定",
        ".h": "程式碼與設定",
        ".cs": "程式碼與設定",
        ".go": "程式碼與設定",
        ".rs": "程式碼與設定",
        ".sh": "程式碼與設定",
        ".ps1": "程式碼與設定",
        ".bat": "程式碼與設定",
        ".ipynb": "程式碼與設定",
        # 安裝檔與執行檔
        ".exe": "安裝檔與執行檔",
        ".msi": "安裝檔與執行檔",
        ".apk": "安裝檔與執行檔",
        ".dmg": "安裝檔與執行檔",
        # 設計與創作
        ".psd": "設計與創作",
        ".ai": "設計與創作",
        ".fig": "設計與創作",
        ".xd": "設計與創作",
        ".sketch": "設計與創作",
        ".blend": "設計與創作",
        ".dwg": "設計與創作",
    }

    SHORTCUT_EXTENSIONS: ClassVar[set[str]] = {".lnk", ".url", ".webloc", ".desktop"}
    TEMP_EXTENSIONS: ClassVar[set[str]] = {
        ".tmp",
        ".temp",
        ".crdownload",
        ".part",
        ".download",
        ".bak",
        ".swp",
        ".lock",
    }
    SYSTEM_FILENAMES: ClassVar[set[str]] = {"desktop.ini", "thumbs.db", ".ds_store"}

    def __init__(self, history_path: Path | None = None):
        # 紀錄每次搬移的 (原路徑, 新路徑)，專供雙堆疊 undo() 與磁碟持久化使用
        self._moved_records: list[tuple[Path, Path]] = []
        self._created_dirs: list[Path] = []
        self._batch_id: str | None = None
        self._history_path: Path | None = history_path

    # ---------------- 系統路徑解析與安全防護 ----------------
    @classmethod
    def _get_windows_known_folder(cls, key: str) -> Path:
        guid_str, fallback_name = cls._KNOWN_FOLDER_GUIDS[key]
        if sys.platform == "win32":
            try:
                u = uuid.UUID(guid_str)
                guid = _GUID(
                    u.time_low,
                    u.time_mid,
                    u.time_hi_version,
                    (wintypes.BYTE * 8)(*u.bytes[8:]),
                )
                path_ptr = ctypes.c_void_p()
                shell32 = ctypes.windll.shell32
                ole32 = ctypes.windll.ole32
                ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
                hr = shell32.SHGetKnownFolderPath(
                    ctypes.byref(guid), 0, None, ctypes.byref(path_ptr)
                )
                if hr == 0 and path_ptr.value:
                    try:
                        resolved = ctypes.wstring_at(path_ptr.value)
                        if resolved:
                            return Path(resolved).resolve()
                    finally:
                        ole32.CoTaskMemFree(path_ptr)
            except Exception:
                pass
        return (Path.home() / fallback_name).resolve()

    @classmethod
    def resolve_target_dir(cls, raw_dir: Any) -> Path:
        text = str(raw_dir or "").strip()
        alias_key = cls._FOLDER_ALIASES.get(text.lower()) or cls._FOLDER_ALIASES.get(text)
        if alias_key:
            return cls._get_windows_known_folder(alias_key)
        return Path(os.path.expanduser(text)).resolve()

    @staticmethod
    def _is_protected_path(folder: Path) -> bool:
        """避免誤整理磁碟根目錄、系統關鍵目錄或本專案原始碼根目錄"""
        resolved = folder.resolve()
        if resolved == resolved.parent:
            return True

        lower_path = str(resolved).lower().rstrip("\\/")
        protected_prefixes = (
            "c:\\windows",
            "c:\\program files",
            "c:\\program files (x86)",
            "c:\\programdata",
            "/system",
            "/usr",
            "/etc",
            "/bin",
        )
        if lower_path in protected_prefixes or any(
            lower_path.startswith(p + "\\") for p in protected_prefixes if p.startswith("c:")
        ):
            return True

        # 保護本專案根目錄（含 main.py 與 core/、ui/）
        project_root = Path(__file__).resolve().parent.parent
        return resolved == project_root

    @classmethod
    def _is_hidden_or_system(cls, item: Path) -> bool:
        name_lower = item.name.lower()
        if name_lower.startswith(".") or name_lower in cls.SYSTEM_FILENAMES:
            return True
        if sys.platform == "win32":
            try:
                attrs = os.stat(item).st_file_attributes
                hidden_flag = getattr(stat, "FILE_ATTRIBUTE_HIDDEN", 0x2)
                system_flag = getattr(stat, "FILE_ATTRIBUTE_SYSTEM", 0x4)
                if attrs & (hidden_flag | system_flag):
                    return True
            except OSError:
                pass
        return False

    @classmethod
    def _is_temp_or_locked_name(cls, item: Path) -> bool:
        name_lower = item.name.lower()
        if name_lower.startswith("~$"):
            return True
        return item.suffix.lower() in cls.TEMP_EXTENSIONS

    @staticmethod
    def _resolve_unique_path(dest_path: Path, reserved: set[Path] | None = None) -> Path:
        """若目的地已有同名檔案或同批次衝突，自動加上編號避免覆蓋遺失原檔"""
        taken = reserved if reserved is not None else set()
        if not dest_path.exists() and dest_path not in taken:
            return dest_path

        stem = dest_path.stem
        suffix = dest_path.suffix
        parent = dest_path.parent
        counter = 1
        while True:
            candidate = parent / f"{stem} ({counter}){suffix}"
            if not candidate.exists() and candidate not in taken:
                return candidate
            counter += 1

    @staticmethod
    def _normalize_str_list(raw: Any) -> list[str]:
        if raw is None:
            return []
        if isinstance(raw, str):
            parts = [p.strip() for p in raw.replace("、", ",").replace("，", ",").split(",")]
            return [p for p in parts if p]
        if isinstance(raw, (list, tuple, set)):
            return [str(x).strip() for x in raw if str(x).strip()]
        return []

    def _determine_category(self, item: Path, mode: str, include_shortcuts: bool) -> str:
        ext = item.suffix.lower()
        if include_shortcuts and ext in self.SHORTCUT_EXTENSIONS:
            return "應用程式捷徑"
        if mode == "date":
            try:
                mtime = datetime.fromtimestamp(item.stat().st_mtime)
                return f"{mtime.year}-{mtime.month:02d}"
            except OSError:
                return "未知日期"
        return self.EXT_CATEGORY_MAP.get(ext, "其他檔案")

    # ---------------- Dry-Run 掃描與規劃 ----------------
    def _plan_moves(self, params: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
        """掃描目標資料夾並規劃搬移清單（不寫入磁碟），供 preview() 與 execute() 共用"""
        folder = self.resolve_target_dir(params.get("target_dir"))
        if self._is_protected_path(folder):
            return None, f"基於安全防護，禁止整理系統或專案根目錄：{folder}"
        if not folder.exists():
            return None, f"找不到目標資料夾：{folder}"
        if not folder.is_dir():
            return None, f"目標路徑不是資料夾：{folder}"

        mode = str(params.get("mode") or "type").strip().lower()
        if mode not in ("type", "date"):
            mode = "type"

        include_shortcuts = bool(params.get("include_shortcuts", False))
        ext_filters = {
            (e.lower() if e.startswith(".") else f".{e.lower()}")
            for e in self._normalize_str_list(params.get("extensions"))
        }
        cat_filters = [c.lower() for c in self._normalize_str_list(params.get("categories"))]

        planned: list[tuple[Path, str, Path]] = []  # (src, category, dest_path)
        reserved_dests: set[Path] = set()
        skipped_shortcuts = 0
        skipped_system = 0
        skipped_temp = 0
        skipped_filtered = 0

        try:
            entries = sorted(folder.iterdir(), key=lambda p: p.name.lower())
        except OSError as exc:
            return None, f"無法讀取資料夾 {folder}：{exc}"

        for item in entries:
            if item.is_symlink() or not item.is_file():
                continue
            if self._is_hidden_or_system(item):
                skipped_system += 1
                continue
            if self._is_temp_or_locked_name(item):
                skipped_temp += 1
                continue

            ext = item.suffix.lower()
            if ext in self.SHORTCUT_EXTENSIONS and not include_shortcuts:
                skipped_shortcuts += 1
                continue

            if ext_filters and ext not in ext_filters:
                skipped_filtered += 1
                continue

            category = self._determine_category(item, mode, include_shortcuts)
            if cat_filters and not any(cf in category.lower() for cf in cat_filters):
                skipped_filtered += 1
                continue

            dest_dir = folder / category
            dest_path = self._resolve_unique_path(dest_dir / item.name, reserved_dests)
            reserved_dests.add(dest_path)
            planned.append((item, category, dest_path))

        plan_info = {
            "folder": folder,
            "mode": mode,
            "include_shortcuts": include_shortcuts,
            "ext_filters": sorted(ext_filters),
            "cat_filters": cat_filters,
            "planned": planned,
            "skipped_shortcuts": skipped_shortcuts,
            "skipped_system": skipped_system,
            "skipped_temp": skipped_temp,
            "skipped_filtered": skipped_filtered,
        }
        return plan_info, None

    @staticmethod
    def _format_skip_summary(plan: dict[str, Any]) -> str:
        notes = []
        if plan["skipped_shortcuts"]:
            notes.append(f"{plan['skipped_shortcuts']} 個桌面捷徑")
        if plan["skipped_system"]:
            notes.append(f"{plan['skipped_system']} 個隱藏/系統檔")
        if plan["skipped_temp"]:
            notes.append(f"{plan['skipped_temp']} 個暫存/下載中檔案")
        return "、".join(notes)

    def preview(self, params: dict[str, Any]) -> SkillResult | None:
        """Dry-Run 搬移預覽：實際搬移前先顯示目標資料夾、分類筆數與檔名清單"""
        plan, err = self._plan_moves(params)
        if err is not None:
            return SkillResult(False, err)

        assert plan is not None
        planned = plan["planned"]
        skip_text = self._format_skip_summary(plan)

        if not planned:
            msg = f"資料夾 {plan['folder']} 目前沒有符合條件且需要整理的檔案。"
            if skip_text:
                msg += f"（已自動保留 {skip_text}）"
            return SkillResult(False, msg)

        grouped: dict[str, list[str]] = defaultdict(list)
        for src, category, _ in planned:
            grouped[category].append(src.name)

        mode_label = "依檔案類型分類" if plan["mode"] == "type" else "依修改年月 (YYYY-MM) 歸檔"
        lines = [
            f"📂 目標資料夾：{plan['folder']}",
            f"🧭 分類策略：{mode_label}",
        ]
        if plan["cat_filters"]:
            lines.append(f"🎯 限定分類：{', '.join(plan['cat_filters'])}")
        if plan["ext_filters"]:
            lines.append(f"🎯 限定副檔名：{', '.join(plan['ext_filters'])}")

        lines.append(f"\n📦 預計搬移共 {len(planned)} 個檔案：")
        for category, names in sorted(grouped.items(), key=lambda x: (-len(x[1]), x[0])):
            sample = "、".join(names[:4])
            if len(names) > 4:
                sample += f" … 等 {len(names)} 檔"
            lines.append(f"  • 【{category}】({len(names)} 檔)：{sample}")

        if skip_text:
            lines.append(f"\n🛡️ 已自動保護並略過：{skip_text}（資料夾亦不會被搬動）")
        else:
            lines.append("\n🛡️ 資料夾、捷徑與隱藏系統檔皆不會被誤動。")

        lines.append("↩️ 執行後隨時可按「復原」完整歸位（關閉程式重開後依然有效）。")
        return SkillResult(True, "\n".join(lines))

    # ---------------- 磁碟持久化 Undo 交易紀錄 ----------------
    @classmethod
    def _read_history_file(cls, history_path: Path) -> list[dict[str, Any]]:
        if not history_path.is_file():
            return []
        try:
            data = json.loads(history_path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    @classmethod
    def _write_history_file(cls, history_path: Path, entries: list[dict[str, Any]]):
        try:
            history_path.parent.mkdir(parents=True, exist_ok=True)
            trimmed = entries[-cls.MAX_HISTORY_BATCHES :]
            history_path.write_text(
                json.dumps(trimmed, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass

    def _persist_batch(self, params: dict[str, Any]):
        if self._history_path is None or not self._moved_records:
            return
        now = datetime.now()
        self._batch_id = f"{now.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        entry = {
            "batch_id": self._batch_id,
            "timestamp": f"{now.year}-{now.month:02d}-{now.day:02d} {now.hour:02d}:{now.minute:02d}:{now.second:02d}",
            "params": dict(params),
            "moved": [[str(src), str(dst)] for src, dst in self._moved_records],
            "created_dirs": [str(d) for d in self._created_dirs],
        }
        with self._history_lock:
            entries = self._read_history_file(self._history_path)
            entries.append(entry)
            self._write_history_file(self._history_path, entries)

    def _update_or_remove_persisted_batch(self):
        if self._history_path is None or not self._batch_id:
            return
        with self._history_lock:
            entries = self._read_history_file(self._history_path)
            updated: list[dict[str, Any]] = []
            for entry in entries:
                if entry.get("batch_id") != self._batch_id:
                    updated.append(entry)
                elif self._moved_records:
                    # 僅部分復原失敗時更新剩餘項目
                    new_entry = dict(entry)
                    new_entry["moved"] = [[str(s), str(d)] for s, d in self._moved_records]
                    new_entry["created_dirs"] = [str(d) for d in self._created_dirs]
                    updated.append(new_entry)
            self._write_history_file(self._history_path, updated)

    @classmethod
    def load_persisted_batches(
        cls, history_path: Path | None = None
    ) -> list[tuple["OrganizeFilesSkill", dict[str, Any]]]:
        """啟動時從磁碟還原先前整理批次，讓重開程式後仍可一鍵復原"""
        path = history_path or cls.DEFAULT_HISTORY_PATH
        with cls._history_lock:
            entries = cls._read_history_file(path)

        restored: list[tuple[OrganizeFilesSkill, dict[str, Any]]] = []
        for entry in entries:
            moved_pairs = [
                (Path(pair[0]), Path(pair[1]))
                for pair in entry.get("moved", [])
                if isinstance(pair, list) and len(pair) == 2
            ]
            # 僅載入磁碟上仍有檔案待還原的有效批次
            if not any(dst.exists() for _, dst in moved_pairs):
                continue
            skill = cls(history_path=path)
            skill._batch_id = str(entry.get("batch_id") or "")
            skill._moved_records = moved_pairs
            skill._created_dirs = [Path(d) for d in entry.get("created_dirs", [])]
            raw_params = entry.get("params")
            params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
            restored.append((skill, params))
        return restored

    # ---------------- 執行與復原 ----------------
    def execute(self, params: dict[str, Any]) -> SkillResult:
        plan, err = self._plan_moves(params)
        if err is not None:
            return SkillResult(False, err)

        assert plan is not None
        planned = plan["planned"]
        skip_text = self._format_skip_summary(plan)
        if not planned:
            msg = f"資料夾 {plan['folder']} 內沒有符合條件且需要整理的檔案。"
            if skip_text:
                msg += f"（已自動保留 {skip_text}）"
            return SkillResult(False, msg)

        self._moved_records.clear()
        self._created_dirs.clear()
        self._batch_id = None
        failed_files: list[str] = []
        moved_by_category: dict[str, int] = defaultdict(int)
        created_set: set[Path] = set()

        for src, category, planned_dest in planned:
            if not src.exists():
                continue
            dest_dir = planned_dest.parent
            existed_before = dest_dir.exists()
            try:
                if not existed_before:
                    dest_dir.mkdir(parents=True, exist_ok=True)
                    if dest_dir not in created_set:
                        self._created_dirs.append(dest_dir)
                        created_set.add(dest_dir)
                final_dest = self._resolve_unique_path(dest_dir / src.name)
                shutil.move(str(src), str(final_dest))
                self._moved_records.append((src, final_dest))
                moved_by_category[category] += 1
            except OSError as exc:
                failed_files.append(f"{src.name} ({exc})")

        # 清理此次新建但因搬移失敗而殘留的空資料夾
        kept_dirs: list[Path] = []
        for d in self._created_dirs:
            try:
                if d.exists() and not any(d.iterdir()):
                    d.rmdir()
                    continue
            except OSError:
                pass
            kept_dirs.append(d)
        self._created_dirs = kept_dirs

        if not self._moved_records:
            if failed_files:
                return SkillResult(False, f"檔案搬移失敗：{', '.join(failed_files)}")
            return SkillResult(False, f"資料夾 {plan['folder'].name} 內沒有成功搬移的檔案。")

        # 將成功搬移批次持久化寫入磁碟
        self._persist_batch(params)

        cat_summary = "、".join(
            [
                f"【{cat}】{cnt} 檔"
                for cat, cnt in sorted(moved_by_category.items(), key=lambda x: (-x[1], x[0]))
            ]
        )
        lines = [
            f"已將 {plan['folder']} 內 **{len(self._moved_records)} 個檔案**分類完成：",
            f"• 歸類明細：{cat_summary}",
        ]
        if skip_text:
            lines.append(f"• 已自動保護略過：{skip_text}")
        if failed_files:
            lines.append(f"• 無法搬移（可能使用中）：{', '.join(failed_files)}")
        lines.append("（隨時可按「復原」完整歸位，重開程式亦保留復原紀錄）")
        return SkillResult(True, "\n".join(lines))

    def undo(self) -> SkillResult:
        if not self._moved_records:
            return SkillResult(False, "沒有可還原的檔案搬移紀錄。")

        restored = 0
        failed_files: list[str] = []
        remaining_records: list[tuple[Path, Path]] = []

        for src, dst in reversed(self._moved_records):
            if not dst.exists():
                continue
            target_src = self._resolve_unique_path(src)
            try:
                target_src.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dst), str(target_src))
                restored += 1
            except OSError as exc:
                failed_files.append(f"{dst.name} ({exc})")
                remaining_records.append((src, dst))

        # 清理空出來的分類子資料夾
        for d in reversed(self._created_dirs):
            try:
                if d.exists() and not any(d.iterdir()):
                    d.rmdir()
            except OSError:
                pass

        self._moved_records = list(reversed(remaining_records))
        if not remaining_records:
            self._created_dirs.clear()

        self._update_or_remove_persisted_batch()

        if restored == 0 and failed_files:
            return SkillResult(False, f"復原失敗：{', '.join(failed_files)}")
        if restored == 0:
            return SkillResult(False, "找不到可還原的搬移後檔案（可能已被手動移走或刪除）。")

        msg = f"已將 **{restored} 個檔案**完整復原回原本的位置！"
        if failed_files:
            msg += f"\n另有 {len(failed_files)} 個檔案無法復原：{', '.join(failed_files)}"
        return SkillResult(True, msg)
