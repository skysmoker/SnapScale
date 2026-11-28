from __future__ import annotations

import sys
import winreg
from pathlib import Path

APP_REG_NAME = "SnapScale"
RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"


def get_launch_command() -> str:
    """Возвращает команду для запуска SnapScale из .exe или из скрипта."""
    if getattr(sys, "frozen", False):
        exe_path = Path(sys.executable).resolve()
        return f'"{exe_path}"'

    project_root = Path(__file__).resolve().parent.parent
    main_script = project_root / "main.py"
    python_exe = Path(sys.executable).resolve()
    pythonw_exe = python_exe.with_name("pythonw.exe")
    runner = pythonw_exe if pythonw_exe.exists() else python_exe
    return f'"{runner}" "{main_script}"'


def is_autostart_enabled() -> bool:
    """Проверяет, добавлен ли SnapScale в автозагрузку текущего пользователя."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, APP_REG_NAME)
            return bool(str(value).strip())
    except FileNotFoundError:
        return False
    except OSError:
        return False


def set_autostart_enabled(enabled: bool) -> bool:
    """Включает или отключает автозапуск SnapScale."""
    try:
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER,
            RUN_KEY_PATH,
            0,
            winreg.KEY_SET_VALUE | winreg.KEY_READ,
        ) as key:
            if enabled:
                winreg.SetValueEx(key, APP_REG_NAME, 0, winreg.REG_SZ, get_launch_command())
            else:
                try:
                    winreg.DeleteValue(key, APP_REG_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False
