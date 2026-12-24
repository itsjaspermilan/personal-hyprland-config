"""Swap Ironbar's desktop buttons for S while the scratchpad is visible."""
import json
import os
import socket
import subprocess


def refresh():
    monitors = json.loads(subprocess.check_output(["hyprctl", "-j", "monitors"]))
    visible = any(m["specialWorkspace"]["name"] == "special:special" for m in monitors)
    for key, show in (("desktops_show", not visible), ("scratchpad_show", visible)):
        subprocess.run(["ironbar", "var", "set", key, str(show).lower()],
                       stdout=subprocess.DEVNULL, check=True)
    print("Hide scratchpad (Super+S)", flush=True)


with socket.socket(socket.AF_UNIX) as events:
    events.connect(os.path.expandvars("$XDG_RUNTIME_DIR/hypr/$HYPRLAND_INSTANCE_SIGNATURE/.socket2.sock"))
    refresh()
    for line in events.makefile("rb"):
        if line.startswith(b"activespecial>>"):
            refresh()
