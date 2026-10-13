import json
import threading
import urllib.request
from typing import Optional

try:
    import websocket  # websocket-client
except ImportError:
    websocket = None

# key name -> (DOM "code", DOM "key", Windows virtual-key code)
CDP_KEY_MAP = {
    "esc": ("Escape", "Escape", 0x1B), "escape": ("Escape", "Escape", 0x1B),
    "1": ("Digit1", "1", 0x31), "2": ("Digit2", "2", 0x32), "3": ("Digit3", "3", 0x33),
    "4": ("Digit4", "4", 0x34), "5": ("Digit5", "5", 0x35), "6": ("Digit6", "6", 0x36),
    "7": ("Digit7", "7", 0x37), "8": ("Digit8", "8", 0x38), "9": ("Digit9", "9", 0x39),
    "0": ("Digit0", "0", 0x30),
    "backspace": ("Backspace", "Backspace", 0x08),
    "tab": ("Tab", "Tab", 0x09),
    "q": ("KeyQ", "q", 0x51), "w": ("KeyW", "w", 0x57), "e": ("KeyE", "e", 0x45),
    "r": ("KeyR", "r", 0x52), "t": ("KeyT", "t", 0x54), "y": ("KeyY", "y", 0x59),
    "u": ("KeyU", "u", 0x55), "i": ("KeyI", "i", 0x49), "o": ("KeyO", "o", 0x4F),
    "p": ("KeyP", "p", 0x50),
    "a": ("KeyA", "a", 0x41), "s": ("KeyS", "s", 0x53), "d": ("KeyD", "d", 0x44),
    "f": ("KeyF", "f", 0x46), "g": ("KeyG", "g", 0x47),
    "h": ("KeyH", "h", 0x48), "j": ("KeyJ", "j", 0x4A), "k": ("KeyK", "k", 0x4B),
    "l": ("KeyL", "l", 0x4C),
    "enter": ("Enter", "Enter", 0x0D),
    "shift": ("ShiftLeft", "Shift", 0x10), "lshift": ("ShiftLeft", "Shift", 0x10),
    "ctrl": ("ControlLeft", "Control", 0x11), "lctrl": ("ControlLeft", "Control", 0x11),
    "alt": ("AltLeft", "Alt", 0x12), "lalt": ("AltLeft", "Alt", 0x12),
    "space": ("Space", " ", 0x20),
    "z": ("KeyZ", "z", 0x5A), "x": ("KeyX", "x", 0x58), "c": ("KeyC", "c", 0x43),
    "v": ("KeyV", "v", 0x56), "b": ("KeyB", "b", 0x42),
    "n": ("KeyN", "n", 0x4E), "m": ("KeyM", "m", 0x4D),
    "f1": ("F1", "F1", 0x70), "f2": ("F2", "F2", 0x71), "f3": ("F3", "F3", 0x72),
    "f4": ("F4", "F4", 0x73), "f5": ("F5", "F5", 0x74), "f6": ("F6", "F6", 0x75),
    "f7": ("F7", "F7", 0x76), "f8": ("F8", "F8", 0x77), "f9": ("F9", "F9", 0x78),
    "f10": ("F10", "F10", 0x79), "f11": ("F11", "F11", 0x7A), "f12": ("F12", "F12", 0x7B),
    "up": ("ArrowUp", "ArrowUp", 0x26), "down": ("ArrowDown", "ArrowDown", 0x28),
    "left": ("ArrowLeft", "ArrowLeft", 0x25), "right": ("ArrowRight", "ArrowRight", 0x27),
    "insert": ("Insert", "Insert", 0x2D), "delete": ("Delete", "Delete", 0x2E),
    "home": ("Home", "Home", 0x24), "end": ("End", "End", 0x23),
    "pageup": ("PageUp", "PageUp", 0x21), "pagedown": ("PageDown", "PageDown", 0x22),
    "`": ("Backquote", "`", 0xC0),
}


class CDPInputClient:
    """Dispatches keyboard input directly into a Chrome tab's page via the
    DevTools Protocol (Input.dispatchKeyEvent). This bypasses the OS
    focus/message-queue path that SendInput and PostMessage both depend on,
    so it keeps working even while the Chrome window is unfocused or fully
    covered by other windows - the one thing neither "Normal" nor
    "Background" capture mode can do for a browser-hosted game.

    Requires the target Chrome instance to have been launched with
    --remote-debugging-port=<port> (and a dedicated --user-data-dir)."""

    def __init__(self, port: int):
        self.port = port
        self._ws = None
        self._lock = threading.Lock()
        self._msg_id = 0

    def _discover_ws_url(self, title_hint: str = "") -> Optional[str]:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json", timeout=2) as resp:
                targets = json.loads(resp.read().decode("utf-8"))
        except Exception:
            return None

        pages = [t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
        if not pages:
            return None

        # Chrome's window title is usually "<page title> - Google Chrome" -
        # match on the page-title part so the right tab is picked when more
        # than one page target is open under the same debugging port.
        hint = title_hint.split(" - Google Chrome")[0].strip()
        if hint:
            for t in pages:
                if hint in t.get("title", ""):
                    return t["webSocketDebuggerUrl"]

        return pages[0]["webSocketDebuggerUrl"]

    def _ensure_connected(self, title_hint: str) -> bool:
        if websocket is None:
            return False
        if self._ws is not None:
            return True
        url = self._discover_ws_url(title_hint)
        if url is None:
            return False
        try:
            self._ws = websocket.create_connection(url, timeout=2)
            return True
        except Exception:
            self._ws = None
            return False

    def _send(self, method: str, params: dict, title_hint: str) -> bool:
        with self._lock:
            if not self._ensure_connected(title_hint):
                return False
            self._msg_id += 1
            payload = {"id": self._msg_id, "method": method, "params": params}
            try:
                self._ws.send(json.dumps(payload))
                self._ws.recv()  # drain the ack so the socket's buffer doesn't grow unbounded
                return True
            except Exception:
                # Connection likely dropped (tab navigated/closed, Chrome restarted) -
                # drop it so the next call reconnects and re-discovers the target.
                try:
                    self._ws.close()
                except Exception:
                    pass
                self._ws = None
                return False

    def key_event(self, key: str, key_up: bool, title_hint: str = "") -> bool:
        entry = CDP_KEY_MAP.get(key.lower().strip())
        if entry is None:
            return False
        code, dom_key, vk = entry
        params = {
            "type": "keyUp" if key_up else "keyDown",
            "key": dom_key,
            "code": code,
            "windowsVirtualKeyCode": vk,
            "nativeVirtualKeyCode": vk,
        }
        return self._send("Input.dispatchKeyEvent", params, title_hint)

    def close(self):
        with self._lock:
            if self._ws is not None:
                try:
                    self._ws.close()
                except Exception:
                    pass
                self._ws = None
