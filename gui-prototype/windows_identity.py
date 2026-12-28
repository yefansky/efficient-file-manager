"""Windows process and window identity for the source-run file manager."""
import ctypes
from ctypes import HRESULT, POINTER, byref, c_void_p, wintypes
import os
from pathlib import Path
import sys
import uuid

APP_USER_MODEL_ID = 'PrivateBrain.EfficientFileManager'
APP_DISPLAY_NAME = '高效文件管理器'


def brand_icon_path():
    return Path(__file__).resolve().parent / 'assets' / 'app-v3.ico'


def set_windows_app_identity():
    """Give the source-run GUI its own Windows taskbar identity."""
    if os.name != 'nt':
        return False
    try:
        return ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID) == 0
    except (AttributeError, OSError):
        return False


class _GUID(ctypes.Structure):
    _fields_ = [('Data1', wintypes.DWORD), ('Data2', wintypes.WORD),
                ('Data3', wintypes.WORD), ('Data4', wintypes.BYTE * 8)]

    @classmethod
    def from_str(cls, text):
        value = cls()
        ctypes.memmove(byref(value), uuid.UUID(text).bytes_le, 16)
        return value


class _PROPERTYKEY(ctypes.Structure):
    _fields_ = [('fmtid', _GUID), ('pid', wintypes.DWORD)]


class _PROPVARIANT(ctypes.Structure):
    _fields_ = [('vt', wintypes.USHORT), ('reserved1', wintypes.USHORT),
                ('reserved2', wintypes.USHORT), ('reserved3', wintypes.USHORT),
                ('data', c_void_p), ('extra', c_void_p)]


_IID_IPropertyStore = _GUID.from_str('886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99')
_APPMODEL_FMTID = _GUID.from_str('9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3')
_VT_LPWSTR = 31
_GA_ROOT = 2
_WM_SETICON = 0x80
_ICON_SMALL = 0
_ICON_BIG = 1
_ICON_SMALL2 = 2
_IMAGE_ICON = 1
_LR_LOADFROMFILE = 0x10


def _toplevel_hwnd(root):
    user32 = ctypes.windll.user32
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    hwnd = root.winfo_id()
    parent = user32.GetParent(hwnd)
    return user32.GetAncestor(hwnd, _GA_ROOT) or parent or hwnd


def _property_store(hwnd):
    ole32 = ctypes.OleDLL('ole32')
    shell32 = ctypes.OleDLL('shell32')
    ole32.CoInitialize(None)
    shell32.SHGetPropertyStoreForWindow.argtypes = [wintypes.HWND, POINTER(_GUID), POINTER(c_void_p)]
    shell32.SHGetPropertyStoreForWindow.restype = HRESULT
    store = c_void_p()
    hr = shell32.SHGetPropertyStoreForWindow(hwnd, byref(_IID_IPropertyStore), byref(store))
    if hr or not store.value:
        return None
    return store


def _store_method(store, index, restype, *argtypes):
    vtbl = ctypes.cast(store, POINTER(c_void_p))[0]
    address = ctypes.cast(vtbl, POINTER(c_void_p))[index]
    return ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)(address)


def _set_store_string(store, pid, text):
    ole32 = ctypes.OleDLL('ole32')
    alloc = ctypes.windll.ole32.CoTaskMemAlloc
    alloc.restype = c_void_p
    ole32.PropVariantClear.argtypes = [POINTER(_PROPVARIANT)]
    key = _PROPERTYKEY(_APPMODEL_FMTID, pid)
    value = _PROPVARIANT()
    encoded = (text + '\0').encode('utf-16-le')
    pointer = alloc(len(encoded))
    if not pointer:
        return False
    ctypes.memmove(pointer, encoded, len(encoded))
    value.vt = _VT_LPWSTR
    value.data = pointer
    setter = _store_method(store, 6, HRESULT, POINTER(_PROPERTYKEY), POINTER(_PROPVARIANT))
    ok = setter(store, byref(key), byref(value)) == 0
    ole32.PropVariantClear(byref(value))
    return ok


def read_window_app_properties(hwnd):
    """Return AppUserModel relaunch properties for a native window handle."""
    if os.name != 'nt' or not hwnd:
        return {}
    store = _property_store(hwnd)
    if store is None:
        return {}
    ole32 = ctypes.OleDLL('ole32')
    ole32.PropVariantClear.argtypes = [POINTER(_PROPVARIANT)]
    getter = _store_method(store, 5, HRESULT, POINTER(_PROPERTYKEY), POINTER(_PROPVARIANT))
    release = _store_method(store, 2, wintypes.ULONG)
    names = {5: 'id', 2: 'command', 3: 'icon', 4: 'title'}
    result = {}
    try:
        for pid, name in names.items():
            key = _PROPERTYKEY(_APPMODEL_FMTID, pid)
            value = _PROPVARIANT()
            if getter(store, byref(key), byref(value)) == 0 and value.vt == _VT_LPWSTR and value.data:
                result[name] = ctypes.wstring_at(value.data)
            ole32.PropVariantClear(byref(value))
        return result
    finally:
        release(store)


def _apply_native_icons(hwnd, icon_path):
    user32 = ctypes.windll.user32
    user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                  ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageW.restype = wintypes.LPARAM
    small = user32.LoadImageW(None, str(icon_path), _IMAGE_ICON, 16, 16, _LR_LOADFROMFILE)
    big = user32.LoadImageW(None, str(icon_path), _IMAGE_ICON, 32, 32, _LR_LOADFROMFILE)
    if small:
        user32.SendMessageW(hwnd, _WM_SETICON, _ICON_SMALL, small)
        user32.SendMessageW(hwnd, _WM_SETICON, _ICON_SMALL2, small)
    if big:
        user32.SendMessageW(hwnd, _WM_SETICON, _ICON_BIG, big)
    return small, big


def apply_windows_window_identity(root, icon_path=None):
    """Bind the brand icon and AppUserModel relaunch properties to the Tk window."""
    if os.name != 'nt':
        return False
    icon_path = Path(icon_path) if icon_path is not None else brand_icon_path()
    if not icon_path.is_file():
        return False
    try:
        root.iconbitmap(default=str(icon_path))
        root.iconbitmap(str(icon_path))
    except Exception:
        pass
    try:
        hwnd = _toplevel_hwnd(root)
        handles = _apply_native_icons(hwnd, icon_path)
        root._brand_icon_handles = handles
        store = _property_store(hwnd)
        if store is None:
            return False
        try:
            return bind_relaunch(store, icon_path)
        finally:
            _store_method(store, 2, wintypes.ULONG)(store)
    except Exception:
        return False


def relaunch_properties(icon_path):
    gui = Path(__file__).resolve().parent
    exe = gui / '.windows' / 'EfficientFileManager.exe'
    if exe.is_file():
        return f'"{exe}"', f'{exe},0', f'@{exe},-101'
    pythonw = Path(sys.executable).with_name('pythonw.exe')
    launcher = gui / 'gui_start.pyw'
    return f'"{pythonw}" "{launcher}"', f'{icon_path},0', APP_DISPLAY_NAME


def bind_relaunch(store, icon_path):
    command, icon, title = relaunch_properties(icon_path)
    # Explorer reads the relaunch values when the window joins its taskbar group.
    for pid, value in ((2, command), (3, icon), (4, title), (5, APP_USER_MODEL_ID)):
        if not _set_store_string(store, pid, value):
            return False
    _store_method(store, 7, HRESULT)(store)
    return True
