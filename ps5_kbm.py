#!/usr/bin/env python3
"""
PS5 KBM - Klavye/Mouse ile PS5 oynama
Remote Play protokolü üzerinden controller input gönderir.
Video stream almaz, sadece input kanalını kullanır.

Kullanım: sudo /home/karyapoyraz/ps5-kbm/venv/bin/python3 ps5_kbm.py
"""

import asyncio
import time
import json
import sys
import threading
from pathlib import Path

import evdev
from evdev import ecodes

from pyremoteplay import RPDevice
from pyremoteplay.profile import Profiles
import ctypes

# Load C extension
_LIB_PATH = Path(__file__).parent / "fast_stick.so"
_fast = None
if _LIB_PATH.exists():
    _fast = ctypes.CDLL(str(_LIB_PATH))
    _fast.fast_stick_update.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_double), ctypes.POINTER(ctypes.c_double)]
    _fast.fast_stick_update.restype = None
    _fast.fast_stick_set_params.argtypes = [ctypes.c_double]*6
    _fast.fast_stick_set_params.restype = None
    print("[PERF] C extension yuklu")
else:
    print("[PERF] C extension yok, Python fallback")


# ============================================================
# Config
# ============================================================
PS5_IP = ""      # keymap.json'dan okunur
PSN_USER = ""    # keymap.json'dan okunur

CONFIG_FILE = Path(__file__).parent / "keymap.json"

DEFAULT_KEYMAP = {
    # Movement - WASD -> Left Stick
    "move_up": "KEY_W",
    "move_down": "KEY_S",
    "move_left": "KEY_A",
    "move_right": "KEY_D",

    # Mouse sensitivity (lower = faster aim)
    "mouse_sensitivity": 8.0,

    # Buttons
    "cross": "KEY_SPACE",
    "circle": "KEY_C",
    "triangle": "KEY_E",
    "square": "KEY_R",
    "l1": "KEY_Q",
    "r1": "BTN_LEFT",
    "l2": "BTN_RIGHT",
    "r2": "BTN_LEFT",
    "options": "KEY_ESC",
    "share": "KEY_TAB",
    "ps": "KEY_HOME",
    "l3": "KEY_LEFTSHIFT",
    "r3": "KEY_V",
    "touchpad": "KEY_M",
    "up": "KEY_UP",
    "down": "KEY_DOWN",
    "left": "KEY_LEFT",
    "right": "KEY_RIGHT",
}


def load_keymap():
    if CONFIG_FILE.exists():
        with open(CONFIG_FILE) as f:
            return json.load(f)
    with open(CONFIG_FILE, 'w') as f:
        json.dump(DEFAULT_KEYMAP, f, indent=2)
    return DEFAULT_KEYMAP


# ============================================================
# Input State
# ============================================================
class InputState:
    def __init__(self):
        self.lock = threading.Lock()
        # Sticks (-1.0 to 1.0)
        self.lx = 0.0
        self.ly = 0.0
        # Mouse accumulator (raw input)
        self.mouse_dx = 0.0
        self.mouse_dy = 0.0
        # Remainder tracking (subpixel precision)
        self.remainder_x = 0.0
        self.remainder_y = 0.0
        # Output + hold
        self.rx_out = 0.0
        self.ry_out = 0.0
        self._last_mouse_move = 0
        # WASD keys
        self.key_w = False
        self.key_s = False
        self.key_a = False
        self.key_d = False
        # Buttons currently pressed
        self.pressed_buttons = set()

    def update_left_stick(self):
        x = 0.0
        y = 0.0
        if self.key_a: x -= 1.0
        if self.key_d: x += 1.0
        if self.key_w: y -= 1.0
        if self.key_s: y += 1.0
        # Normalize diagonal
        if x != 0 and y != 0:
            x *= 0.707
            y *= 0.707
        self.lx = x
        self.ly = y

    def consume_mouse(self, sensitivity):
        raw_x = int(self.mouse_dx)
        raw_y = int(self.mouse_dy)
        self.mouse_dx = 0.0
        self.mouse_dy = 0.0
        if _fast:
            # v3 params: sens, multiplier, deadzone, exponent, min_cutoff, hold_ms
            _fast.fast_stick_set_params(
                ctypes.c_double(sensitivity),  # sensitivity
                ctypes.c_double(0.3),          # multiplier
                ctypes.c_double(0.07),         # deadzone
                ctypes.c_double(0.39),         # exponent (GIMX optimal)
                ctypes.c_double(1.0),          # 1-Euro min_cutoff
                ctypes.c_double(6.0),          # hold_ms
            )
            rx = ctypes.c_double(0)
            ry = ctypes.c_double(0)
            _fast.fast_stick_update(raw_x, raw_y, ctypes.byref(rx), ctypes.byref(ry))
            return rx.value, ry.value
        return 0.0, 0.0


