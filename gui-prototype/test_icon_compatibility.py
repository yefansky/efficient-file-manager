"""Validate the ICO with Windows' native icon loader, not just Pillow."""
import ctypes
import os
import struct
import unittest
from pathlib import Path

from PIL import Image


@unittest.skipUnless(os.name == 'nt', 'Windows icon loader required')
class IconCompatibilityTests(unittest.TestCase):
    def test_dib_small_frames_and_native_load(self):
        path = Path(__file__).parent / 'assets' / 'app-v3.ico'
        data = path.read_bytes()
        self.assertEqual(struct.unpack_from('<HHH', data), (0, 1, 7))
        for i in range(7):
            w, h, _, _, planes, bits, length, offset = struct.unpack_from('<BBBBHHII', data, 6 + 16*i)
            size = w or 256
            self.assertEqual(h or 256, size)
            self.assertEqual((planes, bits), (1, 32))
            self.assertLessEqual(offset + length, len(data))
            if size == 256:
                self.assertEqual(data[offset:offset+8], b'\x89PNG\r\n\x1a\n')
            else:
                header, width, height = struct.unpack_from('<Iii', data, offset)
                self.assertEqual((header, width, height), (40, size, size*2))
                self.assertGreaterEqual(length, 40 + size*size*4 + ((size+31)//32)*4*size)
        user = ctypes.windll.user32
        user.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint,
                                    ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        user.LoadImageW.restype = ctypes.c_void_p
        user.DestroyIcon.argtypes = [ctypes.c_void_p]
        for size in (16, 24, 32, 48, 64, 128, 256):
            handle = user.LoadImageW(None, str(path), 1, size, size, 0x10)
            self.assertTrue(handle, f'Windows 无法加载 {size}px 图标')
            user.DestroyIcon(handle)
        with Image.open(path) as icon:
            for size in (16, 32, 256):
                self.assertEqual(icon.ico.getimage((size,size)).convert('RGBA').getchannel('A').getextrema(), (0,255))


if __name__ == '__main__': unittest.main(verbosity=2)
