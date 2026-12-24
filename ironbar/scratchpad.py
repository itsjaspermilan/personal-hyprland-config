"""Swap Ironbar's desktop buttons for S while the scratchpad is visible."""
import json
import os
import socket
import subprocess


def ironbar(*args):
    subprocess.run(["ironbar", *args], stdout=subprocess.DEVNULL, check=True)


def refresh(previous):
    monitors = json.loads(subprocess.check_output(["hyprctl", "-j", "monitors"]))
    monitor = next((m for m in monitors if m["focused"]), None)
    if not monitor:
        return previous
    desktop = monitor["activeWorkspace"]["id"]
    visible = monitor["specialWorkspace"]["name"] == "special:special"
    # Ironbar loses its focused class when Hyprland dismisses a special workspace.
    if desktop != previous[0]:
        for number in (1, 2):
            action = "add-class" if number == desktop else "remove-class"
            ironbar("style", action, "desktops", f"desktop-{number}")
    if visible != previous[1]:
        ironbar("style", "add-class" if visible else "remove-class", "scratchpad", "open")
        ironbar("var", "set", "desktops_show", str(not visible).lower())
        ironbar("var", "set", "scratchpad_show", str(visible).lower())
        print("Hide scratchpad (Super+S)", flush=True)
    return desktop, visible


with socket.socket(socket.AF_UNIX) as events:
    events.connect(os.path.expandvars("$XDG_RUNTIME_DIR/hypr/$HYPRLAND_INSTANCE_SIGNATURE/.socket2.sock"))
    state = refresh((None, None))
    for line in events.makefile("rb"):
        if line.startswith((b"activespecial>>", b"workspace>>", b"focusedmon>>")):
            state = refresh(state)
