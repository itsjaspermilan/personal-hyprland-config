#!/bin/sh
# Three-finger swipe up: hide the scratchpad if it is showing.
open=$(hyprctl monitors -j | jq -r '[.[] | .specialWorkspace.name | select(. != "")] | length')
[ "$open" -gt 0 ] && hyprctl dispatch 'hl.dsp.workspace.toggle_special()' >/dev/null
exit 0
