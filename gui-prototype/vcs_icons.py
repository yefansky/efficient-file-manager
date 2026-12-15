"""Native TortoiseSVN action icons read from the installed client's resources.

Icons are fetched as PNG bytes through the Windows resource API and Pillow.
Missing client, missing resources or decode failures return an empty mapping
so the context menu can keep its built-in fallback icon.
"""
from __future__ import annotations

import io
import os
from pathlib import Path
import shutil
import struct
import threading

# Resource IDs from TortoiseSVN's TortoiseShell resource.h (IDI_* icons).
SVN_ACTION_ICON_RESOURCES = {
    'repostatus': 143,       # IDI_SHOWCHANGED
    'log': 136,              # IDI_LOG
    'diff': 135,             # IDI_DIFF
    'commit': 123,           # IDI_COMMIT
    'update': 122,           # IDI_UPDATE
    'cleanup': 126,          # IDI_CLEANUP
    'add': 124,              # IDI_ADD
    'revert': 125,           # IDI_REVERT
    'resolve': 127,          # IDI_RESOLVE
    'repobrowser': 5145,     # IDI_REPOBROWSE
    'switch': 128,           # IDI_SWITCH
    'merge': 129,            # IDI_MERGE
    'blame': 5146,           # IDI_BLAME
    'checkout': 121,         # IDI_CHECKOUT
    'conflicteditor': 140,   # IDI_CONFLICT
    'revisiongraph': 5151,   # IDI_REVISIONGRAPH
    'copy': 132,             # IDI_COPY
    'rename': 134,           # IDI_RENAME
    'remove': 133,           # IDI_DELETE
    'lock': 5152,            # IDI_LOCK
    'unlock': 5153,          # IDI_UNLOCK
    'properties': 5158,      # IDI_PROPERTIES
    'createpatch': 5150,     # IDI_CREATEPATCH
    'export': 131,           # IDI_EXPORT
    'relocate': 141,         # IDI_RELOCATE
}
SVN_MENU_ICON_RESOURCES = {
    '__file__': 5154,        # IDI_MENUFILE
    '__folder__': 5155,      # IDI_MENUFOLDER
}

_RT_ICON = 3
_RT_GROUP_ICON = 14
_LOAD_LIBRARY_AS_DATAFILE = 0x00000002
_ICON_SIZE = 16
_cache = {}
_cache_lock = threading.Lock()


def find_svn_icon_library(tortoise_executable=None):
    """Locate TortoiseSVN.dll (or the 32-bit build) for native menu icons."""
    candidates = []
    if tortoise_executable:
        executable = Path(tortoise_executable)
        candidates.extend((executable.with_name('TortoiseSVN.dll'),
                           executable.with_name('TortoiseSVN32.dll')))
    found = shutil.which('TortoiseProc.exe')
    if found:
        executable = Path(found)
        candidates.extend((executable.with_name('TortoiseSVN.dll'),
                           executable.with_name('TortoiseSVN32.dll')))
    for key in ('ProgramW6432', 'ProgramFiles', 'ProgramFiles(x86)'):
        base = os.environ.get(key)
        if base:
            folder = Path(base) / 'TortoiseSVN' / 'bin'
            candidates.extend((folder / 'TortoiseSVN.dll', folder / 'TortoiseSVN32.dll'))
    return next((path for path in candidates if path.is_file()), None)


def svn_native_icons(tortoise_executable=None):
    """Return command -> PNG bytes, plus '__file__'/'__folder__' menu icons."""
    if os.name != 'nt':
        return {}
    library = find_svn_icon_library(tortoise_executable)
    if library is None:
        return {}
    try:
        stat = library.stat()
        key = (str(library), stat.st_mtime_ns)
        with _cache_lock:
            cached = _cache.get(key)
        if cached is not None:
            return dict(cached)
        icons = _extract_icons(library)
        with _cache_lock:
            _cache[key] = icons
        return dict(icons)
    except (OSError, ValueError, ImportError, struct.error):
        return {}


