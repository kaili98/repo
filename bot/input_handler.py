import ctypes
from ctypes import wintypes as wt
import threading
import time
from typing import Optional
import win32api
import win32con
import win32gui
from bot.cdp_input import CDPInputClient

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 2
KEYEVENTF_SCANCODE = 8
KEYEVENTF_EXTENDEDKEY = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_WHEEL = 0x0800
WHEEL_DELTA = 120

class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wt.WORD),
        ("wScan", wt.WORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]

class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_long),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]

class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("ki", KEYBDINPUT),
        ("mi", MOUSEINPUT),
        ("padding", ctypes.c_byte * 32),
    ]

class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wt.DWORD),
        ("union", _INPUT_UNION),
    ]

# key -> (scan code, extended)
SCAN_MAP = {
    "esc": (1, False), "escape": (1, False),
    "1": (2, False), "2": (3, False), "3": (4, False), "4": (5, False), "5": (6, False),
    "6": (7, False), "7": (8, False), "8": (9, False), "9": (10, False), "0": (11, False),
    "backspace": (14, False),
    "tab": (15, False),
    "q": (16, False), "w": (17, False), "e": (18, False), "r": (19, False), "t": (20, False),
    "y": (21, False), "u": (22, False), "i": (23, False), "o": (24, False), "p": (25, False),
    "a": (30, False), "s": (31, False), "d": (32, False), "f": (33, False), "g": (34, False),
    "h": (35, False), "j": (36, False), "k": (37, False), "l": (38, False),
    "enter": (28, False),
    "shift": (42, False), "lshift": (42, False),
    "ctrl": (29, False), "lctrl": (29, False),
    "alt": (56, False), "lalt": (56, False),
    "space": (57, False),
    "z": (44, False), "x": (45, False), "c": (46, False), "v": (47, False), "b": (48, False),
    "n": (49, False), "m": (50, False),
    "f1": (59, False), "f2": (60, False), "f3": (61, False), "f4": (62, False), "f5": (63, False),
    "f6": (64, False), "f7": (65, False), "f8": (66, False), "f9": (67, False), "f10": (68, False),
    "f11": (87, False), "f12": (88, False),
    "up": (72, True), "down": (80, True), "left": (75, True), "right": (77, True),
    "insert": (82, True), "delete": (83, True), "home": (71, True), "end": (79, True),
    "pageup": (73, True), "pagedown": (81, True),
    "`": (41, False),
}

MAPVK_VSC_TO_VK = 1

def _make_input(scan: int, extended: bool, key_up: bool) -> INPUT:
    flags = KEYEVENTF_SCANCODE
    if extended:
        flags |= KEYEVENTF_EXTENDEDKEY
    if key_up:
        flags |= KEYEVENTF_KEYUP

    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.union.ki.wVk = 0
    inp.union.ki.wScan = scan
    inp.union.ki.dwFlags = flags
    inp.union.ki.time = 0
    inp.union.ki.dwExtraInfo = ctypes.pointer(ctypes.c_ulong(0))
    return inp

def _send(scan: int, extended: bool, key_up: bool) -> None:
    inp = _make_input(scan, extended, key_up)
    ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

def _make_mouse_input(dx: int, dy: int, mouse_data: int, flags: int) -> INPUT:
    inp = INPUT()
    inp.type = INPUT_MOUSE
    inp.union.mi.dx = dx
    inp.union.mi.dy = dy
    inp.union.mi.mouseData = mouse_data
    inp.union.mi.dwFlags = flags
    inp.union.mi.time = 0
    inp.union.mi.dwExtraInfo = ctypes.pointer(ctypes.c_ulong(0))
    return inp

def _send_mouse(dx: int, dy: int, mouse_data: int, flags: int) -> None:
    inp = _make_mouse_input(dx, dy, mouse_data, flags)
    ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

def _to_absolute(x: int, y: int):
    sw = ctypes.windll.user32.GetSystemMetrics(0)
    sh = ctypes.windll.user32.GetSystemMetrics(1)
    return int(x * 65535 / max(1, sw - 1)), int(y * 65535 / max(1, sh - 1))

def _vk_from_scan(scan: int) -> int:
    return ctypes.windll.user32.MapVirtualKeyW(scan, MAPVK_VSC_TO_VK)

