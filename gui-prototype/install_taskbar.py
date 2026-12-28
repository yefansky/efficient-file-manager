"""Run with Python + pywin32 on Windows (SDK rc.exe and .NET Framework csc.exe).
Rebuild the branded launcher and refresh this user's existing shortcuts.
Does not add or remove taskbar pins.
"""
from pathlib import Path
import subprocess
import tempfile
import os
from windows_identity import APP_USER_MODEL_ID, APP_DISPLAY_NAME
from win32com.shell import shell, shellcon
from win32com.propsys import propsys, pscon
import pythoncom


gui = Path(__file__).resolve().parent
exe = gui / '.windows' / 'EfficientFileManager.exe'
name = APP_DISPLAY_NAME
appid = APP_USER_MODEL_ID


def build():
    sdk = Path(os.environ['ProgramFiles(x86)']) / 'Windows Kits/10/bin'
    rc = max(sdk.glob('10.*/x64/rc.exe'), key=lambda p: tuple(map(int, p.parents[1].name.split('.'))))
    csc = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    exe.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=gui) as td:
        work = Path(td)
        (work / 'brand.rc').write_text(
            '1 ICON "app-v3.ico"\nSTRINGTABLE\nBEGIN\n101 "高效文件管理器"\nEND\n', encoding='utf-16')
        (work / 'app-v3.ico').write_bytes((gui / 'assets/app-v3.ico').read_bytes())
        subprocess.run([rc, '/nologo', 'brand.rc'], cwd=work, check=True)
        out = work / exe.name
        subprocess.run([csc, '/nologo', '/target:winexe', '/win32res:brand.res',
                        '/out:' + str(out), gui / 'taskbar_launcher.cs'], cwd=work, check=True)
        subprocess.run([out], env=dict(os.environ, YAZI_GUI_CHECK_ONLY='1'), check=True, timeout=30)
        out.replace(exe)

def install_link(path):
    link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None,
                                     pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
    file = link.QueryInterface(pythoncom.IID_IPersistFile)
    props = link.QueryInterface(propsys.IID_IPropertyStore)
    exists = path.exists()
    if exists:
        file.Load(str(path), 2)  # STGM_READWRITE
        if props.GetValue(pscon.PKEY_AppUserModel_ID).GetValue() != appid:
            raise ValueError(f'Unrelated shortcut: {path}')
    link.SetPath(str(exe))
    link.SetArguments('')
    link.SetWorkingDirectory(str(gui))
    link.SetIconLocation(str(exe), 0)
    link.SetDescription(name)
    props.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType(appid))
    props.Commit()
    file.Save(str(path), True)
    import ctypes
    event = shellcon.SHCNE_UPDATEITEM if exists else shellcon.SHCNE_CREATE
    ctypes.windll.shell32.SHChangeNotify(event, shellcon.SHCNF_PATHW, str(path), None)


if __name__ == '__main__':
    build()
    programs = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_PROGRAMS, None, 0))
    install_link(programs / (name + '.lnk'))
    pinned = Path(os.environ['APPDATA']) / 'Microsoft/Internet Explorer/Quick Launch/User Pinned'
    for folder in ('TaskBar', 'ImplicitAppShortcuts'):
        for shortcut in (pinned / folder).rglob('*.lnk'):
            if shortcut.stem == name or shortcut.stem.startswith(name + ' ('):
                install_link(shortcut)
