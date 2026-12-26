import random
import threading
import time
from typing import Callable, Optional, Tuple
import cv2
import numpy as np
from bot.config_manager import ConfigManager
from bot.window_manager import WindowManager
from bot.char_detector import CharDetector
from bot.input_handler import InputHandler
from bot.repositioner import Repositioner
from bot.timed_action_manager import TimedAction, TimedActionManager
from bot.gm_detector import GMDetector
from bot.player_detector import PlayerDetector
from bot.map_change_detector import MapChangeDetector
from bot.apple_count_puzzle import AppleCountPuzzleSolver
from bot.pick_picture_puzzle import PickPicturePuzzleSolver
from bot.pick_odd_puzzle import PickOddPuzzleSolver
from bot.arithmetic_puzzle import ArithmeticPuzzleSolver
from bot.ring_line_puzzle import RingLinePuzzleSolver
from bot.alarm import Alarm
from bot.telegram_notifier import TelegramNotifier
from bot.lie_detector import LieDetectorFlow
from bot.macro import MacroPlayer, MacroRecorder
from bot.patrol import PatrolRunner
from bot.reactor_solver import ReactorSolver

GM_CHECK_INTERVAL = 0.5          # cadence while nothing is detected - kept fast so a fresh
                                  # LD dialog gets caught quickly from a cold (idle) state
GM_CHECK_INTERVAL_ACTIVE = 0.3   # faster cadence while a check is currently up, so a
                                  # split-second close+reopen (failed LD attempt) isn't missed
GM_CLEAR_CONFIRM_TICKS = 3       # consecutive "not detected" ticks required before treating
                                  # the check as truly closed - a single miss is usually just
                                  # a mid-render/animation frame, not a real close, and acting
                                  # on it prematurely cancels/discards the active poll
GM_TRIGGER_CONFIRM_TICKS = 2     # consecutive "detected" ticks required before actually sending
                                  # a poll (the pause/alarm still react on the very first tick) -
                                  # a single stray false-positive match (e.g. right after the real
                                  # dialog closed) shouldn't be enough to fire a bogus new poll

PLAYER_CHECK_INTERVAL = 1.0      # cadence for scanning the minimap for other players

MAP_CHECK_INTERVAL = 2.0         # cadence for checking the minimap's map name hasn't changed
MAP_CHANGE_CONFIRM_TICKS = 2     # consecutive "different" ticks required before treating this as
                                  # a genuine map change and stopping - guards against a single
                                  # stray/glitched capture (e.g. mid-transition) triggering a stop

RING_LINE_CHECK_INTERVAL = 0.7   # cadence for scanning for the "click the line through the
                                  # ring" Verification dialog - a wholly different UI from the
                                  # 4 Human Check types (dark themed, no nameplate icon), so it
                                  # isn't discovered via gm.check()/_trigger_lie_detector_async
                                  # and gets its own independent scan here instead
RING_LINE_CLICK_COOLDOWN = 2.5   # after clicking a guess, don't click again until the game has
                                  # had a chance to react (advance to the next attempt, or close)

DOUBLE_JUMP_INTERVAL_JITTER = 5.0  # +/- seconds randomized onto double_jump_interval each time,
                                    # so jumps don't land on an exact, bot-obvious fixed cadence

# All 4 Human Check dialog types render as the same near-white panel with the
# same ~356px width - only its on-screen position varies (it isn't fixed;
# real captures show it shifts with where the player is in the game world),
# and only the box's WIDTH is a reliable constant across box heights (168 to
# 250px seen so far, depending on how many lines of content there are).
DIALOG_BOX_MIN_WIDTH = 320
DIALOG_BOX_MAX_WIDTH = 390
DIALOG_BOX_MIN_HEIGHT = 100      # rules out thin unrelated bright strips (HUD bars, etc)
DIALOG_BOX_BRIGHTNESS_MIN = 235  # panel background is near-white; game art rarely is
DIALOG_BOX_CLICK_MARGIN = 18     # down from the box's top edge - lands on/near the title
                                  # line, real captures confirm this stays well clear of
                                  # any option/button (the closest sits ~80px+ down) at
                                  # every observed box height

class Status:
    def __init__(self):
        self.running = False
        self.state = "Idle"
        self.char_x = None
        self.facing = "left"
        self.calib_x = None
        self.gm_detected = False

