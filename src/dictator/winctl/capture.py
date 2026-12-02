"""Window screenshots without third-party imaging: PrintWindow(PW_RENDERFULLCONTENT) -> BGRA -> PNG (zlib)."""
from __future__ import annotations

import struct
import zlib


def png_bytes(width: int, height: int, bgra: bytes) -> bytes:
    """Encode top-down BGRA pixels as an RGB PNG."""
    if len(bgra) < width * height * 4:
        raise ValueError("pixel buffer too small")
    rows = []
    stride = width * 4
    for y in range(height):
        row = bgra[y * stride:(y + 1) * stride]
        rgb = bytearray(width * 3)
        rgb[0::3] = row[2::4]
        rgb[1::3] = row[1::4]
        rgb[2::3] = row[0::4]
        rows.append(b"\x00" + bytes(rgb))
    raw = b"".join(rows)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")


def capture_window(hwnd: int) -> tuple[int, int, bytes]:
    """(width, height, png). Works for windows behind others; minimized windows must be restored first."""
    import ctypes
    from ctypes import wintypes

    import win32con  # type: ignore[import-not-found]
    import win32gui  # type: ignore[import-not-found]
    import win32ui  # type: ignore[import-not-found]

    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    width, height = right - left, bottom - top
    if width <= 0 or height <= 0:
        raise ValueError("the window has no size (is it minimized?)")
    hwnd_dc = win32gui.GetWindowDC(hwnd)
    src = win32ui.CreateDCFromHandle(hwnd_dc)
    mem = src.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(src, width, height)
    mem.SelectObject(bmp)
    try:
        ok = ctypes.windll.user32.PrintWindow(wintypes.HWND(hwnd), wintypes.HDC(mem.GetSafeHdc()), 2)
        if not ok:
            mem.BitBlt((0, 0), (width, height), src, (0, 0), win32con.SRCCOPY)

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                        ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                        ("biClrImportant", wintypes.DWORD)]

        info = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(width * height * 4)
        lines = ctypes.windll.gdi32.GetDIBits(wintypes.HDC(mem.GetSafeHdc()), wintypes.HBITMAP(bmp.GetHandle()), 0,
                                              height, buf, ctypes.byref(info), 0)
        if lines != height:
            raise OSError("GetDIBits failed")
        return width, height, png_bytes(width, height, buf.raw)
    finally:
        win32gui.DeleteObject(bmp.GetHandle())
        mem.DeleteDC()
        src.DeleteDC()
        win32gui.ReleaseDC(hwnd, hwnd_dc)
