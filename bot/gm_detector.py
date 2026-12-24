import os
import sys
from typing import Sequence
import numpy as np
import cv2
from bot.window_manager import WindowManager

def _resource_path(filename: str) -> str:
    if getattr(sys, "frozen", False):
        base = sys._MEIPASS
    else:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "images", filename)

class GMDetector:
    """Scans the full game window for any of several anti-bot check templates
    via template matching. Currently bot-check-anchor.png, the "BOT CHECK:"
    text of the banner shown for the "hit the special reactor within 90
    seconds" check, and rune-anchor.png, the "Rune:" label of the rune
    countdown bar shown during that check. The previous server's templates (kin.png, kuro.png,
    viptaxi.png, humancheck.png, human-check-black.png, anti.png,
    apple-count-anchor.png, ld-timer.jpg) are still in images/ and can be
    added back to template_paths."""

    # Templates matched on whiteness (min of B/G/R) instead of colour: white
    # text whose banner background colour may change. A plain colour match
    # drops below threshold on e.g. a red/orange banner; whiteness scores the
    # same on any background that isn't itself near-white.
    WHITENESS_TEMPLATES = {"bot-check-anchor.png", "rune-anchor.png"}

    # Per-template override of `threshold`. "Rune:" is small plain text, so
    # unrelated text gets closer to it (up to ~0.70 on old captures) than to
    # the long BOT CHECK banner text - it needs a stricter cut-off.
    THRESHOLDS = {"rune-anchor.png": 0.90}

    def __init__(self, wm: WindowManager,
                 template_paths: Sequence[str] = ("bot-check-anchor.png", "rune-anchor.png"),
                 threshold: float = 0.85):
        self.wm = wm
        self.threshold = threshold
        self.templates = []  # (image, match_on_whiteness, threshold)
        self.last_frame = None
        self.last_match_screen_pos = None  # (x, y) absolute screen coords of the last match, top-left

        for name in template_paths:
            path = _resource_path(name)
            if os.path.exists(path):
                img = cv2.imread(path, cv2.IMREAD_COLOR)
                if img is not None:
                    min_score = self.THRESHOLDS.get(name, threshold)
                    if name in self.WHITENESS_TEMPLATES:
                        self.templates.append((img.min(axis=2), True, min_score))
                    else:
                        self.templates.append((img, False, min_score))

    def check(self) -> bool:
        """Capture the full game client area and return True if any template is found."""
        if not self.templates:
            return False

        rect = self.wm.get_client_rect_screen()
        if rect is None:
            return False

        w = rect[2] - rect[0]
        h = rect[3] - rect[1]
        if w <= 0 or h <= 0:
            return False

        frame = self.wm.capture_region(0, 0, w, h)
        if frame is None:
            return False

        self.last_frame = frame
        frame_bgr = np.ascontiguousarray(frame[:, :, :3])
        frame_white = None

        # Best margin above its own threshold, so templates with different
        # thresholds compare fairly.
        best_margin = None
        best_loc = None
        for template, whiteness, min_score in self.templates:
            th, tw = template.shape[:2]
            if frame_bgr.shape[0] < th or frame_bgr.shape[1] < tw:
                continue
            if whiteness:
                if frame_white is None:
                    frame_white = np.ascontiguousarray(frame_bgr.min(axis=2))
                haystack = frame_white
            else:
                haystack = frame_bgr
            result = cv2.matchTemplate(haystack, template, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, max_loc = cv2.minMaxLoc(result)
            margin = max_val - min_score
            if best_margin is None or margin > best_margin:
                best_margin = margin
                best_loc = max_loc

        found = best_margin is not None and best_margin >= 0
        if found:
            self.last_match_screen_pos = (rect[0] + best_loc[0], rect[1] + best_loc[1])
        return found
