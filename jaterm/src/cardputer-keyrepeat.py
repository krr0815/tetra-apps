#!/usr/bin/env python3
import time
import threading
import evdev
from evdev import UInput, ecodes

DELAY = 0.30     # リピート開始までの待ち時間（秒）= 300ms
INTERVAL = 0.04  # リピート間隔（秒）= 40ms（約25文字/秒）


def find_keyboard():
    for path in evdev.list_devices():
        dev = evdev.InputDevice(path)
        if dev.name == "tca8418c":
            return dev
    return None


def main():
    dev = None
    while dev is None:
        dev = find_keyboard()
        if dev is None:
            time.sleep(0.5)

    caps = dev.capabilities()
    caps.pop(ecodes.EV_SYN, None)
    caps.pop(ecodes.EV_MSC, None)
    caps.pop(ecodes.EV_REP, None)

    ui = UInput(caps, name="tca8418c-repeat")
    dev.grab()

    lock = threading.Lock()
    state = {"code": None, "pressed_at": 0.0}

    def repeater():
        while True:
            time.sleep(0.01)
            with lock:
                code = state["code"]
                pressed_at = state["pressed_at"]
            if code is not None and (time.time() - pressed_at) >= DELAY:
                ui.write(ecodes.EV_KEY, code, 2)
                ui.syn()
                time.sleep(INTERVAL)

    t = threading.Thread(target=repeater, daemon=True)
    t.start()

    try:
        for event in dev.read_loop():
            if event.type == ecodes.EV_KEY:
                ui.write(ecodes.EV_KEY, event.code, event.value)
                ui.syn()
                with lock:
                    if event.value == 1:
                        state["code"] = event.code
                        state["pressed_at"] = time.time()
                    elif event.value == 0 and state["code"] == event.code:
                        state["code"] = None
    except KeyboardInterrupt:
        pass
    finally:
        dev.ungrab()
        ui.close()


if __name__ == "__main__":
    main()
