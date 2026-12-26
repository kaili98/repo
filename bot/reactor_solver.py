"""BOT CHECK "cooperation reactor" solver (Jinbu).

When the BOT CHECK appears the game also shows a "Rune: <arrow> | 83s left"
bar whose arrow always points toward the reactor statue. The solver:

1. Reads that arrow and moves: walks left/right, jumps up (holding the
   sideways direction for a diagonal), or drops down (down + jump).
2. A horizontal arrow that flips means the character just walked past the
   reactor - turn back to face it and hit it with the regular attack key.
3. That opens the "COOPERATION CHECK - PRESS THE ARROW SEQUENCE" box. The
   box currently waiting for input is drawn purple (done ones green), so
   the solver presses the purple box's arrow, waits 1 s, and re-reads.
"""
import os
import sys
import time
from typing import Callable, List, Optional, Tuple

import cv2
import numpy as np


def _resource_path(filename: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "images", filename)


# ---------------------------------------------------------------- arrow shape

def classify_arrow(mask: np.ndarray) -> Optional[str]:
    """Direction of a single arrow glyph given as a boolean mask (True = ink).

    The shaft gives the axis (principal component of the ink pixels); the
    arrowhead makes one end heavier, so the ink's centroid sits toward the
    head relative to the middle of the shaft. Returns one of "left",
    "right", "up", "down", "up-left", "up-right", "down-left", "down-right",
    or None if the mask doesn't look like an arrow."""
    ys, xs = np.nonzero(mask)
    if len(xs) < 5:
        return None
    pts = np.stack([xs, ys], axis=1).astype(np.float64)
    centre = pts.mean(axis=0)
    cov = np.cov((pts - centre).T)
    vals, vecs = np.linalg.eigh(cov)
    axis = vecs[:, np.argmax(vals)]
    if vals.max() < 1e-6 or vals.min() / vals.max() > 0.6:
        return None  # blob, not a line
    t = (pts - centre) @ axis
    mid = (t.max() + t.min()) / 2.0
    # centroid (t == 0) vs. shaft middle: positive => head at the +axis end
    if abs(mid) < 0.15:
        # Too symmetric to tell by mass: compare perpendicular spread instead.
        perp = (pts - centre) @ np.array([-axis[1], axis[0]])
        hi = np.abs(perp[t > 0]).mean() if (t > 0).any() else 0
        lo = np.abs(perp[t < 0]).mean() if (t < 0).any() else 0
        sign = 1.0 if hi >= lo else -1.0
    else:
        sign = -1.0 if mid > 0 else 1.0
    dx, dy = axis * sign  # image coords: +y is down
    angle = np.degrees(np.arctan2(-dy, dx)) % 360  # 0 = right, 90 = up
    names = ["right", "up-right", "up", "up-left", "left", "down-left", "down", "down-right"]
    return names[int(((angle + 22.5) % 360) // 45)]


# ---------------------------------------------------------------- Rune bar

class RuneArrowReader:
    """Finds the "Rune:" text and reads the arrow right after it."""

    INK_MIN = 150    # beige text: min(B,G,R) well above the dark bar (for finding "Rune:")
    GLYPH_MIN = 100  # the arrow's head pixels are dimmer (~110-125) - use a lower cut for it

    def __init__(self, anchor: str = "rune-text-anchor.png", threshold: float = 0.6):
        self.threshold = threshold
        img = cv2.imread(_resource_path(anchor), cv2.IMREAD_COLOR)
        self.anchor = None if img is None else (img.min(axis=2) > self.INK_MIN).astype(np.float32)
        self.last_anchor: Optional[Tuple[int, int]] = None

    def _ink(self, img: np.ndarray) -> np.ndarray:
        return img[:, :, :3].min(axis=2) > self.INK_MIN

    def read(self, frame: np.ndarray) -> Optional[str]:
        if self.anchor is None or frame is None:
            return None
        h = frame.shape[0]
        top = frame[: max(1, h // 2)]
        ink = self._ink(top).astype(np.float32)
        ah, aw = self.anchor.shape
        if ink.shape[0] < ah or ink.shape[1] < aw:
            return None
        res = cv2.matchTemplate(ink, self.anchor, cv2.TM_CCOEFF_NORMED)
        res = np.nan_to_num(res, nan=-1.0, posinf=-1.0, neginf=-1.0)
        _, score, _, (ax, ay) = cv2.minMaxLoc(res)
        if score < self.threshold:
            self.last_anchor = None
            return None
        self.last_anchor = (ax, ay)
        # Glyph lives between the end of "Rune:" and the "|" divider.
        x0, x1 = ax + aw + 1, min(ink.shape[1], ax + aw + 22)
        y0, y1 = max(0, ay - 2), min(ink.shape[0], ay + ah)
        region = top[y0:y1, x0:x1, :3].min(axis=2) > self.GLYPH_MIN
        # Cut at the divider: first column that's ink on most rows.
        col_fill = region.sum(axis=0)
        for cx in range(region.shape[1]):
            if col_fill[cx] >= region.shape[0] - 2:
                region = region[:, :cx]
                break
        if region.size == 0:
            return None
        # Drop rows lit almost all the way across - that's the edge of a
        # window under the bar (e.g. Quest Helper), not part of the arrow.
        region = region.copy()
        region[region.mean(axis=1) >= 0.7] = False
        return classify_arrow(region)


# ---------------------------------------------------------------- arrow box

class ArrowBoxReader:
    """Finds the purple (current) box of the COOPERATION CHECK sequence and
    reads its arrow; also reports how many sequence boxes are visible."""

    GREEN = np.array([72, 109, 50])
    PURPLE = np.array([95, 65, 78])
    DIALOG = np.array([30, 21, 25])  # the check's dark background around the boxes
    TOL = 22
    MIN_SIDE, MAX_SIDE = 25, 80

    def _boxes(self, frame: np.ndarray, colour: np.ndarray) -> List[Tuple[int, int, int, int]]:
        bgr = frame[:, :, :3].astype(np.int16)
        m = (np.abs(bgr - colour) <= self.TOL).all(axis=2).astype(np.uint8)
        n, _, stats, _ = cv2.connectedComponentsWithStats(m)
        out = []
        for i in range(1, n):
            x, y, w, h, area = stats[i]
            if not (self.MIN_SIDE <= w <= self.MAX_SIDE and self.MIN_SIDE <= h <= self.MAX_SIDE):
                continue
            if abs(w - h) > max(4, 0.2 * w):
                continue
            if area < 0.5 * w * h:  # mostly filled (the glyph makes holes)
                continue
            if not self._on_dialog(bgr, int(x), int(y), int(w), int(h)):
                continue
            out.append((int(x), int(y), int(w), int(h)))
        return out

    def _on_dialog(self, bgr: np.ndarray, x: int, y: int, w: int, h: int) -> bool:
        """Sequence boxes sit on the check's dark panel; the ring just
        outside the box must be mostly that colour (rejects e.g. the BOT
        CHECK banner's purple-ish border)."""
        H, W = bgr.shape[:2]
        x0, y0, x1, y1 = max(0, x - 6), max(0, y - 6), min(W, x + w + 6), min(H, y + h + 6)
        patch = bgr[y0:y1, x0:x1]
        ring = np.ones(patch.shape[:2], bool)
        ring[(y - y0) - 1:(y - y0) + h + 1, (x - x0) - 1:(x - x0) + w + 1] = False
        if not ring.any():
            return False
        dark = (np.abs(patch - self.DIALOG) <= 25).all(axis=2)
        return dark[ring].mean() >= 0.4

    def read(self, frame: np.ndarray) -> Tuple[Optional[str], int]:
        """(arrow of the current box or None, number of sequence boxes seen)."""
        if frame is None:
            return None, 0
        greens = self._boxes(frame, self.GREEN)
        purples = self._boxes(frame, self.PURPLE)
        # Sequence boxes sit in one row: keep the purple box(es) that line up
        # with other boxes, or a lone purple box if it's all there is.
        best = None
        for p in purples:
            same_row = [g for g in greens if abs(g[1] - p[1]) <= 6 and abs(g[3] - p[3]) <= 6]
            if best is None or len(same_row) > best[1]:
                best = (p, len(same_row))
        if best is None:
            return None, len(greens)
        (x, y, w, h), n_green = best
        cell = frame[y:y + h, x:x + w, :3]
        ink = cell.min(axis=2) > 200
        return classify_arrow(ink), n_green + 1


# ---------------------------------------------------------------- solver

class ReactorSolver:
    """Drives the character to the reactor and enters the arrow sequence.

    Blocking; meant to be called from the engine's action loop while the
    BOT CHECK is up. `still_active()` should return False once the check is
    gone (or the bot is stopping)."""

    STEP = 0.1            # seconds between reads while walking
    JUMP_SETTLE = 0.9     # after a jump, wait for the landing before reading
    ARROW_DELAY = 1.0     # between sequence arrows (user requirement)
    STUCK_JUMP = 4.0      # walking the same way this long without a flip -> jump once

    def __init__(self, inp, capture: Callable[[], Optional[np.ndarray]]):
        self.inp = inp
        self.capture = capture
        self.rune = RuneArrowReader()
        self.box = ArrowBoxReader()
        self.attack_key = "b"
        self.jump_key = "space"
        self.left_key = "left"
        self.right_key = "right"
        self.up_key = "up"
        self.down_key = "down"
        self.status: Callable[[str], None] = lambda s: None
        self.focus: Callable[[], None] = lambda: None
        self.arrows_pressed: List[str] = []

    # key helpers
    def _arrow_key(self, d: str) -> str:
        return {"left": self.left_key, "right": self.right_key,
                "up": self.up_key, "down": self.down_key}[d]

    def _release(self, keys):
        for k in keys:
            try:
                self.inp.key_up(k)
            except Exception:
                pass

    def solve(self, still_active: Callable[[], bool], timeout: float = 120.0) -> bool:
        """Returns True once the arrow sequence was entered and the check
        went away, False on timeout / stop."""
        deadline = time.time() + timeout
        held: Optional[str] = None       # horizontal direction being walked
        walk_since = 0.0
        last_h: Optional[str] = None     # last horizontal reading
        self.arrows_pressed = []
        try:
            while time.time() < deadline and still_active():
                self.focus()
                frame = self.capture()
                if frame is None:
                    time.sleep(0.2)
                    continue

                # 1) Arrow box up? Enter the current arrow.
                arrow, nboxes = self.box.read(frame)
                if arrow in ("left", "right", "up", "down"):
                    if held:
                        self._release([self._arrow_key(held)])
                        held = None
                    self.status(f"Reactor: pressing {arrow} ({len(self.arrows_pressed) + 1})")
                    self.inp.key_press(self._arrow_key(arrow), 0.05)
                    self.arrows_pressed.append(arrow)
                    time.sleep(self.ARROW_DELAY)
                    continue
                if nboxes:
                    # Box visible but no readable current arrow (animating /
                    # finished) - don't walk away from it.
                    if held:
                        self._release([self._arrow_key(held)])
                        held = None
                    time.sleep(0.2)
                    continue

                # 2) Follow the Rune arrow.
                d = self.rune.read(frame)
                if d is None:
                    if held:
                        self._release([self._arrow_key(held)])
                        held = None
                    self.status("Reactor: Rune arrow not visible")
                    time.sleep(0.2)
                    continue

                parts = d.split("-")
                vert = parts[0] if parts[0] in ("up", "down") else None
                horiz = parts[-1] if parts[-1] in ("left", "right") else None

                if vert:
                    if held:
                        self._release([self._arrow_key(held)])
                        held = None
                    self.status(f"Reactor: {d} - {'jumping up' if vert == 'up' else 'dropping down'}")
                    keys = [self._arrow_key(vert)] + ([self._arrow_key(horiz)] if horiz else [])
                    for k in keys:
                        self.inp.key_down(k)
                    time.sleep(0.05)
                    self.inp.key_press(self.jump_key, 0.05)
                    time.sleep(0.4 if vert == "up" else 0.2)
                    self._release(keys)
                    time.sleep(self.JUMP_SETTLE)
                    last_h = None
                    continue

                # Pure horizontal.
                if last_h is not None and horiz != last_h:
                    # Flipped: we just passed the reactor. Face it and hit it.
                    if held:
                        self._release([self._arrow_key(held)])
                        held = None
                    self.status(f"Reactor: reached - facing {horiz}, attacking")
                    self.inp.key_press(self._arrow_key(horiz), 0.05)
                    time.sleep(0.15)
                    for _ in range(3):
                        self.inp.key_press(self.attack_key, 0.05)
                        time.sleep(0.5)
                        f2 = self.capture()
                        if f2 is not None and self.box.read(f2)[1]:
                            break
                    last_h = None
                    continue

                last_h = horiz
                if held != horiz:
                    if held:
                        self._release([self._arrow_key(held)])
                    self.inp.key_down(self._arrow_key(horiz))
                    held = horiz
                    walk_since = time.time()
                else:
                    self.inp.key_down(self._arrow_key(horiz))  # keep it held
                    if time.time() - walk_since > self.STUCK_JUMP:
                        self.inp.key_press(self.jump_key, 0.05)
                        walk_since = time.time()
                self.status(f"Reactor: walking {horiz}")
                time.sleep(self.STEP)
            return not still_active()
        finally:
            if held:
                self._release([self._arrow_key(held)])
