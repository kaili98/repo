import os
import sys
from typing import Optional
import numpy as np
import cv2
from bot.window_manager import WindowManager

def _resource_path(filename: str) -> str:
    if getattr(sys, "frozen", False):
        base = sys._MEIPASS
    else:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "images", filename)

class CharDetector:
    """Finds the character's marker on the minimap. The marker colour is
    sampled from char-jinbu.png (a 1x1 swatch); pixels within `tolerance` of
    it on every channel count as the character. Falls back to the R/G/B
    threshold rule if the image is missing."""

    RING_BGR = np.array([0, 255, 255], dtype=np.int32)

    def __init__(self, wm: WindowManager, template_path: str = "char-jinbu.png", tolerance: int = 30,
                 min_ring: int = 6):
        self.wm = wm
        self.tolerance = tolerance
        self.min_ring = min_ring
        self.ref_bgr = None
        path = _resource_path(template_path)
        if os.path.exists(path):
            img = cv2.imread(path, cv2.IMREAD_COLOR)
            if img is not None:
                self.ref_bgr = img.reshape(-1, 3).mean(axis=0).astype(np.int32)
        self.region_x = 0
        self.region_y = 30
        self.region_w = 300
        self.region_h = 120
        self.r_min = 200
        self.g_min = 200
        self.b_max = 80

    def set_region(self, x: int, y: int, w: int, h: int):
        self.region_x = x
        self.region_y = y
        self.region_w = w
        self.region_h = h

    def _mask(self, img: np.ndarray) -> np.ndarray:
        bgr = img[:, :, :3].astype(np.int32)
        if self.ref_bgr is not None:
            # char-jinbu.png is only the marker's light centre; the minimap
            # header icon has plenty of that colour too. The real marker's
            # centre is ringed by pure yellow (~10 of a 5x5 window), the
            # icon's pixels by at most ~3, so require that ring.
            core = (np.abs(bgr - self.ref_bgr) <= self.tolerance).all(axis=2)
            ring = (np.abs(bgr - self.RING_BGR) <= self.tolerance).all(axis=2)
            support = cv2.boxFilter(ring.astype(np.float32), -1, (5, 5), normalize=False)
            return core & (support >= self.min_ring)
        b, g, r = bgr[:, :, 0], bgr[:, :, 1], bgr[:, :, 2]
        return (r > self.r_min) & (g > self.g_min) & (b < self.b_max)

    def detect_char_x(self) -> Optional[int]:
        """Return minimap X of character (median of matching pixels), or None."""
        img = self.wm.capture_region(self.region_x, self.region_y, self.region_w, self.region_h)
        if img is None or img.size == 0:
            return None

        mask = self._mask(img)
        if not mask.any():
            return None

        _, xs = np.where(mask)
        return int(np.median(xs))

    def capture_preview(self) -> Optional[np.ndarray]:
        """Return the raw minimap region screenshot (BGRA)."""
        return self.wm.capture_region(self.region_x, self.region_y, self.region_w, self.region_h)

    def capture_annotated_preview(self):
        """Return (annotated_bgra, detected_x).
        Matching pixels are highlighted red; detected X gets a green vertical line."""
        img = self.capture_preview()
        if img is None:
            return None, None

        mask = self._mask(img)

        out = img.copy()
        out[mask, 0] = 0
        out[mask, 1] = 0
        out[mask, 2] = 255

        detected_x = None
        if mask.any():
            _, xs = np.where(mask)
            detected_x = int(np.median(xs))
            out[:, detected_x, 0] = 0
            out[:, detected_x, 1] = 255
            out[:, detected_x, 2] = 0

        return out, detected_x
