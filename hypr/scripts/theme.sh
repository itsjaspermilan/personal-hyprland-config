#!/bin/sh
# Switches the desktop between Adwaita light and dark. The GNOME color-scheme setting is the source of truth.
#
# Usage: theme.sh [light|dark|toggle|apply|get]
#        theme.sh wallpaper [next|prev|NAME]
#   light, dark, toggle  change the setting, then apply it
#   apply (default)      make everything match the current setting (Hyprland runs this at startup; it also
#                        starts ironbar if it isn't running)
#   get                  print light or dark
#   wallpaper            switch to the next/previous gradient or a named one (wallpapers/gen_wallpaper.py makes
#                        a light and a dark variant of each); without an argument, print the current name
#
# GTK 4 apps and kitty follow the setting by themselves. This script handles the rest: the GTK 3 theme, Hyprland's
# colours, ironbar, mako, hyprlock, the wallpaper and the Qt/KDE palette. Each program keeps a fixed path
# (e.g. ~/.config/mako/theme.conf) that is relinked to the light or dark file in this repo.
set -eu

dots=$(dirname "$(dirname "$(dirname "$(readlink -f "$0")")")")
iface=org.gnome.desktop.interface

walls=~/Pictures/Wallpapers
wall_link=~/.config/hypr/wallpaper.png

link() {
  mkdir -p "$(dirname "$2")"
  ln -sfn "$1" "$2"
}

current() {
  case $(gsettings get $iface color-scheme) in
    *dark*) echo dark ;;
    *) echo light ;;
  esac
}

case ${1:-apply} in
  light | dark) scheme=$1 ;;
  toggle) if [ "$(current)" = dark ]; then scheme=light; else scheme=dark; fi ;;
  apply) scheme=$(current) ;;
  get) current; exit 0 ;;
  wallpaper) scheme=$(current) ;;
  *) echo "usage: ${0##*/} [light|dark|toggle|apply|get] | wallpaper [next|prev|NAME]" >&2; exit 2 ;;
esac

# The wallpaper's name is kept in the link itself: wallpaper.png -> <name>-<light|dark>.png
wall=$(basename "$(readlink "$wall_link" 2>/dev/null)" .png)
wall=${wall%-light}
wall=${wall%-dark}
[ -f "$walls/$wall-$scheme.png" ] || wall=calm
if [ "${1:-}" = wallpaper ]; then
  names=$(ls "$walls" | sed -n 's/-light\.png$//p')
  case ${2:-} in
    "") echo "$wall"; exit 0 ;;
    next) wall=$(printf '%s\n' $names $names | grep -A1 -x "$wall" | sed -n 2p) ;;
    prev) wall=$(printf '%s\n' $names $names | grep -B1 -x "$wall" | tail -n 2 | head -n 1) ;;
    *) wall=$2 ;;
  esac
  [ -f "$walls/$wall-$scheme.png" ] || { echo "no wallpaper named '$wall'" >&2; exit 1; }
  link "$walls/$wall-$scheme.png" "$wall_link"
  [ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ] && hyprctl hyprpaper wallpaper ",$walls/$wall-$scheme.png,cover" >/dev/null
  exit 0
fi

if [ "$scheme" = dark ]; then gtk3=adw-gtk3-dark; else gtk3=adw-gtk3; fi
wallpaper=$walls/$wall-$scheme.png

gsettings set $iface color-scheme "prefer-$scheme"
gsettings set $iface gtk-theme "$gtk3"

link "$dots/mako/$scheme.conf" ~/.config/mako/theme.conf
link "$dots/hyprlock/$scheme.conf" ~/.config/hypr/hyprlock-theme.conf
link "$wallpaper" "$wall_link"

# Qt apps (qt6ct palette) and KDE apps such as Dolphin (colour groups in kdeglobals); both apply to newly started apps.
link "$dots/qt/qt6ct-$scheme.conf" ~/.config/qt6ct/colors/adwaita.conf
if command -v kwriteconfig6 >/dev/null; then
  kwriteconfig6 --file ~/.config/qt6ct/qt6ct.conf --group Appearance --key color_scheme_path ~/.config/qt6ct/colors/adwaita.conf
  kwriteconfig6 --file ~/.config/qt6ct/qt6ct.conf --group Appearance --key custom_palette true
fi
kde=~/.config/kdeglobals
{
  [ -f "$kde" ] && awk '/^\[/ { skip = /^\[(Colors:|ColorEffects:|WM\])/ } !skip' "$kde"
  grep -v '^#' "$dots/qt/kdeglobals-$scheme"
} >"$kde.tmp"
mv "$kde.tmp" "$kde"

# Live updates for whatever is running in this Hyprland session
[ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ] || exit 0
hyprctl eval "set_theme('$scheme')" >/dev/null
hyprctl hyprpaper wallpaper ",$wallpaper,cover" >/dev/null 2>&1 || true
makoctl reload 2>/dev/null || true

# Ironbar can't follow the setting itself. It runs with a one-line stylesheet that imports light.css or
# dark.css; ironbar reloads it when it changes, so rewriting it switches the bar without a restart.
css=${XDG_RUNTIME_DIR:-/tmp}/ironbar-theme.css
printf '@import url("file://%s/.config/ironbar/%s.css");\n' "$HOME" "$scheme" >"$css"
pidof ironbar >/dev/null || setsid -f ironbar -t "$css" >/dev/null 2>&1