class InputReader:
    def __init__(self, state, keymap):
        self.state = state
        self.keymap = keymap
        self.running = False
        self._build_lut()

    def _build_lut(self):
        self.button_lut = {}  # evdev code -> button name
        self.move_lut = {}    # evdev code -> attr name

        button_names = [
            "cross", "circle", "triangle", "square",
            "l1", "r1", "l2", "r2",
            "options", "share", "ps", "l3", "r3",
            "touchpad", "up", "down", "left", "right"
        ]
        move_map = {
            "move_up": "key_w",
            "move_down": "key_s",
            "move_left": "key_a",
            "move_right": "key_d",
        }

        for btn in button_names:
            key_name = self.keymap.get(btn, "")
            if key_name and hasattr(ecodes, key_name):
                code = getattr(ecodes, key_name)
                # Handle duplicate mappings (r2 and r1 both BTN_LEFT)
                if code not in self.button_lut:
                    self.button_lut[code] = []
                self.button_lut[code].append(btn)

        for action, attr in move_map.items():
            key_name = self.keymap.get(action, "")
            if key_name and hasattr(ecodes, key_name):
                code = getattr(ecodes, key_name)
                self.move_lut[code] = attr

    def find_devices(self):
        devices = [evdev.InputDevice(path) for path in evdev.list_devices()]
        result = []
        for dev in devices:
            caps = dev.capabilities()
            is_kb = ecodes.EV_KEY in caps and ecodes.KEY_A in caps.get(ecodes.EV_KEY, [])
            is_mouse = ecodes.EV_REL in caps and ecodes.REL_X in caps.get(ecodes.EV_REL, [])
            if is_kb or is_mouse:
                result.append(dev)
                dtype = "Klavye" if is_kb else "Mouse"
                print(f"[INPUT] {dtype}: {dev.name} ({dev.path})")
        return result

    def _read_device(self, device):
        try:
            for event in device.read_loop():
                if not self.running:
                    break
                if event.type == ecodes.EV_KEY:
                    self._handle_key(event)
                elif event.type == ecodes.EV_REL:
                    self._handle_mouse(event)
        except OSError:
            print(f"[INPUT] Cihaz kayboldu: {device.name}")

    def _handle_key(self, event):
        pressed = event.value > 0
        with self.state.lock:
            # Movement keys
            if event.code in self.move_lut:
                setattr(self.state, self.move_lut[event.code], pressed)
                self.state.update_left_stick()

            # Buttons
            if event.code in self.button_lut:
                for btn in self.button_lut[event.code]:
                    if pressed:
                        self.state.pressed_buttons.add(btn)
                    else:
                        self.state.pressed_buttons.discard(btn)

    def _handle_mouse(self, event):
        with self.state.lock:
            if event.code == ecodes.REL_X:
                self.state.mouse_dx += event.value
            elif event.code == ecodes.REL_Y:
                self.state.mouse_dy += event.value

    def start(self):
        devices = self.find_devices()
        if not devices:
            print("[INPUT] HATA: Cihaz bulunamadi!")
            return False

        self.running = True
        for dev in devices:
            try:
                dev.grab()
                print(f"[INPUT] Grab: {dev.name}")
            except OSError:
                print(f"[INPUT] Grab yapilamadi: {dev.name}")
            t = threading.Thread(target=self._read_device, args=(dev,), daemon=True)
            t.start()
        return True

    def stop(self):
        self.running = False


