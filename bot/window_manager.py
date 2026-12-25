import ctypes
import threading
from ctypes import wintypes
from typing import List, Optional, Tuple
import numpy as np
import win32gui
import mss

_user32 = ctypes.windll.user32
_gdi32 = ctypes.windll.gdi32
_PW_CLIENTONLY = 0x1
_PW_RENDERFULLCONTENT = 0x2  # needed for DirectX / hardware-rendered windows
_SRCCOPY = 0x00CC0020
_DIB_RGB_COLORS = 0

_gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
_gdi32.CreateCompatibleDC.restype = wintypes.HDC
_gdi32.SelectObject.restype = wintypes.HGDIOBJ
_user32.GetDC.restype = wintypes.HDC
# Explicit argtypes: handles are 64-bit and overflow ctypes' default int.
_user32.GetDC.argtypes = [wintypes.HWND]
_user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
_user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
_gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
_gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
_gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
_gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
_gdi32.DeleteDC.argtypes = [wintypes.HDC]
_gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
                             ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]

class WindowManager:
    def __init__(self):
        self._hwnd: Optional[int] = None
        self._local = threading.local()
        # Background mode: read the game window's own pixels (PrintWindow)
        # instead of the screen, so it still works when other windows cover
        # the game. Doesn't work while the game is minimized.
        self.background_capture = False

    def list_windows(self) -> List[Tuple[int, str]]:
        windows = []

        def _cb(hwnd, _):
            if win32gui.IsWindowVisible(hwnd):
                title = win32gui.GetWindowText(hwnd)
                if title.strip():
                    windows.append((hwnd, title))

        win32gui.EnumWindows(_cb, None)
        return windows

    def set_target(self, hwnd: int):
        self._hwnd = hwnd

    def get_target(self) -> Optional[int]:
        return self._hwnd

    def is_valid(self) -> bool:
        if not self._hwnd:
            return False
        return bool(win32gui.IsWindow(self._hwnd) and win32gui.IsWindowVisible(self._hwnd))

    def get_client_rect_screen(self) -> Optional[Tuple[int, int, int, int]]:
        """Return (left, top, right, bottom) of client area in screen coords."""
        if not self._hwnd:
            return None
        try:
            rect = win32gui.GetClientRect(self._hwnd)
            tl = win32gui.ClientToScreen(self._hwnd, (rect[0], rect[1]))
            br = win32gui.ClientToScreen(self._hwnd, (rect[2], rect[3]))
            return (tl[0], tl[1], br[0], br[1])
        except Exception:
            return None

    def _sct(self) -> mss.mss:
        """One mss instance per thread, reused across calls - creating a new one
        per capture involves real setup/teardown cost (GDI/DXGI resources) that
        varies a lot by hardware/driver, and was previously paid on every single
        capture (multiple times per attack-loop tick), which is enough to visibly
        stall attack timing on slower or differently-driver'd machines."""
        sct = getattr(self._local, "sct", None)
        if sct is None:
            sct = mss.mss()
            self._local.sct = sct
        return sct

    def is_minimized(self) -> bool:
        try:
            return bool(self._hwnd and win32gui.IsIconic(self._hwnd))
        except Exception:
            return False

    def _print_window(self, x: int, y: int, w: int, h: int) -> Optional[np.ndarray]:
        """Copy the client area via PrintWindow and return the requested
        region as BGRA, or None if it failed / came back all black."""
        hwnd = self._hwnd
        if not hwnd or win32gui.IsIconic(hwnd):
            return None
        try:
            _, _, cw, ch = win32gui.GetClientRect(hwnd)
        except Exception:
            return None
        if cw <= 0 or ch <= 0:
            return None
        hdc = _user32.GetDC(hwnd)
        if not hdc:
            return None
        mdc = _gdi32.CreateCompatibleDC(hdc)
        bmp = _gdi32.CreateCompatibleBitmap(hdc, cw, ch)
        old = _gdi32.SelectObject(mdc, bmp)
        try:
            ok = _user32.PrintWindow(hwnd, mdc, _PW_CLIENTONLY | _PW_RENDERFULLCONTENT)
            if not ok:
                return None
            bi = _BITMAPINFOHEADER()
            bi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
            bi.biWidth = cw
            bi.biHeight = -ch  # top-down
            bi.biPlanes = 1
            bi.biBitCount = 32
            buf = np.empty((ch, cw, 4), dtype=np.uint8)
            got = _gdi32.GetDIBits(mdc, bmp, 0, ch, buf.ctypes.data_as(ctypes.c_void_p),
                                   ctypes.byref(bi), _DIB_RGB_COLORS)
            if got != ch:
                return None
        finally:
            _gdi32.SelectObject(mdc, old)
            _gdi32.DeleteObject(bmp)
            _gdi32.DeleteDC(mdc)
            _user32.ReleaseDC(hwnd, hdc)
        x0, y0 = max(0, x), max(0, y)
        out = buf[y0:y0 + max(1, h), x0:x0 + max(1, w)]
        if out.size == 0 or not out[:, :, :3].any():
            return None
        return np.ascontiguousarray(out)

    def capture_region(self, x: int, y: int, w: int, h: int) -> Optional[np.ndarray]:
        """Capture a region relative to the game window client area. Returns BGRA array."""
        if self.background_capture:
            try:
                img = self._print_window(x, y, w, h)
            except Exception:
                img = None
            if img is not None:
                return img
            # Fall through to a normal screen grab if PrintWindow gave nothing.
        rect = self.get_client_rect_screen()
        if rect is None:
            return None

        abs_x = rect[0] + x
        abs_y = rect[1] + y

        try:
            sct = self._sct()
            mon = {"left": abs_x, "top": abs_y, "width": max(1, w), "height": max(1, h)}
            shot = sct.grab(mon)
            return np.array(shot)
        except Exception:
            # The cached instance may have gone stale (e.g. display config changed) -
            # drop it so the next call on this thread creates a fresh one.
            self._local.sct = None
            return None
