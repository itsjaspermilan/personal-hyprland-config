#!/bin/sh
# Clipboard history picker (cliphist + launcher.py's dmenu mode)
cliphist list | "$(dirname "$0")/launcher.py" --dmenu --prompt 'Clipboard' | cliphist decode | wl-copy
