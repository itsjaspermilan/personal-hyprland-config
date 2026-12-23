#!/bin/sh
# Symlinks these configs into ~/.config (backing up anything already there), generates the wallpapers and applies
# the light/dark theme that matches the GNOME color-scheme setting.
set -e
here=$(cd "$(dirname "$0")" && pwd)

link() { # src dest
  mkdir -p "$(dirname "$2")"
  if [ -e "$2" ] && [ ! -L "$2" ]; then mv "$2" "$2.bak-$(date +%s)"; fi
  ln -sfn "$1" "$2"
}

link "$here/hypr/hyprland.lua"      ~/.config/hypr/hyprland.lua
link "$here/hypr/scripts"           ~/.config/hypr/scripts
link "$here/ironbar"                ~/.config/ironbar
link "$here/hyprlock/hyprlock.conf" ~/.config/hypr/hyprlock.conf
link "$here/hypridle/hypridle.conf" ~/.config/hypr/hypridle.conf
link "$here/hyprpaper/hyprpaper.conf" ~/.config/hypr/hyprpaper.conf
link "$here/kitty/kitty.conf"       ~/.config/kitty/kitty.conf
link "$here/kitty/light.conf"       ~/.config/kitty/light-theme.auto.conf
link "$here/kitty/light.conf"       ~/.config/kitty/no-preference-theme.auto.conf
link "$here/kitty/dark.conf"        ~/.config/kitty/dark-theme.auto.conf
link "$here/mc/mc.keymap"           ~/.config/mc/mc.keymap
link "$here/mc/transparent.ini"     ~/.local/share/mc/skins/transparent.ini

# mc rewrites its ini when it saves settings, so it isn't linked. It writes skin=default on its first run, so
# only that or no skin at all counts as not chosen yet.
mcini=~/.config/mc/ini
[ -f "$mcini" ] || printf '[Midnight-Commander]\n' >"$mcini"
sed -i '/^skin=default$/d' "$mcini"
grep -q '^skin=' "$mcini" || sed -i '/^\[Midnight-Commander\]/a skin=transparent' "$mcini"

# Firefox's translucent chrome goes into the profile Firefox starts with (installs.ini's Default=). Firefox 147+
# keeps profiles in ~/.config/mozilla/firefox, older versions in ~/.mozilla/firefox.
for ff in ~/.config/mozilla/firefox ~/.mozilla/firefox; do
  [ -f "$ff/installs.ini" ] || continue
  profile=$(sed -n 's/^Default=//p' "$ff/installs.ini" | head -n 1)
  [ -n "$profile" ] && [ -d "$ff/$profile" ] || continue
  link "$here/firefox/userChrome.css" "$ff/$profile/chrome/userChrome.css"
  link "$here/firefox/user.js"        "$ff/$profile/user.js"
  break
done

# Let D-Bus start the notification daemon (hypr/scripts/notifications.py) if something notifies before Hyprland
# has run it. Services in ~/.local/share win over system ones such as mako's.
mkdir -p ~/.local/share/dbus-1/services
printf '[D-BUS Service]\nName=org.freedesktop.Notifications\nExec=%s\n' "$HOME/.config/hypr/scripts/notifications.py" \
  >~/.local/share/dbus-1/services/org.freedesktop.Notifications.service

# Messages: D-Bus starts its service (hypr/scripts/messages_service.py) when the window or the terminal version
# needs it; the launcher entry's name must match the window's application id; `messages` runs in a terminal.
printf '[D-BUS Service]\nName=dev.jasper.messages.Service\nExec=%s\n' "$HOME/.config/hypr/scripts/messages_service.py" \
  >~/.local/share/dbus-1/services/dev.jasper.messages.Service.service
mkdir -p ~/.local/share/applications
printf '[Desktop Entry]\nType=Application\nName=Messages\nComment=Text messages from your phone\nKeywords=sms;text;phone;\nIcon=chat-message-new-symbolic\nExec=%s\nStartupNotify=true\n' \
  "$HOME/.config/hypr/scripts/messages.py" >~/.local/share/applications/dev.jasper.messages.desktop
link "$here/hypr/scripts/messages_tui.py" ~/.local/bin/messages

# GTK4's "automatic" font rendering hints glyphs at the unscaled size, so at scale 1.25 the top row of capitals
# (T, D, P...) comes out faint. Manual rendering with slight hinting hints at the real pixel size.
if command -v gsettings >/dev/null; then
  gsettings set org.gnome.desktop.interface font-rendering manual
  gsettings set org.gnome.desktop.interface font-hinting slight
fi

python3 "$here/wallpapers/gen_wallpaper.py" # all wallpapers, light and dark
"$here/hypr/scripts/theme.sh" apply
echo "Done. Reload with: hyprctl reload"
