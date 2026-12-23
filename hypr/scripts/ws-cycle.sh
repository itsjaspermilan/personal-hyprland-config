#!/bin/sh
# Cycle ($1 = next|prev) through numbered workspaces that contain windows, wrapping around.
dir="${1:-next}"
cur=$(hyprctl activeworkspace -j | jq '.id')
target=$(hyprctl workspaces -j | jq --argjson cur "$cur" --arg dir "$dir" '
  [.[] | select(.id > 0 and .windows > 0) | .id] | sort as $ids
  | if ($ids | length) == 0 then empty
    elif $dir == "next" then ([$ids[] | select(. > $cur)] | first) // $ids[0]
    else ([$ids[] | select(. < $cur)] | last) // $ids[-1]
    end')
[ -n "$target" ] && [ "$target" != "$cur" ] && hyprctl dispatch "hl.dsp.focus({ workspace = $target })" >/dev/null
exit 0
