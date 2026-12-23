import time
from typing import List, Optional
from bot.input_handler import InputHandler

# If the character is still outside the bounds this long after turning, the
# turn probably didn't register (knockback, a missed key) - turn again.
RETURN_TURN_RETRY = 3.0


class PatrolRunner:
    """Cycles a key sequence (e.g. space,a,c) while the character's minimap X
    stays between left_x and right_x. Past left_x it taps the right arrow to
    turn back, past right_x the left arrow, once per crossing, then carries on
    with the sequence. One key per step() so the engine re-reads the position
    (and can pause for GM checks / buffs) between every key."""

    def __init__(self, inp: InputHandler):
        self.inp = inp
        self.left_x: Optional[int] = None
        self.right_x: Optional[int] = None
        self.keys: List[str] = []
        self.key_delay = 0.2
        self.turn_hold = 0.1
        self.left_key = "left"
        self.right_key = "right"
        self._i = 0
        self._facing: Optional[str] = None
        self._last_turn = 0.0

    @staticmethod
    def parse_keys(text: str) -> List[str]:
        return [k.strip().lower() for k in text.split(",") if k.strip()]

    def ready(self) -> bool:
        return bool(self.keys) and self.left_x is not None and self.right_x is not None \
            and self.left_x < self.right_x

    def reset(self):
        self._i = 0
        self._facing = None
        self._last_turn = 0.0

    def step(self, char_x: Optional[int], now: float) -> float:
        """Turn if out of bounds, else press the next key. Returns seconds to
        wait before the next step."""
        want = None
        if char_x is not None:
            if char_x < self.left_x:
                want = "right"
            elif char_x > self.right_x:
                want = "left"

        if want is not None and (self._facing != want or now - self._last_turn >= RETURN_TURN_RETRY):
            self.inp.key_press(self.right_key if want == "right" else self.left_key, self.turn_hold)
            self._facing = want
            self._last_turn = now
            return self.key_delay

        self.inp.key_press(self.keys[self._i % len(self.keys)], 0.05)
        self._i = (self._i + 1) % len(self.keys)
        return self.key_delay
