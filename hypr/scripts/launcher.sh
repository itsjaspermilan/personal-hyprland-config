#!/bin/sh
# Super+Space: show or hide the launcher. It runs resident and listens on a FIFO, which is much quicker than
# starting Python each time; without it running, this starts it (and shows it).
fifo="${XDG_RUNTIME_DIR:-/tmp}/dev.jasper.launcher/commands"
if [ -p "$fifo" ]; then
    printf 'toggle\n' 1<>"$fifo"
else
    exec ~/.config/hypr/scripts/launcher.py
fi