class BotEngine:
    def __init__(self, config: ConfigManager):
        self.config = config
        self.window = WindowManager()
        self.detector = CharDetector(self.window)
        self.inp = InputHandler()
        self.repositioner = Repositioner(self.detector, self.inp)
        self.timed = TimedActionManager(self.inp)
        self.macro = MacroPlayer(self.inp)
        self.recorder = MacroRecorder()
        self.patrol = PatrolRunner(self.inp)
        self.gm = GMDetector(self.window)
        self.player_detector = PlayerDetector(self.window)
        self.map_detector = MapChangeDetector(self.window)
        self.apple_count_solver = AppleCountPuzzleSolver()
        self.pick_picture_solver = PickPicturePuzzleSolver()
        self.pick_odd_solver = PickOddPuzzleSolver()
        self.arithmetic_solver = ArithmeticPuzzleSolver()
        self.ring_line_solver = RingLinePuzzleSolver()
        self.alarm = Alarm()
        self.player_alarm = Alarm()
        self.telegram = TelegramNotifier()
        self.telegram.set_command_handler(self._handle_telegram_command)
        self.lie_detector = LieDetectorFlow(self.telegram, self.inp, self.timed._focus_game)
        self.status = Status()
        self.reactor = ReactorSolver(self.inp, self._capture_full_game_frame)
        self.reactor.focus = self.timed._focus_game
        self.reactor.status = lambda text: setattr(self.status, "state", text)
        self._reactor_tried = False  # one auto-solve run per BOT CHECK appearance
        self._thread = None
        self._detect_thread = None
        self._stop_event = threading.Event()
        self._last_attack = 0.0
        self._idle_baseline_x = None
        self._idle_since = time.time()
        self._last_gm_check = 0.0
        self._gm_clear_streak = 0
        self._gm_detect_streak = 0
        self._lie_detector_generation = 0
        self._lie_detector_pending = False
        self._seen_miss_since_trigger = True  # allow the very first trigger unconditionally
        self._last_double_jump = time.time()
        self._double_jump_next_interval = self._roll_double_jump_interval()
        self._attack_held_key = None  # which key (if any) is currently held down for attacking
        self._last_player_check = 0.0
        self._player_alarm_until = 0.0
        self._last_map_check = 0.0
        self._map_change_streak = 0
        self._last_ring_line_check = 0.0
        self._ring_line_last_click = 0.0
        self._ring_line_notified = False
        self._apply_config()

    def _apply_config(self):
        cfg = self.config.data

        self.detector.set_region(cfg["minimap_x"], cfg["minimap_y"], cfg["minimap_w"], cfg["minimap_h"])
        self.detector.r_min = cfg["yellow_r_min"]
        self.detector.g_min = cfg["yellow_g_min"]
        self.detector.b_max = cfg["yellow_b_max"]

        self.player_detector.set_region(cfg["minimap_x"], cfg["minimap_y"], cfg["minimap_w"], cfg["minimap_h"])

        r = self.repositioner
        r.enabled = cfg["reposition_enabled"]
        r.calib_x = cfg["calib_x"]
        r.l_offset = cfg["l_offset"]
        r.r_offset = cfg["r_offset"]
        r.tolerance = cfg["tolerance"]
        r.facing_l_key = cfg["facing_l_key"]
        r.facing_r_key = cfg["facing_r_key"]
        r.preferred_facing = cfg.get("preferred_facing", "right")
        r.snap_facing = cfg.get("snap_facing", True)
        r.simple_reposition = cfg["simple_reposition"]
        r.aux_key = cfg["aux_move_key"]
        r.hold_aux = cfg["hold_aux_key"]

        capture_mode = cfg.get("capture_mode", "normal")
        self.inp.method = {"background": "postmessage", "browser": "cdp"}.get(capture_mode, cfg["input_method"])
        self.inp.cdp_port = cfg.get("cdp_port", 9222)
        self.window.background_capture = capture_mode == "background"
        if self.window.get_target():
            self.inp.hwnd = self.window.get_target()

        self.timed.actions = [TimedAction.from_dict(a) for a in cfg.get("timed_actions", [])]

        if not self.status.running:
            self.macro.load(cfg.get("macro_events", []), cfg.get("macro_duration", 0.0))

        rs = self.reactor
        rs.attack_key = cfg.get("reactor_attack_key", "b") or "b"
        rs.jump_key = cfg.get("reactor_jump_key", "space") or "space"
        rs.left_key = cfg["facing_l_key"]
        rs.right_key = cfg["facing_r_key"]

        p = self.patrol
        p.left_x = cfg.get("patrol_left_x")
        p.right_x = cfg.get("patrol_right_x")
        p.keys = PatrolRunner.parse_keys(cfg.get("patrol_keys", ""))
        p.key_delay = cfg.get("patrol_key_delay", 0.2)
        p.release()
        p.left_key = cfg["facing_l_key"]
        p.right_key = cfg["facing_r_key"]

        self.alarm.volume = cfg.get("alarm_volume", 100) / 100.0
        self.player_alarm.volume = cfg.get("alarm_volume", 100) / 100.0

        self.telegram.token = cfg.get("telegram_token", "")
        self.telegram.chat_id = cfg.get("telegram_chat_id", "")
        self.telegram.cooldown = cfg.get("telegram_cooldown", 30.0)
        if self.telegram.enabled:
            # Listen for chat commands (e.g. /screenshot) even while the bot
            # itself isn't running - not gated behind start()/stop().
            self.telegram.start_polling()

    def start(self):
        if self.status.running:
            return

        self._apply_config()
        self._stop_event.clear()
        self.status.running = True
        self.status.state = "Running"
        self._idle_baseline_x = None
        self._idle_since = time.time()
        self._last_double_jump = time.time()
        self._double_jump_next_interval = self._roll_double_jump_interval()
        self.patrol.reset()
        self.map_detector.reset()
        self._map_change_streak = 0

        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        self._detect_thread = threading.Thread(target=self._detection_loop, daemon=True)
        self._detect_thread.start()

    def stop(self):
        self._stop_event.set()
        self.status.running = False
        self.status.state = "Stopped"
        self.alarm.stop()
        self.player_alarm.stop()
        self._player_alarm_until = 0.0
        self._release_attack_key()

    def _roll_double_jump_interval(self) -> float:
        """Randomize the configured double_jump_interval by +/-
        DOUBLE_JUMP_INTERVAL_JITTER seconds, re-rolled after every jump -
        a perfectly fixed cadence is one of the easier tells for a script,
        so this keeps the gap between jumps from ever being exactly
        the same twice. Floored well above 0 so a small configured
        interval combined with unlucky jitter can't fire jumps back to back."""
        base = self.config.data.get("double_jump_interval", 40.0)
        jitter = random.uniform(-DOUBLE_JUMP_INTERVAL_JITTER, DOUBLE_JUMP_INTERVAL_JITTER)
        return max(1.0, base + jitter)

    def _release_attack_key(self):
        """Let go of the main attack key if it's currently being held down.
        The attack key is held continuously (see the attack branch in
        _loop) rather than tapped, so every other action that needs the
        keyboard (movement, buffs, double jump, idle move, a GM/anti-bot
        pause, stopping) must release it first - otherwise it stays
        physically down underneath whatever key that action presses."""
        if self._attack_held_key is not None:
            self.inp.key_up(self._attack_held_key)
            self._attack_held_key = None

    def _on_map_changed(self):
        """Safety stop: the minimap's map-name text no longer matches the
        baseline snapshot taken when the bot last started, meaning the
        character is now on a different map - could be a legitimate manual
        move, a teleport/kick, or something else entirely. Either way the
        bot has no business continuing to attack/reposition on autopilot in
        a location it never confirmed, so it stops and lets the user decide
        rather than assume it's fine."""
        self.stop()
        self.status.state = "Stopped - map changed"
        if self.telegram.enabled:
            frame = self._capture_full_game_frame()
            self.telegram.send_photo(frame, "Map changed - bot stopped for safety.")

    def idle_countdown(self) -> Optional[float]:
        """Seconds until the next idle move fires, or None if disabled."""
        cfg = self.config.data
        if not cfg.get("idle_move_enabled") or cfg.get("capture_mode", "normal") not in ("normal", "background"):
            return None
        if cfg.get("macro_enabled") and self.macro.has_macro():
            return None
        if cfg.get("patrol_enabled") and self.patrol.ready():
            return None
        remaining = self.config.data["idle_move_every"] - (time.time() - self._idle_since)
        return max(0.0, remaining)

    def calibrate(self) -> Optional[int]:
        x = self.repositioner.calibrate()
        if x is not None:
            self.config.set("calib_x", x)
            self.config.save()
            self.status.calib_x = x
        return x

    def _run_reactor_solver(self, cfg):
        """BOT CHECK reactor: follow the Rune arrow to the statue, hit it,
        enter the arrow sequence. See bot/reactor_solver.py."""
        self._release_attack_key()
        self.macro.interrupt(time.time())
        self.patrol.release()
        prev = self.inp.bg_real_arrows
        # Walking needs real arrow presses in Background mode (see input_handler).
        self.inp.bg_real_arrows = cfg.get("capture_mode", "normal") == "background"
        self.status.state = "Reactor: starting"
        try:
            ok = self.reactor.solve(lambda: self.status.gm_detected and not self._stop_event.is_set(),
                                    timeout=110.0)
        finally:
            self.inp.bg_real_arrows = prev
        pressed = " ".join({"left": "\u2190", "right": "\u2192", "up": "\u2191", "down": "\u2193"}[a]
                           for a in self.reactor.arrows_pressed) or "none"
        if cfg.get("telegram_alert_enabled"):
            frame = self._capture_full_game_frame()
            caption = (f"BOT CHECK reactor auto-solved. Arrows pressed: {pressed}" if ok else
                       f"BOT CHECK reactor NOT solved - please check! Arrows pressed: {pressed}")
            self.telegram.send_photo(frame, caption)

    def _capture_full_game_frame(self):
        rect = self.window.get_client_rect_screen()
        if rect is None:
            return None
        w = rect[2] - rect[0]
        h = rect[3] - rect[1]
        if w <= 0 or h <= 0:
            return None
        return self.window.capture_region(0, 0, w, h)

    def _handle_telegram_command(self, text: str):
        cmd = text.split()[0].lower()
        if cmd == "/screenshot":
            frame = self._capture_full_game_frame()
            self.telegram.send_photo(frame, "Screenshot")

    def _scroll_dialog_target(self, cfg) -> Optional[tuple]:
        """Absolute screen (x, y) to scroll at - a fixed point within the game
        window's client area (0,0 = top-left), or None if there's no window."""
        rect = self.window.get_client_rect_screen()
        if rect is None:
            return None
        return rect[0] + cfg.get("dialog_scroll_x", 840), rect[1] + cfg.get("dialog_scroll_y", 350)

    def _trigger_lie_detector_async(self, cfg):
        """Click+scroll the dialog, capture a single screenshot once it settles,
        then send that screenshot with the poll - all off the main loop thread so
        detection keeps running. Guarded by a generation counter + a pending flag
        so a dialog closing/reopening before this finishes drops the (now stale)
        attempt instead of sending a mismatched screenshot or double-firing."""
        if self.lie_detector._awaiting or self._lie_detector_pending:
            return
        self._seen_miss_since_trigger = False  # require a fresh miss before the next resend
        self._lie_detector_pending = True
        self._lie_detector_generation += 1
        generation = self._lie_detector_generation
        threading.Thread(
            target=self._capture_and_trigger_lie_detector, args=(cfg, generation), daemon=True
        ).start()

    def _select_puzzle_answer(self, option_index, generation, caption) -> bool:
        """Shared select+cleanup+confirm sequence for the puzzle auto-solvers.

        Selects by keyboard (down-arrow `option_index` times, then enter) via
        LieDetectorFlow.auto_solve_puzzle_select - the option list always
        starts with option 1 selected, and this is the exact same mechanism
        an answered Telegram poll already drives (_submit_downs). Replaced an
        earlier mouse-click version, so this no longer needs to know any
        option's on-screen position at all."""
        self.lie_detector.auto_solve_puzzle_select(option_index)
        time.sleep(2.0)
        if generation != self._lie_detector_generation:
            return True
        confirm_frame = self._capture_full_game_frame()
        self.telegram.send_photo(confirm_frame, caption)
        return True

    def _try_apple_count_puzzle(self, cfg, frame, generation) -> bool:
        """The "Count the apples" variant. `frame` is expected to already be
        settled (the click-on-dialog-to-skip-animation step happens once,
        centrally, in `_capture_and_trigger_lie_detector` before any solver
        is tried) - this just reads it."""
        anchor_pos = self.apple_count_solver.locate(frame)
        if anchor_pos is None:
            return False
        count = self.apple_count_solver.count_icons(frame, anchor_pos)
        if count is None:
            return False
        return self._select_puzzle_answer(
            count - 1, generation,
            f"Auto-solved Human Check (counted {count} apples, selected option {count})",
        )

    def _try_pick_picture_puzzle(self, cfg, frame, generation) -> bool:
        """The "click the picture that matches this one" variant. `frame` is
        expected to already be settled (see `_try_apple_count_puzzle`)."""
        anchor_pos = self.pick_picture_solver.locate(frame)
        if anchor_pos is None:
            return False
        match_index = self.pick_picture_solver.find_matching_option(frame, anchor_pos)
        if match_index is None:
            return False
        return self._select_puzzle_answer(
            match_index, generation,
            f"Auto-solved Human Check (matched picture, selected option {match_index + 1})",
        )

    def _try_arithmetic_puzzle(self, cfg, frame, generation) -> bool:
        """The arithmetic (addition/subtraction) variant. `frame` is expected
        to already be settled (see `_try_apple_count_puzzle`)."""
        anchor_pos = self.arithmetic_solver.locate(frame)
        if anchor_pos is None:
            return False
        option_index = self.arithmetic_solver.solve(frame, anchor_pos)
        if option_index is None:
            return False
        return self._select_puzzle_answer(
            option_index, generation,
            "Auto-solved Human Check (arithmetic)",
        )

    def _try_pick_odd_puzzle(self, cfg, frame, generation) -> bool:
        """The "click the ONE picture that is different" variant (no
        reference icon shown - compare the options against each other).
        `frame` is expected to already be settled (see
        `_try_apple_count_puzzle`)."""
        anchor_pos = self.pick_odd_solver.locate(frame)
        if anchor_pos is None:
            return False
        odd_index = self.pick_odd_solver.find_odd_icon(frame, anchor_pos)
        if odd_index is None:
            return False
        return self._select_puzzle_answer(
            odd_index, generation,
            f"Auto-solved Human Check (picked the odd one out, selected option {odd_index + 1})",
        )

    def _try_auto_solve_puzzle(self, cfg, frame, generation) -> bool:
        """If any auto-solvable Human Check variant is in `frame`, solve it and
        send a confirmation screenshot. Returns True iff one fired (so the
        caller can skip everything else for this detection).

        An unexpected exception anywhere in a solver (image-processing/
        classification code, not yet battle-tested against every real-world
        capture) is caught here rather than left to propagate - otherwise it
        would kill this async attempt entirely, skipping both the retry and
        the failure-notification/poll fallback below it, silently leaving the
        dialog unanswered with no safety net at all."""
        if not cfg.get("auto_solve_puzzle_enabled") or frame is None:
            return False
        try:
            if self._try_apple_count_puzzle(cfg, frame, generation):
                return True
            if self._try_pick_picture_puzzle(cfg, frame, generation):
                return True
            if self._try_pick_odd_puzzle(cfg, frame, generation):
                return True
            if self._try_arithmetic_puzzle(cfg, frame, generation):
                return True
        except Exception:
            import traceback
            traceback.print_exc()
        return False

    def _locate_puzzle_anchor(self, frame):
        """Check each of the 4 auto-solvable dialog types' anchors against
        `frame`, in the same order `_try_auto_solve_puzzle` tries them.
        Returns (anchor_pos, label) for whichever one matches, or (None,
        None) if none do - used to report what the puzzle type actually was
        (e.g. for the failure notification). Not used for click positioning
        - see `_locate_dialog_box`, which doesn't need to know the type."""
        if frame is None:
            return None, None
        pos = self.apple_count_solver.locate(frame)
        if pos is not None:
            return pos, "apple counting"
        pos = self.pick_picture_solver.locate(frame)
        if pos is not None:
            return pos, "pick-the-picture"
        pos = self.pick_odd_solver.locate(frame)
        if pos is not None:
            return pos, "pick-the-odd-one-out"
        pos = self.arithmetic_solver.locate(frame)
        if pos is not None:
            return pos, "arithmetic"
        return None, None

    @staticmethod
    def _locate_dialog_box(frame) -> Optional[Tuple[int, int, int, int]]:
        """Find the Human Check dialog's own near-white background panel,
        independent of which of the 4 puzzle types it turns out to be -
        its width is a far more reliable signature than its position (see
        the module comment). Returns (x, y, w, h) in frame-relative pixels,
        or None if no blob matching the expected size showed up (e.g. this
        wasn't actually one of these dialogs, or the frame is stale/blank)."""
        if frame is None:
            return None
        frame_bgr = np.ascontiguousarray(frame[:, :, :3])
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        mask = (gray > DIALOG_BOX_BRIGHTNESS_MIN).astype(np.uint8)
        n, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        candidates = [
            i for i in range(1, n)
            if DIALOG_BOX_MIN_WIDTH <= stats[i, cv2.CC_STAT_WIDTH] <= DIALOG_BOX_MAX_WIDTH
            and stats[i, cv2.CC_STAT_HEIGHT] >= DIALOG_BOX_MIN_HEIGHT
        ]
        if not candidates:
            return None
        best = max(candidates, key=lambda i: stats[i, cv2.CC_STAT_AREA])
        x, y, w, h = stats[best, cv2.CC_STAT_LEFT], stats[best, cv2.CC_STAT_TOP], \
            stats[best, cv2.CC_STAT_WIDTH], stats[best, cv2.CC_STAT_HEIGHT]
        return int(x), int(y), int(w), int(h)

    def _check_ring_line_puzzle(self, cfg):
        """Scan for the "click the line through the ring" Verification
        dialog and click the answer directly - independent of the Human
        Check pipeline above (see RING_LINE_CHECK_INTERVAL for why). Gated
        on the same auto_solve_puzzle_enabled toggle as the other 4
        auto-solvers.

        Unlike those, a wrong click here visibly costs one of only 3
        attempts, so this never guesses: if the ring or the line through it
        isn't confidently identified, it just alerts once (rather than
        every tick) via Telegram so a human can solve it manually, the same
        safety-net role _notify_auto_solve_failed plays for the other
        puzzle types."""
        if not cfg.get("auto_solve_puzzle_enabled"):
            return
        frame = self._capture_full_game_frame()
        anchor_pos = self.ring_line_solver.locate(frame)
        if anchor_pos is None:
            self._ring_line_notified = False
            return

        if time.time() - self._ring_line_last_click < RING_LINE_CLICK_COOLDOWN:
            return

        point = self.ring_line_solver.find_click_point(frame, anchor_pos)
        if point is None:
            if not self._ring_line_notified and self.telegram.enabled:
                self._ring_line_notified = True
                self.telegram.send_photo(
                    frame,
                    "Verification check detected (click the line through the ring), but "
                    "couldn't confidently tell which line - please solve it manually.",
                )
            return

        rect = self.window.get_client_rect_screen()
        if rect is None:
            return
        px, py = point
        self.timed._focus_game()
        self.inp.click_at(rect[0] + px, rect[1] + py)
        self._ring_line_last_click = time.time()
        self._ring_line_notified = False

        if self.telegram.enabled:
            time.sleep(0.5)
            confirm_frame = self._capture_full_game_frame()
            self.telegram.send_photo(confirm_frame, "Auto-solved Verification check (clicked the line through the ring)")

    def _notify_auto_solve_failed(self, frame, puzzle_type: str):
        if not self.telegram.enabled:
            return
        self.telegram.send_photo(
            frame,
            f"Auto-solve failed to answer the '{puzzle_type}' Human Check - sending the poll as a fallback.",
        )

    def _capture_and_trigger_lie_detector(self, cfg, generation):
        try:
            frame = self.gm.last_frame
            rect = self.window.get_client_rect_screen()
            if rect is None:
                return

            # Click on the dialog's own near-white background, near its top,
            # BEFORE knowing which (if any) of the 4 known puzzle types this
            # is - this alone skips/completes the instruction text's
            # typewriter animation, the same way clicking anywhere on the
            # dialog does. Finding the box this way (instead of via a
            # solver-specific anchor + per-solver click offset, the old
            # approach) sidesteps a real bug: the box's background renders
            # immediately while only the TEXT animates in, so this can be
            # done right away without waiting on a solver-specific anchor
            # that requires the (still-animating) text to already be
            # readable. See `_locate_dialog_box` for why this doesn't need
            # to know the puzzle type at all.
            box = None
            for _ in range(4):
                box = self._locate_dialog_box(frame)
                if box is not None:
                    break
                time.sleep(0.3)
                if generation != self._lie_detector_generation:
                    return
                settled = self._capture_full_game_frame()
                if settled is not None:
                    frame = settled

            # Only ever scan for/solve one of the 4 known puzzle types AFTER
            # the click above has actually happened, never on a frame that
            # was never clicked - reading the equation/icons before that
            # click has had a chance to force a full render risks a
            # confidently-wrong answer (e.g. reading a 2nd multi-step
            # question mid-transition from the 1st), which is worse than
            # just missing the auto-solve window and falling back to the
            # generic dialog handling below.
            anchor_pos, puzzle_type = None, None
            if box is not None:
                bx, by, bw, bh = box
                text_x = rect[0] + bx + bw // 2
                text_y = rect[1] + by + DIALOG_BOX_CLICK_MARGIN
                self.timed._focus_game()
                self.inp.click_at(text_x, text_y)
                time.sleep(1.0)
                if generation != self._lie_detector_generation:
                    return
                settled = self._capture_full_game_frame()
                if settled is not None:
                    frame = settled

                anchor_pos, puzzle_type = self._locate_puzzle_anchor(frame)
                if anchor_pos is None:
                    # The box click above should already have forced a full
                    # render on the very next capture, so this is just a
                    # safety net (e.g. a slower click registration) rather
                    # than the primary wait - poll a few more times before
                    # concluding this isn't one of the 4 known types.
                    for _ in range(3):
                        time.sleep(0.5)
                        if generation != self._lie_detector_generation:
                            return
                        settled = self._capture_full_game_frame()
                        if settled is not None:
                            frame = settled
                        anchor_pos, puzzle_type = self._locate_puzzle_anchor(frame)
                        if anchor_pos is not None:
                            break

            if anchor_pos is not None:
                # Give the user visibility into every occurrence (not just
                # ones auto-solve fails on) - send the normal screenshot+poll
                # now, before auto-solve tries to answer it directly.
                if cfg.get("auto_solve_puzzle_enabled") or cfg.get("telegram_alert_enabled"):
                    self.lie_detector.trigger([frame])
                    if generation != self._lie_detector_generation:
                        return
                    if cfg.get("auto_solve_puzzle_enabled"):
                        # About to answer this directly below - close the
                        # poll just sent (it was for visibility only) so it
                        # can't be double-answered, and so it doesn't block
                        # the auto-solver's own selection just below
                        # (auto_solve_puzzle_select no-ops while a poll is
                        # still awaiting an answer).
                        self.lie_detector.cancel()

                if self._try_auto_solve_puzzle(cfg, frame, generation):
                    return

                # A failed solve (anchor matched, but the equation/icons/
                # options couldn't be read) can still just mean the dialog's
                # content wasn't fully rendered yet - e.g. a 2nd multi-step
                # question with more text and less settle time than usual,
                # or background/postmessage input mode, where the click
                # above to skip the typewriter animation is a silent no-op
                # (click_at does nothing under postmessage), so rendering can
                # only finish by waiting it out. _try_auto_solve_puzzle only
                # ever presses keys on a successful solve, so retrying here
                # can't double-answer anything - give it a few more chances
                # on a fresher capture before giving up.
                for _ in range(4):
                    time.sleep(0.7)
                    if generation != self._lie_detector_generation:
                        return
                    settled = self._capture_full_game_frame()
                    if settled is not None:
                        frame = settled
                    if self._try_auto_solve_puzzle(cfg, frame, generation):
                        return

                if cfg.get("auto_solve_puzzle_enabled"):
                    self._notify_auto_solve_failed(frame, puzzle_type)
                    # The poll sent above was closed right before this attempt
                    # (see the cancel() above) since auto-solve was expected to
                    # answer directly - since it couldn't, re-open a fresh one
                    # so the user actually has a working fallback to answer,
                    # instead of pointing them at an already-closed poll.
                    self.lie_detector.trigger([frame])
                return

            # None of the 4 known anchors matched - could be an older/other
            # dialog type (e.g. the numbered "1st option".."8th option" list)
            # whose options don't all fit on screen without scrolling.
            can_scroll = cfg.get("dialog_scroll_enabled", True) and self.inp.method not in ("postmessage", "cdp")
            target = self._scroll_dialog_target(cfg) if can_scroll else None
            if target is not None:
                self.inp.scroll_at(target[0], target[1], cfg.get("dialog_scroll_notches", 12))
                # Give the in-game scroll animation time to actually finish before
                # capturing, otherwise the screenshot shows a mid-scroll, half-settled
                # state.
                time.sleep(cfg.get("dialog_scroll_delay", 2.0))
                if generation != self._lie_detector_generation:
                    return  # dialog closed/reopened while scrolling - stale, drop it
                frame = self._capture_full_game_frame()
            if generation != self._lie_detector_generation:
                return

            if cfg.get("telegram_alert_enabled"):
                self.lie_detector.trigger([frame])
        except Exception:
            import traceback
            traceback.print_exc()
            # Last-resort safety net: something unexpected broke outside the
            # solvers themselves (scrolling, capturing, etc.) - still try to
            # give the user a way to respond via the normal poll, rather than
            # leaving the dialog completely unanswered with nothing sent at
            # all (which would otherwise leave the bot stuck paused on a
            # check no one - human or auto-solver - ever got a chance to
            # answer).
            try:
                if cfg.get("auto_solve_puzzle_enabled") or cfg.get("telegram_alert_enabled"):
                    self.lie_detector.trigger([self.gm.last_frame])
            except Exception:
                traceback.print_exc()
        finally:
            self._lie_detector_pending = False

    def _detection_loop(self):
        """Runs the anti-bot banner and player-marker scans on their own thread,
        decoupled from the action loop below. Both involve a screen capture plus
        several template matches, which can take long enough on slower hardware
        to noticeably stall attack/reposition timing if run inline with it - this
        keeps that cost from ever blocking the action loop, regardless of how slow
        a scan is on any given machine."""
        cfg = self.config.data

        try:
            while not self._stop_event.is_set():
                t0 = time.time()

                if not self.window.is_valid():
                    time.sleep(0.5)
                    continue

                # Poll faster while a check is currently up: this makes cancel() close the
                # poll promptly once the dialog actually clears, and makes a resend for a
                # fresh dialog prompt happen without delay once the flow goes idle again.
                check_interval = GM_CHECK_INTERVAL_ACTIVE if self.status.gm_detected else GM_CHECK_INTERVAL
                if cfg.get("gm_alarm_enabled") and t0 - self._last_gm_check >= check_interval:
                    self._last_gm_check = t0
                    detected_now = self.gm.check()
                    if detected_now:
                        self._gm_clear_streak = 0
                        self._gm_detect_streak += 1
                        self.status.gm_detected = True
                    else:
                        self._gm_detect_streak = 0
                        self._gm_clear_streak += 1
                        # Raw (undebounced) signal that the dialog visually went away at least
                        # once, even just for a single tick - required before a resend is
                        # allowed (see below). Deliberately NOT gated behind the slower 3-tick
                        # GM_CLEAR_CONFIRM_TICKS debounce: requiring a fully confirmed close
                        # first would miss a close+reopen that happens faster than that debounce
                        # window, which is exactly the failure mode this is avoiding.
                        self._seen_miss_since_trigger = True
                        if self._gm_clear_streak >= GM_CLEAR_CONFIRM_TICKS:
                            self.status.gm_detected = False
                        # else: a single miss is likely just a mid-render frame, not treated
                        # as a real close yet - keep the existing gm_detected/poll state.

                    if self.status.gm_detected:
                        # Gated on _gm_detect_streak (not the very first tick) so a lone
                        # false-positive blip rings the alarm for a moment with nothing to show
                        # for it in Telegram - the pause/PAUSED state above still reacts
                        # instantly regardless, since staying cautious on an unconfirmed hit is
                        # the safe default even if it turns out to be nothing.
                        if self._gm_detect_streak >= GM_TRIGGER_CONFIRM_TICKS:
                            self.alarm.start()
                        # _trigger_lie_detector_async no-ops while a poll/answer is already in
                        # flight, and re-arms itself the instant it's answered. Gated on
                        # _gm_detect_streak (unlike the alarm/pause above, which react on the
                        # very first tick) so a lone false-positive blip can't fire a bogus new
                        # poll on its own.
                        if self._gm_detect_streak >= GM_TRIGGER_CONFIRM_TICKS and (
                            cfg.get("auto_solve_puzzle_enabled")
                            # Also required for the plain Telegram-poll path (no auto-solve), so a
                            # resend only happens once the dialog has actually been seen to go
                            # away (even briefly) since the last poll - avoids re-pinging a human
                            # about the same still-open dialog just because they already answered
                            # it while it kept showing. Auto-solve doesn't have that concern - a
                            # multi-step check (e.g. the 2nd Human Check question) can replace one
                            # step with the next without ever registering as absent in between on
                            # slower hardware, which would otherwise leave it permanently stuck
                            # waiting for a "miss" that never comes.
                            or (cfg.get("telegram_alert_enabled") and self._seen_miss_since_trigger)
                        ):
                            self._trigger_lie_detector_async(cfg)
                    else:
                        self.alarm.stop()
                        self.lie_detector.cancel()
                        self._lie_detector_generation += 1  # drop any still-pending capture

                if cfg.get("player_detect_enabled") and t0 - self._last_player_check >= PLAYER_CHECK_INTERVAL:
                    self._last_player_check = t0
                    if self.player_detector.check():
                        if self._player_alarm_until == 0.0:
                            self.player_alarm.start()
                        # Extends the ring window while the player stays visible, instead of
                        # going silent after 3s with the threat still on screen.
                        self._player_alarm_until = t0 + cfg.get("player_alarm_duration", 3.0)

                if self._player_alarm_until and t0 >= self._player_alarm_until:
                    self.player_alarm.stop()
                    self._player_alarm_until = 0.0

                if cfg.get("map_change_detect_enabled", True) and t0 - self._last_map_check >= MAP_CHECK_INTERVAL:
                    self._last_map_check = t0
                    if self.map_detector.baseline is None:
                        # First tick after start() (or after a capture failure) -
                        # establish what "the current map" looks like before any
                        # comparison can happen.
                        self.map_detector.set_baseline()
                    elif self.map_detector.changed():
                        self._map_change_streak += 1
                        if self._map_change_streak >= MAP_CHANGE_CONFIRM_TICKS:
                            self._on_map_changed()
                            continue
                    else:
                        self._map_change_streak = 0

                if t0 - self._last_ring_line_check >= RING_LINE_CHECK_INTERVAL:
                    self._last_ring_line_check = t0
                    self._check_ring_line_puzzle(cfg)

                time.sleep(0.05)
        except Exception:
            import traceback
            traceback.print_exc()
        finally:
            self.alarm.stop()
            self.player_alarm.stop()

    def _loop(self):
        cfg = self.config.data
        tick = 0.05

        try:
            while not self._stop_event.is_set():
                t0 = time.time()

                if not self.window.is_valid():
                    self.status.state = "No window"
                    self._release_attack_key()
                    self.macro.interrupt(time.time())
                    self.patrol.release()
                    time.sleep(0.5)
                    continue

                if not self.status.gm_detected:
                    self._reactor_tried = False
                elif cfg.get("reactor_solver_enabled") and not self._reactor_tried:
                    self._reactor_tried = True
                    self._run_reactor_solver(cfg)
                    continue

                if self.status.gm_detected or self.lie_detector._awaiting:
                    # Also stays paused while a Lie Detector answer is still in flight
                    # (e.g. mid-exchange on "2 Actions" or "Others"), even if the check's
                    # on-screen banner itself has already cleared - so normal play doesn't
                    # resume out from under a reply you haven't finished sending yet.
                    self.status.state = "GM / ANTI-BOT CHECK - PAUSED"
                    self._release_attack_key()
                    self.macro.interrupt(time.time())
                    self.patrol.release()
                    time.sleep(0.2)
                    continue

                # Background mode: arrows for Patrol / Repositioning / Idle move
                # are sent as real presses (the game ignores posted arrows for walking).
                self.inp.bg_real_arrows = cfg.get("capture_mode", "normal") == "background" and (
                    (bool(cfg.get("patrol_enabled")) and self.patrol.ready())
                    or bool(cfg.get("reposition_enabled")) or bool(cfg.get("idle_move_enabled")))
                char_x = self.detector.detect_char_x()
                self.status.char_x = char_x
                self.status.facing = self.repositioner.current_facing
                self.status.calib_x = self.repositioner.calib_x

                if cfg.get("patrol_enabled") and self.patrol.ready():
                    # Position-based macro: like the recorded one below it
                    # replaces attack/reposition/idle move/double jump, and
                    # buffs still interrupt it.
                    if self.timed.any_ready():
                        self.status.state = "Buffing"
                        self.patrol.release()
                        self.timed.check_and_execute()
                        continue
                    if char_x is None and self.window.background_capture and self.window.is_minimized():
                        # The minimap can't be read while minimized - don't
                        # walk blind; wait for the window to be restored.
                        self.patrol.release()
                        self.status.state = "Patrol paused: game minimized (restore it; it can stay behind other windows)"
                        time.sleep(0.5)
                        continue
                    if cfg.get("capture_mode", "normal") == "normal":
                        self.timed._focus_game()
                    wait = self.patrol.step(char_x)
                    held = f" (holding {self.patrol.held})" if self.patrol.held else ""
                    self.status.state = f"Patrolling x={char_x}{held}"
                    time.sleep(wait)
                    continue

                if cfg.get("macro_enabled") and self.macro.has_macro():
                    # The recorded macro replaces attacking, repositioning,
                    # idle move and double jump entirely - it's the user's
                    # own movement/attack routine. Buffs still interrupt it.
                    if self.timed.any_ready():
                        self.status.state = "Buffing"
                        self.macro.interrupt(time.time())
                        self.timed.check_and_execute()
                        continue
                    if cfg.get("capture_mode", "normal") == "normal":
                        self.timed._focus_game()
                    self.status.state = "Playing macro"
                    wait = self.macro.step(time.time())
                    time.sleep(min(max(wait, 0.0), tick))
                    continue

                if cfg["idle_move_enabled"] and cfg.get("capture_mode", "normal") in ("normal", "background"):
                    now = time.time()
                    if char_x is not None:
                        if self._idle_baseline_x is None or abs(char_x - self._idle_baseline_x) >= 1:
                            self._idle_baseline_x = char_x
                            self._idle_since = now

                    if now - self._idle_since >= cfg["idle_move_every"]:
                        self.status.state = "Idle Move"
                        self._release_attack_key()
                        self.timed._focus_game()
                        r = self.repositioner
                        idle_key = r.facing_r_key if r.preferred_facing == "right" else r.facing_l_key
                        self.inp.key_press(idle_key, 0.5)
                        self._idle_baseline_x = None
                        self._idle_since = now
                        self._last_attack = time.time()
                        continue

                if cfg.get("double_jump_enabled") and \
                        time.time() - self._last_double_jump >= self._double_jump_next_interval:
                    self.status.state = "Double Jump"
                    self._release_attack_key()
                    if cfg.get("capture_mode", "normal") == "normal":
                        self.timed._focus_game()
                    self.inp.key_press("space", 0.05)
                    time.sleep(0.15)
                    self.inp.key_press("space", 0.05)
                    self._last_double_jump = time.time()
                    self._double_jump_next_interval = self._roll_double_jump_interval()
                    self._last_attack = time.time()
                    continue

                if self.timed.any_ready():
                    self.status.state = "Buffing"
                    self._release_attack_key()
                    self.timed.check_and_execute()
                    continue

                if cfg.get("capture_mode", "normal") in ("normal", "background"):
                    direction = self.repositioner.check_direction()
                    if direction and not self.repositioner.is_repositioning:
                        self.status.state = f"Repositioning {direction}"
                        self._release_attack_key()
                        self.repositioner.do_reposition(direction)
                        continue

                if time.time() - self._last_attack >= cfg["attack_interval"]:
                    if cfg.get("capture_mode", "normal") == "normal":
                        self.timed._focus_game()
                    attack_key = cfg["attack_key"]
                    if cfg.get("attack_mode", "hold") == "tap":
                        self._release_attack_key()
                        self.inp.key_press(attack_key, 0.05)
                    else:
                        # Held down rather than tapped - some attack skills need the
                        # key to stay physically down to keep hitting/channeling.
                        # A synthetic key-down is a one-shot event, not a simulated
                        # physically-held key, so Windows never generates the
                        # repeated WM_KEYDOWN messages a real hold produces - and
                        # some games key their attack off that repeat signal, not
                        # just raw key state. So key-down is re-sent every tick
                        # while attacking (never interleaved with a key-up, so it
                        # still reads as one continuous hold) instead of once.
                        if self._attack_held_key != attack_key:
                            self._release_attack_key()
                            self._attack_held_key = attack_key
                        self.inp.key_down(attack_key)
                    self._last_attack = time.time()
                    self.status.state = "Attacking"

                elapsed = time.time() - t0
                remaining = tick - elapsed
                if remaining > 0:
                    time.sleep(remaining)
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.status.state = f"Error: {e}"
        finally:
            self._release_attack_key()
            self.macro.stop()
            self.patrol.release()
            self.inp.bg_real_arrows = False
            self.alarm.stop()
            if not self.status.state.startswith("Error"):
                self.status.state = "Stopped"
            self.status.running = False
