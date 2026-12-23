#!/bin/sh
# Go to workspace $1 if it exists; create it only if it is exactly highest existing + 1.
n="$1"
max=$(hyprctl workspaces -j | jq '[.[] | select(.id > 0) | .id] | max // 0')
exists=$(hyprctl workspaces -j | jq --argjson n "$n" '[.[] | select(.id == $n)] | length')
if [ "$exists" -gt 0 ] || [ "$n" -eq $((max + 1)) ]; then
    hyprctl dispatch "hl.dsp.focus({ workspace = $n })" >/dev/null
fi
