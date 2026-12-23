import threading
import time
from typing import List, Optional, Set
from bot.input_handler import InputHandler, SCAN_MAP

try:
    import keyboard as _keyboard
    _HAS_KEYBOARD = True
except Exception:
    _HAS_KEYBOARD = False

# The bot's own hotkeys - pressing these while recording controls the bot,
# they're never part of the recorded sequence.
IGNORED_KEYS = {"f6", "f7", "f9"}

# keyboard-package key names -> SCAN_MAP names
_NAME_ALIASES = {
    "escape": "esc",
    "page up": "pageup", "page down": "pagedown",
    "left shift": "shift", "right shift": "shift",
    "left ctrl": "ctrl", "right ctrl": "ctrl",
    "left alt": "alt", "right alt": "alt", "alt gr": "alt",
}

def _normalize(name: Optional[str]) -> Optional[str]:
    if not name:
        return None
    name = name.lower()
    name = _NAME_ALIASES.get(name, name)
    return name if name in SCAN_MAP else None


class MacroRecorder:
    """Records real key down/up events (with timing, so hold lengths and the
    gaps between keys are kept) via a global keyboard hook. Times are relative
    to the first recorded key, so the pause before you start pressing isn't
    part of the loop; `duration` runs until recording stops, so the pause
    after the last key is."""

    def __init__(self):
        self.recording = False
        self.events: List[list] = []  # [t, key, is_down]
        self.duration = 0.0
        self._hook = None
        self._t0: Optional[float] = None
        self._down: Set[str] = set()
        self._lock = threading.Lock()

    @staticmethod
    def available() -> bool:
        return _HAS_KEYBOARD

    def start(self):
        if self.recording or not _HAS_KEYBOARD:
            return
        self.events = []
        self.duration = 0.0
        self._t0 = None
        self._down = set()
        self.recording = True
        self._hook = _keyboard.hook(self._on_event)

    def stop(self):
        if not self.recording:
            return
        self.recording = False
        if self._hook is not None:
            try:
                _keyboard.unhook(self._hook)
            except Exception:
                pass
            self._hook = None
        with self._lock:
            if self._t0 is None:
                return
            self.duration = time.time() - self._t0
            # Anything still held when recording stopped gets released at the
            # end of the loop, so playback never leaves a key stuck down.
            for key in sorted(self._down):
                self.events.append([self.duration, key, False])
            self._down = set()

    def _on_event(self, event):
        key = _normalize(event.name)
        if key is None or key in IGNORED_KEYS:
            return
        is_down = event.event_type == "down"
        with self._lock:
            if is_down:
                if key in self._down:
                    return  # OS auto-repeat while held - one down is enough
                self._down.add(key)
            else:
                if key not in self._down:
                    return
                self._down.discard(key)
            if self._t0 is None:
                self._t0 = event.time
            self.events.append([round(event.time - self._t0, 3), key, is_down])


class MacroPlayer:
    """Plays a recorded event list back in a loop, one step() per engine tick
    so the engine can still pause it (GM check, buffs) between steps. On an
    interrupt every held key is released, and the remaining timeline is
    shifted by however long the interruption lasted, re-pressing the keys
    that were held so playback carries on where it left off."""

    def __init__(self, inp: InputHandler):
        self.inp = inp
        self.events: List[list] = []
        self.duration = 0.0
        self._i = 0
        self._start: Optional[float] = None
        self._held: Set[str] = set()
        self._paused_at: Optional[float] = None

    def load(self, events: List[list], duration: float):
        self.stop()
        self.events = [list(e) for e in events]
        self.duration = max(float(duration), self.events[-1][0] if self.events else 0.0)

    def has_macro(self) -> bool:
        return bool(self.events)

    def step(self, now: float) -> float:
        """Send every event that's due. Returns seconds until the next one."""
        if not self.events:
            return 0.05
        if self._start is None:
            self._start = now
        if self._paused_at is not None:
            self._start += now - self._paused_at
            self._paused_at = None
            for key in sorted(self._held):
                self.inp.key_down(key)

        elapsed = now - self._start
        while self._i < len(self.events) and self.events[self._i][0] <= elapsed:
            _, key, is_down = self.events[self._i]
            if is_down:
                self.inp.key_down(key)
                self._held.add(key)
            else:
                self.inp.key_up(key)
                self._held.discard(key)
            self._i += 1

        if self._i >= len(self.events):
            if elapsed < self.duration:
                return self.duration - elapsed
            self._i = 0
            self._start = now
            return 0.0
        return self.events[self._i][0] - elapsed

    def interrupt(self, now: float):
        if self._start is None or self._paused_at is not None:
            return
        for key in self._held:
            self.inp.key_up(key)
        self._paused_at = now

    def stop(self):
        for key in self._held:
            self.inp.key_up(key)
        self._held = set()
        self._i = 0
        self._start = None
        self._paused_at = None