# ============================================================
# Main
# ============================================================
async def main():
    print("=" * 50)
    print("  PS5 KBM - Remote Play Controller")
    print("=" * 50)

    keymap = load_keymap()
    sensitivity = keymap.get("mouse_sensitivity", 8.0)

    global PS5_IP, PSN_USER
    PS5_IP = keymap.get("ps5_ip", PS5_IP)
    PSN_USER = keymap.get("psn_user", PSN_USER)
    if not PS5_IP or not PSN_USER:
        print("[HATA] keymap.json'a ps5_ip ve psn_user ekleyin!")
        return

    print(f"[CONFIG] Sensitivity: {sensitivity}")

    state = InputState()
    reader = InputReader(state, keymap)

    # Connect to PS5
    print(f"[PS5] Baglaniliyor: {PS5_IP}...")
    device = RPDevice(PS5_IP)
    device.get_status()

    if not device.is_on:
        print("[PS5] PS5 kapalı, uyandırılıyor...")
        device.wakeup(PSN_USER)
        if not await device.async_wait_for_wakeup():
            print("[PS5] HATA: PS5 uyandiramadi!")
            return

    print(f"[PS5] {device.host_name} - {device.status_name}")

    # Create session without video receiver
    profiles = Profiles.load()
    session = device.create_session(
        PSN_USER,
        profiles=profiles,
        receiver=None,
        resolution="360p",
        fps="low",
        quality="default",
    )

    if not session:
        print(f"[PS5] HATA: Session olusturulamadi!")
        return

    if not await device.connect():
        print(f"[PS5] HATA: Baglanti basarisiz: {device.session.error if device.session else 'unknown'}")
        return

    if not await device.async_wait_for_session(timeout=15):
        print("[PS5] HATA: Session timeout!")
        return

    print("[PS5] Baglandi!")

    # Controller — worker thread'i başlatmıyoruz, kendimiz sabit rate ile göndereceğiz
    controller = device.controller
    # Session zaten controller'ı bağladı, tekrar connect çağırmıyoruz

    # Start input reading
    if not reader.start():
        print("[INPUT] HATA: Input baslatılamadı!")
        device.disconnect()
        return

    print("\n[OK] Oynamaya basla! Cikis: Ctrl+C\n")
    print("[MAPPING]")
    for k, v in keymap.items():
        if k != "mouse_sensitivity":
            print(f"  {v:20s} -> {k}")
    print()

    # Main loop
    interval = 1.0 / 125
    from pyremoteplay.stream_packets import FeedbackHeader
    from pyremoteplay.controller import StickState
    prev_buttons = set()
    prev_lx = 0.0
    prev_ly = 0.0
    last_reload = time.time()

    try:
        while device.connected:
            # Hot-reload sensitivity from keymap.json every 2s
            now_t = time.time()
            if now_t - last_reload > 2.0:
                last_reload = now_t
                try:
                    with open(CONFIG_FILE) as f:
                        _cfg = json.load(f)
                    new_sens = _cfg.get("mouse_sensitivity", sensitivity)
                    if new_sens != sensitivity:
                        sensitivity = new_sens
                        print(f"[HOT-RELOAD] Sensitivity: {sensitivity}")
                except Exception:
                    pass

            with state.lock:
                # Left stick (WASD)
                lx = state.lx
                ly = state.ly

                # Right stick (mouse)
                rx, ry = state.consume_mouse(sensitivity)

                # Buttons
                current_buttons = state.pressed_buttons.copy()

            # Stick state'i direkt ayarla ve her frame gönder (worker bypass)
            controller._stick_state.left = StickState(lx, ly)
            controller._stick_state.right = StickState(rx, ry)

            # Her frame gönder (sabit cadence, PS5 bunu bekliyor)
            controller._session.stream.send_feedback(
                FeedbackHeader.Type.STATE,
                controller._sequence_state,
                state=controller._stick_state,
            )
            controller._sequence_state = (controller._sequence_state + 1) % 65535

            # Button presses — R2/L2 analog trigger olarak gönder
            newly_pressed = current_buttons - prev_buttons
            newly_released = prev_buttons - current_buttons

            if newly_pressed or newly_released:
                from pyremoteplay.stream_packets import FeedbackEvent
                ANALOG_BUTTONS = {"l2", "r2"}

                for btn in newly_released:
                    try:
                        bt = FeedbackEvent.Type[btn.upper()]
                        if btn in ANALOG_BUTTONS:
                            controller._add_event_buffer(FeedbackEvent(bt, is_active=False, analog_value=0))
                        else:
                            controller._add_event_buffer(FeedbackEvent(bt, is_active=False))
                    except KeyError:
                        pass

                for btn in newly_pressed:
                    try:
                        bt = FeedbackEvent.Type[btn.upper()]
                        if btn in ANALOG_BUTTONS:
                            controller._add_event_buffer(FeedbackEvent(bt, is_active=True, analog_value=255))
                        else:
                            controller._add_event_buffer(FeedbackEvent(bt, is_active=True))
                    except KeyError:
                        pass

                controller._send_event()

                for btn in newly_pressed:
                    print(f"[BTN] {btn} PRESS", flush=True)
                for btn in newly_released:
                    print(f"[BTN] {btn} RELEASE", flush=True)

            prev_buttons = current_buttons

            await asyncio.sleep(interval)

    except KeyboardInterrupt:
        print("\n[EXIT] Kapatiliyor...")
    finally:
        reader.stop()
        device.disconnect()
        print("[EXIT] Baglanti kesildi.")


if __name__ == "__main__":
    asyncio.run(main())
