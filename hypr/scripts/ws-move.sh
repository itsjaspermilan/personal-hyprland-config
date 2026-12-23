#!/bin/sh
# Move the active window to workspace $1 and follow it; create it only if it is exactly highest existing + 1.
n="$1"
max=$(hyprctl workspaces -j | jq '[.[] | select(.id > 0) | .id] | max // 0')
exists=$(hyprctl workspaces -j | jq --argjson n "$n" '[.[] | select(.id == $n)] | length')
if [ "$exists" -gt 0 ] || [ "$n" -eq $((max + 1)) ]; then
    hyprctl dispatch "hl.dsp.window.move({ workspace = $n })" >/dev/null
fi
