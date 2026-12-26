import json
import os
import sys
from typing import List, Optional

DEFAULT_CONFIG = {
    "capture_mode": "normal",  # "normal" (SendInput), "background" (PostMessage), or "browser" (Chrome DevTools Protocol)
    "cdp_port": 9222,  # Chrome --remote-debugging-port, used by "browser" capture mode
    "attack_key": "f10",
    "attack_interval": 0.15,
    "attack_mode": "hold",  # "hold" (key stays down) or "tap" (a short press each interval)
    "reposition_enabled": True,
    "calib_x": None,
    "minimap_x": 5,
    "minimap_y": 68,
    "minimap_w": 150,
    "minimap_h": 190,
    "yellow_r_min": 200,
    "yellow_g_min": 200,
    "yellow_b_max": 80,
    "l_offset": 5,
    "r_offset": 5,
    "tolerance": 2,
    "facing_l_key": "left",
    "facing_r_key": "right",
    "preferred_facing": "right",
    "snap_facing": True,
    "simple_reposition": True,
    "aux_move_key": "a",
    "hold_aux_key": False,
    "idle_move_enabled": True,
    "idle_move_every": 30.0,
    "idle_move_hold": 0.3,
    "double_jump_enabled": False,
    "double_jump_interval": 40.0,
    "player_detect_enabled": False,
    "player_alarm_duration": 3.0,
    "map_change_detect_enabled": True,
    "dialog_scroll_enabled": True,
    "dialog_scroll_x": 810,
    "dialog_scroll_y": 286,
    "dialog_scroll_notches": 12,
    "dialog_scroll_delay": 2.0,
    "timed_actions": [],
    "macro_enabled": False,
    "macro_events": [],  # recorded [t, key, is_down] events, see bot/macro.py
    "macro_duration": 0.0,
    "patrol_enabled": False,  # position-based macro, see bot/patrol.py
    "patrol_left_x": None,
    "patrol_right_x": None,
    "patrol_keys": "space,a,c",
    "patrol_key_delay": 0.2,
    "reactor_solver_enabled": False,  # auto-solve the BOT CHECK reactor, see bot/reactor_solver.py
    "reactor_attack_key": "b",  # regular attack, to hit the reactor
    "reactor_jump_key": "space",
    "input_method": "sendinput",
    "check_interval": 0.5,
    "gm_alarm_enabled": True,
    "alarm_volume": 100,
    "telegram_alert_enabled": True,
    "telegram_token": "",
    "telegram_chat_id": "",
    "telegram_cooldown": 30.0,
    "auto_solve_puzzle_enabled": False,
}

def _config_path():
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(sys.executable), "config.json")
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.json")

CONFIG_FILE = _config_path()

class ConfigManager:
    def __init__(self):
        self.data = dict(DEFAULT_CONFIG)
        self.load()

    def load(self):
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r") as f:
                    saved = json.load(f)
                for key in DEFAULT_CONFIG:
                    if key in saved:
                        self.data[key] = saved[key]
            except Exception:
                return None
        return None

    def save(self):
        try:
            with open(CONFIG_FILE, "w") as f:
                json.dump(self.data, f, indent=2)
        except Exception:
            return None

    def get(self, key: str):
        return self.data.get(key, DEFAULT_CONFIG.get(key))

    def set(self, key: str, value):
        self.data[key] = value

    def get_timed_actions(self) -> List[dict]:
        return self.data.get("timed_actions", [])

    def set_timed_actions(self, actions: List[dict]):
        self.data["timed_actions"] = actions
