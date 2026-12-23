from typing import List, Optional, Tuple
from bot.input_handler import InputHandler


class PatrolRunner:
    """Cycles a key sequence (e.g. space,a,c) non-stop while watching the
    character's minimap X. Past left_x it holds the right arrow, past right_x
    the left arrow, until the character is back inside the bounds - held
    rather than tapped, since a short tap landing mid-jump or mid-skill
    animation gets ignored by the game and the character never turns. The
    key sequence keeps going while the arrow is held. One key per step() so
    the engine re-reads the position (and can pause for GM checks / buffs)
    between every key."""

    def __init__(self, inp: InputHandler):
        self.inp = inp
        self.left_x: Optional[int] = None
        self.right_x: Optional[int] = None
        self.keys: List[Tuple[str, Optional[float]]] = []  # (key, delay after it or None for key_delay)
        self.key_delay = 0.2
        self.left_key = "left"
        self.right_key = "right"
        self.held: Optional[str] = None  # "left"/"right" while an arrow is held
        self._i = 0

    @staticmethod
    def parse_keys(text: str) -> List[Tuple[str, Optional[float]]]:
        """"space,a,c:0.8" -> [("space", None), ("a", None), ("c", 0.8)]. A
        ":seconds" suffix sets the wait after that key, e.g. so a skill's
        animation can finish before the next key (keys sent mid-animation are
        dropped by the game)."""
        keys = []
        for part in text.split(","):
            part = part.strip().lower()
            if not part:
                continue
            key, _, delay = part.partition(":")
            try:
                keys.append((key.strip(), float(delay) if delay.strip() else None))
            except ValueError:
                keys.append((key.strip(), None))
        return keys

    def ready(self) -> bool:
        return bool(self.keys) and self.left_x is not None and self.right_x is not None \
            and self.left_x < self.right_x

    def reset(self):
        self.release()
        self._i = 0

    def release(self):
        if self.held is not None:
            self.inp.key_up(self._arrow(self.held))
            self.held = None

    def _arrow(self, direction: str) -> str:
        return self.right_key if direction == "right" else self.left_key

    def step(self, char_x: Optional[int]) -> float:
        """Hold/release the return arrow for the current position, then press
        the next key. Returns seconds to wait before the next step."""
        if char_x is not None:
            if char_x < self.left_x:
                want = "right"
            elif char_x > self.right_x:
                want = "left"
            else:
                want = None
            if want != self.held:
                self.release()
            if want is not None:
                # Re-sent every step, like the held attack key - a single
                # synthetic key-down doesn't auto-repeat like a real hold.
                self.inp.key_down(self._arrow(want))
                self.held = want
        # char_x None (marker not found this frame): keep whatever is held.

        key, delay = self.keys[self._i % len(self.keys)]
        self.inp.key_press(key, 0.05)
        self._i = (self._i + 1) % len(self.keys)
        return self.key_delay if delay is None else delay
