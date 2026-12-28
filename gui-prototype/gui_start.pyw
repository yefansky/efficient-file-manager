"""Launch the source GUI without a persistent console window."""
from pathlib import Path
import ctypes
import os
import runpy
import traceback

from windows_identity import set_windows_app_identity


try:
    set_windows_app_identity()
    runpy.run_path(str(Path(__file__).with_name('app.py')), run_name='__main__')
except Exception:
    detail = traceback.format_exc()
    try:
        base = Path(os.environ['YAZI_GUI_BASE'])
        base.mkdir(parents=True, exist_ok=True)
        with (base / 'gui-startup-error.log').open('a', encoding='utf-8') as stream:
            stream.write(detail + '\n')
        message = f'无法启动高效文件管理器。\n详情已记录：{base / "gui-startup-error.log"}'
    except Exception:
        message = '无法启动高效文件管理器。\n' + detail[-1200:]
    ctypes.windll.user32.MessageBoxW(None, message, '高效文件管理器启动失败', 0x10)
