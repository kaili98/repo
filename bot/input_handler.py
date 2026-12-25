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

# Background (PostMessage) arrow keys: games differ in which form of the
# arrow message they accept while not focused, so the form is selectable.
ARROW_KEYS = {"left": (0x25, 0x64, 75), "up": (0x26, 0x68, 72),
              "right": (0x27, 0x66, 77), "down": (0x28, 0x62, 80)}  # (VK, numpad VK, scan)
BG_ARROW_STYLES = {
    # numpad: numpad VK instead of the arrow VK; ext: extended-key bit;
    # via: "post" (PostMessage to window), "send" (SendMessage),
    #      "thread" (PostThreadMessage to the window's thread);
    # noscan: leave the scan code out of lParam;
    # keystate: also mark the key held in the game thread's GetKeyState
    #           table for as long as it's held.
    "post_ext": dict(numpad=False, ext=True, via="post"),
    "post_noext": dict(numpad=False, ext=False, via="post"),
    "post_numpad": dict(numpad=True, ext=False, via="post"),
    "send_ext": dict(numpad=False, ext=True, via="send"),
    "send_noext": dict(numpad=False, ext=False, via="send"),
    "thread_ext": dict(numpad=False, ext=True, via="thread"),
    "post_noscan": dict(numpad=False, ext=False, via="post", noscan=True),
    "keystate": dict(numpad=False, ext=True, via="post", keystate=True),
    # Real system-level key press (SendInput), without focusing the game.
    # Works for games that read the physical keyboard (DirectInput /
    # GetAsyncKeyState) even while in the background - but the arrow also
    # reaches whatever window is in front.
    "sendinput": dict(numpad=False, ext=True, via="sendinput"),
}

_u32 = ctypes.windll.user32
_u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.c_void_p]
_u32.GetWindowThreadProcessId.restype = wt.DWORD
_u32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
_u32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]


def _set_key_state(vk: int, down: bool) -> None:
    state = (ctypes.c_ubyte * 256)()
    if _u32.GetKeyboardState(state):
        state[vk] = 0x80 if down else 0
        _u32.SetKeyboardState(state)


def _window_thread(hwnd: int) -> int:
    try:
        return _u32.GetWindowThreadProcessId(hwnd, None)
    except Exception:
        return 0
BG_ARROW_REPEAT = 0.033  # real keyboards auto-repeat key-down ~30x/s while held


class InputHandler:
    def __init__(self):
        self.method = "sendinput"
        self.hwnd: Optional[int] = None
        self.cdp_port = 9222
        self._cdp_client: Optional[CDPInputClient] = None
        self.bg_arrow_style = "post_ext"
        self.bg_fake_active = False
        self._arrow_threads = {}  # key -> stop Event while a background arrow is held
        self._si_held = set()  # arrows held via real SendInput (type 9) - must be released the same way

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

        if self.method == "postmessage" and self.hwnd and key.lower().strip() in ARROW_KEYS:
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

        if self.method == "postmessage" and self.hwnd and key.lower().strip() in ARROW_KEYS:
            self._bg_arrow_down(key.lower().strip())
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
        if k in self._arrow_threads or (self.method == "postmessage" and self.hwnd and k in ARROW_KEYS):
            self._bg_arrow_up(k)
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

    def _bg_arrow_msg(self, key: str, key_up: bool, repeat: bool = False):
        vk, numpad_vk, scan = ARROW_KEYS[key]
        st = self._bg_style()
        lparam = _make_lparam(0 if st.get("noscan") else scan, st["ext"], key_up)
        if repeat:
            lparam |= 0x40000000  # "was already down" bit, as in real auto-repeat
        msg = win32con.WM_KEYUP if key_up else win32con.WM_KEYDOWN
        wparam = numpad_vk if st["numpad"] else vk
        try:
            if st["via"] == "send":
                win32gui.SendMessageTimeout(self.hwnd, msg, wparam, lparam, win32con.SMTO_ABORTIFHUNG, 100)
            elif st["via"] == "thread":
                tid = _window_thread(self.hwnd)
                if tid:
                    _u32.PostThreadMessageW(tid, msg, wparam, lparam)
            else:
                win32api.PostMessage(self.hwnd, msg, wparam, lparam)
        except Exception:
            pass

    def _bg_style(self) -> dict:
        return BG_ARROW_STYLES.get(self.bg_arrow_style, BG_ARROW_STYLES["post_ext"])

    def _fake_activate(self):
        """Tell the game its window is active without changing real focus -
        some games ignore movement keys while they think they're inactive."""
        try:
            win32api.PostMessage(self.hwnd, win32con.WM_ACTIVATEAPP, 1, 0)
            win32api.PostMessage(self.hwnd, win32con.WM_ACTIVATE, win32con.WA_ACTIVE, 0)
            win32api.PostMessage(self.hwnd, win32con.WM_SETFOCUS, 0, 0)
        except Exception:
            pass

    def _bg_arrow_down(self, key: str):
        if key in self._arrow_threads:
            return  # already held; the repeat thread keeps it going
        if self.bg_fake_active:
            self._fake_activate()
        if self._bg_style()["via"] == "sendinput":
            # One real key-down, held until key_up (no repeat stream - that
            # would also spam the arrow into the window in front).
            _send(ARROW_KEYS[key][2], True, False)
            self._si_held.add(key)
            self._arrow_threads[key] = threading.Event()
            return
        self._bg_arrow_msg(key, False)
        stop = threading.Event()
        self._arrow_threads[key] = stop

        use_keystate = bool(self._bg_style().get("keystate"))
        hwnd = self.hwnd

        def _repeat():
            # For "keystate" this thread stays attached to the game's input
            # for the whole hold, so the shared GetKeyState table says the
            # arrow is down; re-asserted every tick in case the game's own
            # message handling resets it. Attach/detach happen on this thread.
            attached = False
            game_tid = my_tid = 0
            if use_keystate:
                game_tid = _window_thread(hwnd)
                my_tid = ctypes.windll.kernel32.GetCurrentThreadId()
                attached = bool(game_tid and game_tid != my_tid
                                and _u32.AttachThreadInput(my_tid, game_tid, True))
            vk = ARROW_KEYS[key][0]
            try:
                while True:
                    if attached:
                        _set_key_state(vk, True)
                    if stop.wait(BG_ARROW_REPEAT):
                        break
                    self._bg_arrow_msg(key, False, repeat=True)
            finally:
                if attached:
                    _set_key_state(vk, False)
                    _u32.AttachThreadInput(my_tid, game_tid, False)

        threading.Thread(target=_repeat, daemon=True).start()

    def _bg_arrow_up(self, key: str):
        stop = self._arrow_threads.pop(key, None)
        if stop is not None:
            stop.set()
        if key in self._si_held:
            self._si_held.discard(key)
            _send(ARROW_KEYS[key][2], True, True)
            return
        if self.hwnd:
            self._bg_arrow_msg(key, True)

    def _pm_send(self, scan: int, extended: bool, key_up: bool):
        vk = _vk_from_scan(scan)
        lparam = _make_lparam(scan, extended, key_up)
        msg = win32con.WM_KEYUP if key_up else win32con.WM_KEYDOWN
        win32api.PostMessage(self.hwnd, msg, vk, lparam)
