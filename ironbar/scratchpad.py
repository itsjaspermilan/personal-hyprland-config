"""Swap Ironbar's desktop buttons for S while the scratchpad is visible."""
import json
import os
import socket
import subprocess
import time


def ironbar(*args):
    subprocess.run(["ironbar", *args], stdout=subprocess.DEVNULL, check=True)


def focused_monitor():
    monitors = json.loads(subprocess.check_output(["hyprctl", "-j", "monitors"]))
    return next((m for m in monitors if m["focused"]), None)


def refresh(previous):
    monitor = focused_monitor()
    if not monitor:
        return previous
    desktop = monitor["activeWorkspace"]["id"]
    visible = monitor["specialWorkspace"]["name"] == "special:special"
    # Ironbar loses its focused class when Hyprland dismisses a special workspace.
    if desktop != previous[0]:
        for number in (1, 2, 3):
            action = "add-class" if number == desktop else "remove-class"
            ironbar("style", action, "desktops", f"desktop-{number}")
    if visible != previous[1]:
        if visible:
            ironbar("var", "set", "desktops_show", "false")
            ironbar("var", "set", "scratchpad_show", "true")
            ironbar("style", "add-class", "scratchpad", "open")
        else:
            ironbar("style", "remove-class", "scratchpad", "open")
            ironbar("var", "set", "scratchpad_show", "false")
            # Let the S fade in place before the numbers can push it sideways.
            if previous[1]:
                time.sleep(0.08)
                monitor = focused_monitor()  # A quick second toggle may have reopened it.
            if monitor and monitor["specialWorkspace"]["name"] != "special:special":
                ironbar("var", "set", "desktops_show", "true")
        print("Hide scratchpad (Super+S)", flush=True)
    return desktop, visible


with socket.socket(socket.AF_UNIX) as events:
    events.connect(os.path.expandvars("$XDG_RUNTIME_DIR/hypr/$HYPRLAND_INSTANCE_SIGNATURE/.socket2.sock"))
    state = refresh((None, None))
    for line in events.makefile("rb"):
        if line.startswith((b"activespecial>>", b"workspace>>", b"focusedmon>>")):
            state = refresh(state)
