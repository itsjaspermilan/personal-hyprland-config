#!/bin/sh
set -eu
cd "$(dirname "$0")"
dir="$HOME/.local/lib/hyprland"
mkdir -p "$dir"
tmp=$(mktemp "$dir/scratchpad.XXXXXX")
trap 'rm -f "$tmp"' EXIT
c++ -std=c++23 -shared -fPIC -O2 -fno-gnu-unique $(pkg-config --cflags hyprland lua) scratchpad.cpp -o "$tmp"
mv "$tmp" "$dir/scratchpad.so"
