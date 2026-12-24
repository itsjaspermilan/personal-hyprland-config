#!/bin/sh
# Super+Tab: flip between desktop 1 and 2.
current=$(hyprctl activeworkspace -j | jq .id)
if [ "$current" = 1 ]; then target=2; else target=1; fi
hyprctl dispatch "hl.dsp.focus({ workspace = $target })" >/dev/null
