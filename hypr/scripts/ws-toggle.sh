#!/bin/sh
# Super+Tab: next desktop (1 → 2 → 3 → 1); with "prev", the previous one.
count=3
current=$(hyprctl activeworkspace -j | jq .id)
case $current in [1-3]) ;; *) current=1 ;; esac
if [ "$1" = prev ]; then
    target=$(( (current + count - 2) % count + 1 ))
else
    target=$(( current % count + 1 ))
fi
hyprctl dispatch "hl.dsp.focus({ workspace = $target })" >/dev/null