def _make_lparam(scan: int, extended: bool, key_up: bool) -> int:
    lparam = 1
    lparam |= (scan & 0xFF) << 16
    if extended:
        lparam |= 0x1000000
    if key_up:
        lparam |= 0xC0000000
    return lparam

ARROW_KEYS = {"left", "right", "up", "down"}
# Background arrow modes (all send the fake "window active" messages first):
#   "post"     - WM_KEYDOWN posted to the game window, auto-repeated while held
#   "keystate" - as "post", plus the arrow marked held in the game thread's
#                GetKeyState table while held
#   "real"     - real SendInput press (also reaches the window in front)
BG_ARROW_MODES = ("post", "keystate", "real")
BG_REPEAT = 0.033  # ~30/s, like a real keyboard's auto-repeat

_u32 = ctypes.windll.user32
_u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.c_void_p]
_u32.GetWindowThreadProcessId.restype = wt.DWORD
_u32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]


def _set_key_state(vk: int, down: bool) -> None:
    state = (ctypes.c_ubyte * 256)()
    if _u32.GetKeyboardState(state):
        state[vk] = 0x80 if down else 0
        _u32.SetKeyboardState(state)


class InputHandler:
    def __init__(self):
        self.method = "sendinput"
        self.hwnd: Optional[int] = None
        self.cdp_port = 9222
        self._cdp_client: Optional[CDPInputClient] = None
        # Patrol in Background mode: this game only walks on real key
        # presses and only while it thinks it's active, so arrows are sent
        # as real SendInput presses after telling the game it's active
        # (WM_ACTIVATE etc.) - the game is never actually focused. The arrow
        # also reaches whatever window is in front while held.
        self.bg_real_arrows = False
        self.bg_arrow_mode = "real"  # see BG_ARROW_MODES
        self._real_held = set()  # arrows held via SendInput; always released the same way
        self._msg_held = {}  # arrow -> stop Event for "post"/"keystate" holds

    def _scan(self, key: str):
        return SCAN_MAP.get(key.lower().strip())

    def _cdp(self) -> CDPInputClient:
        if self._cdp_client is None or self._cdp_client.port != self.cdp_port:
            if self._cdp_client is not None:
                self._cdp_client.close()
            self._cdp_client = CDPInputClient(self.cdp_port)
        return self._cdp_client

    def _cdp_title_hint(self) -> str:
        if not self.hwnd:
            return ""
        try:
            return win32gui.GetWindowText(self.hwnd)
        except Exception:
            return ""

    def key_press(self, key: str, hold: float = 0.05):
        if self.method == "cdp":
            hint = self._cdp_title_hint()
            self._cdp().key_event(key, False, hint)
            time.sleep(hold)
            self._cdp().key_event(key, True, hint)
            return

        if self._use_real_arrow(key):
            self.key_down(key)
            time.sleep(hold)
            self.key_up(key)
            return

        entry = self._scan(key)
        if entry is None:
            return
        scan, ext = entry

        if self.method == "postmessage" and self.hwnd:
            self._pm_send(scan, ext, False)
            time.sleep(hold)
            self._pm_send(scan, ext, True)
            return

        _send(scan, ext, False)
        time.sleep(hold)
        _send(scan, ext, True)

    def key_down(self, key: str):
        if self.method == "cdp":
            self._cdp().key_event(key, False, self._cdp_title_hint())
            return

        if self._use_real_arrow(key):
            k = key.lower().strip()
            if k in self._real_held or k in self._msg_held:
                return  # already held
            self._fake_activate()
            scan, ext = self._scan(k)
            if self.bg_arrow_mode in ("post", "keystate"):
                self._start_msg_hold(k, scan, ext, self.bg_arrow_mode == "keystate")
            else:
                _send(scan, ext, False)
                self._real_held.add(k)
            return

        entry = self._scan(key)
        if entry is None:
            return
        scan, ext = entry

        if self.method == "postmessage" and self.hwnd:
            self._pm_send(scan, ext, False)
            return

        _send(scan, ext, False)

    def key_up(self, key: str):
        if self.method == "cdp":
            self._cdp().key_event(key, True, self._cdp_title_hint())
            return

        k = key.lower().strip()
        if k in self._real_held:
            self._real_held.discard(k)
            scan, ext = self._scan(k)
            _send(scan, ext, True)
            return
        if k in self._msg_held:
            self._msg_held.pop(k).set()
            scan, ext = self._scan(k)
            if self.hwnd:
                self._pm_send(scan, ext, True)
            return

        entry = self._scan(key)
        if entry is None:
            return
        scan, ext = entry

        if self.method == "postmessage" and self.hwnd:
            self._pm_send(scan, ext, True)
            return

        _send(scan, ext, True)

    def move_mouse(self, x: int, y: int):
        """Move the cursor to an absolute screen position. Foreground (SendInput)
        only - no PostMessage equivalent, since games rarely honor synthetic mouse
        messages the way they honor keyboard ones."""
        ax, ay = _to_absolute(x, y)
        _send_mouse(ax, ay, 0, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE)

    def click_at(self, x: int, y: int):
        """Move the cursor to (x, y) and perform a single left click there."""
        if self.method in ("postmessage", "cdp"):
            return
        self.move_mouse(x, y)
        time.sleep(0.05)
        _send_mouse(0, 0, 0, MOUSEEVENTF_LEFTDOWN)
        time.sleep(0.05)
        _send_mouse(0, 0, 0, MOUSEEVENTF_LEFTUP)

    def scroll_at(self, x: int, y: int, notches: int = 3):
        """Move the cursor to (x, y), left-click once (so the list under it has
        focus), then scroll the wheel down by `notches` clicks."""
        if self.method in ("postmessage", "cdp"):
            return
        self.click_at(x, y)
        time.sleep(0.1)
        _send_mouse(0, 0, -WHEEL_DELTA * notches, MOUSEEVENTF_WHEEL)

    def _use_real_arrow(self, key: str) -> bool:
        return self.bg_real_arrows and self.method == "postmessage" and bool(self.hwnd) \
            and key.lower().strip() in ARROW_KEYS

    def _start_msg_hold(self, key: str, scan: int, ext: bool, keystate: bool):
        """Post the arrow's key-down, then keep re-posting it (auto-repeat
        bit set) until key_up. With keystate, this thread also stays attached
        to the game's input thread so GetKeyState reports the arrow held."""
        hwnd = self.hwnd
        vk = _vk_from_scan(scan)
        stop = threading.Event()
        self._msg_held[key] = stop
        self._pm_send(scan, ext, False)

        def run():
            attached = False
            game_tid = my_tid = 0
            if keystate:
                game_tid = _u32.GetWindowThreadProcessId(hwnd, None)
                my_tid = ctypes.windll.kernel32.GetCurrentThreadId()
                attached = bool(game_tid and game_tid != my_tid
                                and _u32.AttachThreadInput(my_tid, game_tid, True))
            n = 0
            try:
                while True:
                    if attached:
                        _set_key_state(vk, True)
                    if stop.wait(BG_REPEAT):
                        break
                    n += 1
                    if n % 15 == 0:
                        self._fake_activate()
                    lparam = _make_lparam(scan, ext, False) | 0x40000000
                    try:
                        win32api.PostMessage(hwnd, win32con.WM_KEYDOWN, vk, lparam)
                    except Exception:
                        pass
            finally:
                if attached:
                    _set_key_state(vk, False)
                    _u32.AttachThreadInput(my_tid, game_tid, False)

        threading.Thread(target=run, daemon=True).start()

    def _fake_activate(self):
        """Tell the game its window is active without changing real focus."""
        try:
            win32api.PostMessage(self.hwnd, win32con.WM_ACTIVATEAPP, 1, 0)
            win32api.PostMessage(self.hwnd, win32con.WM_ACTIVATE, win32con.WA_ACTIVE, 0)
            win32api.PostMessage(self.hwnd, win32con.WM_SETFOCUS, 0, 0)
        except Exception:
            pass

    def _pm_send(self, scan: int, extended: bool, key_up: bool):
        vk = _vk_from_scan(scan)
        lparam = _make_lparam(scan, extended, key_up)
        msg = win32con.WM_KEYUP if key_up else win32con.WM_KEYDOWN
        win32api.PostMessage(self.hwnd, msg, vk, lparam)
