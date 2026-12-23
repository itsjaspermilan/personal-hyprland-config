#!/bin/sh
# Key glue for switcher.py. $1: next | prev (Super+Tab, Super+Shift+Tab).
# The resident switcher reads its commands from a FIFO, which is much quicker than starting Python for every key
# press. If it isn't running, the first press starts it.
fifo="${XDG_RUNTIME_DIR:-/tmp}/dev.jasper.switcher/commands"
if [ -p "$fifo" ]; then
    printf '%s\n' "$1" 1<>"$fifo"
else
    exec ~/.config/hypr/scripts/switcher.py "$1"
fi
