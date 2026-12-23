#!/bin/sh
# Key glue for switcher.py. $1: next | prev (Super+Tab, Super+Shift+Tab) or release (Super let go).
# The resident switcher reads its commands from a FIFO, which is much quicker than starting Python for every key
# press. If it isn't running, `next`/`prev` start it.
fifo="${XDG_RUNTIME_DIR:-/tmp}/dev.jasper.switcher/commands"
case "$1" in
    release) command=commit ;;
    *) command="$1" ;;
esac
if [ -p "$fifo" ]; then
    printf '%s\n' "$command" 1<>"$fifo"
elif [ "$command" != commit ]; then
    exec ~/.config/hypr/scripts/switcher.py "$command"
fi
