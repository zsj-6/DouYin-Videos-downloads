"""Create a Windows Desktop shortcut (.lnk) for the Video Extractor Desktop GUI."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
ICON_PATH = BASE_DIR / "static" / "app.ico"
TARGET_SCRIPT = BASE_DIR / "desktop_app.py"


def get_desktop_dir() -> Path:
    try:
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
            text=True,
            timeout=5,
        ).strip()
        if out:
            return Path(out)
    except Exception:
        pass
    return Path.home() / "Desktop"


def find_pythonw() -> str:
    candidates = [
        BASE_DIR / ".venv" / "Scripts" / "pythonw.exe",
        Path(sys.executable).with_name("pythonw.exe"),
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    which_pythonw = shutil.which("pythonw")
    if which_pythonw:
        return which_pythonw
    return sys.executable


def create_shortcut() -> Path:
    desktop_dir = get_desktop_dir()
    desktop_dir.mkdir(parents=True, exist_ok=True)
    shortcut_path = desktop_dir / "视频素材提取助手.lnk"
    pythonw = find_pythonw()

    ps_script = f"""
$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut('{str(shortcut_path).replace("'", "''")}')
$Shortcut.TargetPath = '{pythonw.replace("'", "''")}'
$Shortcut.Arguments = '"{str(TARGET_SCRIPT).replace("'", "''")}"'
$Shortcut.WorkingDirectory = '{str(BASE_DIR).replace("'", "''")}'
$Shortcut.IconLocation = '{str(ICON_PATH).replace("'", "''")}'
$Shortcut.Description = 'Vid2AI Desk · 视频素材提取与 AI 笔记工作台'
$Shortcut.Save()
"""
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
        check=True,
    )
    return shortcut_path


if __name__ == "__main__":
    out = create_shortcut()
    print(f"Shortcut created: {out}")
