#!/bin/sh
# Key glue for switcher.py. $1: next | prev (Super+Tab, Super+Shift+Tab) or release (Super let go).
# Releasing Super only matters while the switcher is open, so that case never starts Python. If the release comes
# before the switcher has even started, it leaves a marker so the switcher jumps straight to the previous window.
dir="${XDG_RUNTIME_DIR:-/tmp}/dev.jasper.switcher"
mkdir -p "$dir"
case "$1" in
    release)
        if [ -e "$dir/open" ]; then
            exec ~/.config/hypr/scripts/switcher.py commit
        fi
        touch "$dir/released"
        ;;
    next | prev)
        rm -f "$dir/released"
        exec ~/.config/hypr/scripts/switcher.py "$1"
        ;;
esac