def _extract_icons(library):
    import ctypes
    from ctypes import wintypes
    from PIL import Image

    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.LoadLibraryExW.argtypes = [wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD]
    kernel32.LoadLibraryExW.restype = wintypes.HMODULE
    kernel32.FreeLibrary.argtypes = [wintypes.HMODULE]
    kernel32.FreeLibrary.restype = wintypes.BOOL
    kernel32.FindResourceW.argtypes = [wintypes.HMODULE, wintypes.LPCWSTR, wintypes.LPCWSTR]
    kernel32.FindResourceW.restype = wintypes.HANDLE
    kernel32.SizeofResource.argtypes = [wintypes.HMODULE, wintypes.HANDLE]
    kernel32.SizeofResource.restype = wintypes.DWORD
    kernel32.LoadResource.argtypes = [wintypes.HMODULE, wintypes.HANDLE]
    kernel32.LoadResource.restype = wintypes.HANDLE
    kernel32.LockResource.argtypes = [wintypes.HANDLE]
    kernel32.LockResource.restype = ctypes.c_void_p

    def make_int_resource(value):
        return ctypes.cast(ctypes.c_void_p(value), wintypes.LPCWSTR)

    def resource_bytes(name_id, resource_type):
        handle = kernel32.FindResourceW(module, make_int_resource(name_id),
                                        make_int_resource(resource_type))
        if not handle:
            return None
        size = kernel32.SizeofResource(module, handle)
        loaded = kernel32.LoadResource(module, handle)
        pointer = kernel32.LockResource(loaded) if loaded else None
        return ctypes.string_at(pointer, size) if pointer and size else None

    def icon_png(resource_id):
        group = resource_bytes(resource_id, _RT_GROUP_ICON)
        if not group or len(group) < 6:
            return None
        reserved, kind, count = struct.unpack_from('<HHH', group, 0)
        if reserved or kind != 1 or not count or len(group) < 6 + count * 14:
            return None
        entries = []
        for index in range(count):
            width, height, colors, _reserved, planes, bits, size, icon_id = struct.unpack_from(
                '<BBBBHHIH', group, 6 + index * 14)
            entries.append((width or 256, height or 256, colors, planes, bits, icon_id))
        width, height, colors, planes, bits, icon_id = min(
            entries, key=lambda entry: abs(entry[0] - _ICON_SIZE) + abs(entry[1] - _ICON_SIZE))
        data = resource_bytes(icon_id, _RT_ICON)
        if not data:
            return None
        # Build a one-image ICO so Pillow decodes the 16 px DIB/PNG reliably.
        ico = (struct.pack('<HHH', 0, 1, 1)
               + struct.pack('<BBBBHHII', width % 256, height % 256, colors, 0,
                             planes, bits, len(data), 22)
               + data)
        with Image.open(io.BytesIO(ico)) as image:
            icon = image.convert('RGBA')
            if icon.size != (_ICON_SIZE, _ICON_SIZE):
                icon = icon.resize((_ICON_SIZE, _ICON_SIZE), Image.Resampling.LANCZOS)
            output = io.BytesIO()
            icon.save(output, format='PNG')
            return output.getvalue()

    module = kernel32.LoadLibraryExW(str(library), None, _LOAD_LIBRARY_AS_DATAFILE)
    if not module:
        raise OSError(ctypes.get_last_error(), 'LoadLibraryExW failed')
    try:
        icons = {}
        resources = dict(SVN_ACTION_ICON_RESOURCES)
        resources.update(SVN_MENU_ICON_RESOURCES)
        for command, resource_id in resources.items():
            try:
                png = icon_png(resource_id)
            except (OSError, ValueError, struct.error):
                png = None
            if png:
                icons[command] = png
        return icons
    finally:
        kernel32.FreeLibrary(module)
