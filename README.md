# personal-hyprland-config

My Hyprland desktop on a ThinkPad T14 (CachyOS, display at 1.25 scale): Adwaita colours in light or dark,
borderless windows with soft shadows, a transparent ironbar whose control icons are the tabs of a popup control
panel, animated notifications with a history, a Messages app for the phone's texts over Bluetooth, a GTK4 app launcher with quick answers (maths, time zones, currency,
weather, stocks) and gradient wallpapers. Everything follows the GNOME light/dark setting.

## Packages (Arch / CachyOS)

```
sudo pacman -S --needed hyprland uwsm kitty ironbar gtk4-layer-shell libnotify hyprpaper hyprlock hypridle \
  hyprpolkitagent cliphist playerctl brightnessctl grim slurp swash wl-clipboard hyprpicker imagemagick \
  python-gobject udisks2 gtk4 libadwaita networkmanager bluez-utils wireplumber libpulse power-profiles-daemon \
  ttf-meslo-nerd adwaita-icon-theme adw-gtk-theme qt6ct kconfig libcanberra sound-theme-freedesktop
```

Optional: `fprintd` (fingerprint unlock on the lock screen), `kwallet`, `kwallet-pam`, `socat` and `ksshaskpass` (SSH key unlocked at
login), and the default apps set at the top of `hyprland.lua` (`dolphin`, `firefox`, `gnome-text-editor`,
`gnome-calculator`, `btop`, `mc`).

## Install

```
git clone git@github.com:itsjaspermilan/personal-hyprland-config.git ~/dotfiles
cd ~/dotfiles && ./install.sh && hyprctl reload
```

`install.sh` symlinks the configs into `~/.config` (anything already there is moved to `*.bak-<time>`), generates
the wallpapers into `~/Pictures/Wallpapers`, registers the notification daemon and the Messages service with D-Bus,
adds a launcher entry for Messages and a `messages` command in `~/.local/bin`, sets GTK font hinting
for fractional scaling and applies the theme. Because the files are symlinks, edits in the repo take effect on the
next reload.

### Login

ReGreet authenticates through greetd before Hyprland starts. Hyprlock only locks an existing session.
On a machine with greetd already enabled, back up `/etc/greetd/config.toml` and run from the repo root:

```
sudo pacman -S --needed greetd-regreet cage
magick ~/Pictures/Wallpapers/sunset-dark.png -blur 0x18 -evaluate multiply 0.8172 -strip ~/.cache/regreet-sunset.png
sudo install -m 644 ~/.cache/regreet-sunset.png /etc/greetd/sunset-dark.png
sudo install -m 644 greetd/regreet.toml greetd/regreet.css /etc/greetd/
sudo install -m 644 greetd/config.toml /etc/greetd/config.toml
```

Reboot rather than restarting greetd during a session. Choose **Hyprland (uwsm-managed)** on first
login; ReGreet remembers the selection but still requires authentication. The login background is a
static copy so the greeter doesn't need access to your home directory.

Hyprland starts with two Kitty windows on desktop 1, Firefox on desktop 2 and `messages` running
in Kitty in the hidden scratchpad (Super+S). Desktop 1 stays focused. Reloading the config does
not launch another set of windows.

For automatic wallet unlock, use `kdewallet` as the default wallet with the same password as your
account. The greetd PAM stack needs `pam_kwallet5.so` for authentication and session startup, and
KDE's `ksecretd` must provide Secret Service. `ssh-add-kwallet.sh` finishes the PAM handoff before
loading the SSH key. Do not start a separate wallet daemon in Hyprland.

### Scratchpad

For the three-finger scratchpad gesture, run `sh hypr/build-scratchpad.sh` from this repo
before reloading Hyprland (requires `gcc`, `pkgconf`, `lua` and matching Hyprland headers).
The plugin lives in `~/.local/lib/hyprland/scratchpad.so`. Rebuild after Hyprland upgrades
and restart the session if an older copy is loaded. Without the file, Super+S still works.
Swipe down to open or up to close; reversing before release lets you pull it back.

## Layout

- `hypr/hyprland.lua`: the whole Hyprland config in one file (Lua syntax, Hyprland 0.57+).
  Launching a graphical app from a terminal leaves the terminal visible.
- `hypr/scripts/`:
  - `automount.py`: mounts SD cards and removable USB drives through UDisks at login and on insertion.
    Open them in Dolphin (Super+E) and eject them there before unplugging.
  - `panel.py`: the control panel popup (Notifications, Wi-Fi, Bluetooth, Volume, Power profile, Session)
  - `notifications.py`: the notification daemon, which also draws the volume/brightness popup
  - `messages_service.py`: the Messages service (SMS from the phone over Bluetooth); `bt_map.py` talks to the
    phone. `messages.py` is its window and `messages_tui.py` its terminal version; `messages_core.py` is what they
    share and `emoji_codes.py` the `:emoji:` codes
  - `launcher.py`, `launcher.sh`: the resident app launcher (and clipboard picker); `lookups.py` has its quick answers
  - `ws-toggle.sh`: Super+Tab and Super+Shift+Tab, cycle through the three desktops
  - `theme.sh`: switches light/dark and the wallpaper
  - `osd.sh`: volume/brightness keys, with the level shown as a popup at the top centre
  - `clipboard.sh`, `screenshot.sh`, `ssh-add-kwallet.sh`: small helpers
- `ironbar/`: the bar (GTK4, so it renders at the real fractional scale); `style.css` is the layout,
  `light.css`/`dark.css` the colours, `status.sh` feeds the control icons
- `hypridle/`: locks the screen before suspend (closing the lid) and after 5 idle minutes, then turns the screen
  off 30 s later (any key or mouse movement turns it back on). Its log, with hyprlock's, is in
  `journalctl --user -t hypridle`
- `hyprlock/`, `hyprpaper/`, `kitty/`: per-app configs, with `light`/`dark` colour files next to them
  (hyprlock skips screen fades on lock and unlock)
- `mc/`: Midnight Commander's `transparent` skin (the default skin with the blue backgrounds swapped for the
  terminal's own, so kitty's transparency shows through and text follows the light/dark theme) and a keymap
  that adds Alt+1…Alt+0 for F1…F10 (Esc then a digit works too); `install.sh` selects the skin in `~/.config/mc/ini`
- `firefox/`: `userChrome.css` (translucent toolbar and tab sidebar) and the `user.js` prefs it needs; `install.sh`
  links both into the default Firefox profile
- `qt/`: Adwaita palettes for qt6ct and KDE apps (`kdeglobals` colour groups)
- `wallpapers/gen_wallpaper.py`: generates the gradient wallpapers, a light and a dark variant of each (no
  binaries in the repo)

## Theme

Colours follow libadwaita: accent `#3584e4`; light uses window `#fafafb`, view `#ffffff`, text `rgba(0,0,6,0.8)`;
dark uses window `#222226`, view `#1d1d20`, popovers `#36363a`, text white. The GNOME `color-scheme` setting decides
between them. Switch with Super+Shift+D, the panel's Session tab or `hypr/scripts/theme.sh light|dark|toggle`.

GTK 4 apps and kitty follow the setting on their own (kitty through `*-theme.auto.conf`, linked by `install.sh`).
`theme.sh` does the rest: it sets the GTK 3 theme (`adw-gtk3` / `adw-gtk3-dark`), recolours Hyprland (`set_theme()`
in `hyprland.lua`, via `hyprctl eval`), points ironbar at `light.css` or `dark.css` (it reloads the stylesheet
live), relinks hyprlock's colour file (`~/.config/hypr/hyprlock-theme.conf`), and writes the qt6ct/KDE palettes (Qt
apps pick them up when started).

Wallpapers: calm, ember, lagoon, meadow, aurora and sunset, each with a light and a dark variant in
`~/Pictures/Wallpapers`. `~/.config/hypr/wallpaper.png` links to the current one (hyprpaper and hyprlock use it).
Cycle with Super+Shift+W, the panel's Session tab or `theme.sh wallpaper next|prev|<name>`.

## Firefox

The toolbar and tab sidebar are translucent (Adwaita colours, light or dark following the system), so the window
blur shows through; pages stay opaque. Tabs, address bar and menu buttons share one row (address bar on the
left, then tabs, then the extensions, overflow and menu buttons). Two prefs in `firefox/user.js` make it work:
`toolkit.legacyUserProfileCustomizations.stylesheets` loads `userChrome.css`, and `widget.transparent-windows`
gives the window an alpha channel. Restart Firefox after installing. To undo, delete `user.js` and
`chrome/userChrome.css` from the profile and reset both prefs in `about:config`.

## Keys (Super = mod)

| Keys | Action |
| --- | --- |
| Super+Space | launcher |
| Super+Return / E / W / T / C | terminal / files / browser / editor / calculator |
| Super+Q, Super+Escape | close window, kill window |
| Super+F, Super+D, Super+Alt+Space, Super+J | fullscreen, maximise, float, toggle split |
| Super+arrows, Super+Shift+arrows | focus, move window |
| Super+1/2/3, Super+Shift+1/2/3 | go to desktop 1, 2 or 3, move the window there |
| Super+Tab, Super+Shift+Tab | next, previous desktop (wraps around) |
| Super+Ctrl+Left/Right | next workspace |
| three-finger swipe left/right | switch workspace (stops at the last one instead of creating a new one) |
| Super+S, Super+Shift+S, three-finger swipe up/down | scratchpad, move window to it, drag it down or up with the fingers |
| Super+M, Super+Alt+C | control panel, its Session tab |
| Super+V | clipboard history |
| Super+A | notifications (the panel's Notifications tab) |
| Super+L | lock |
| Super+Shift+D, Super+Shift+W | light/dark, next wallpaper |
| Print, Super+Print | screenshot of a region, of the screen |
| Super+P | colour picker |
| Super+Plus/Minus | zoom |

## Bar

Ironbar sits 8px from the screen edges and 8px above the windows, with the same 6px corner radius as the
windows. The 8px gap is
`#bar`'s margin inside the bar's surface (not ironbar's `[margin]`), which is why `gaps_out` in `hyprland.lua` has
no top gap. The bar has no background of its own (`--bar-bg` is transparent), so the wallpaper shows through.
`ironbar/scratchpad.py` highlights the active numbered desktop. When the scratchpad opens,
a plain **S** fades in where the desktop buttons were.
Click **S**, press Super+S or swipe up to slide it back off the top of the screen.

## Notifications

`hypr/scripts/notifications.py` is a small GTK4 notification daemon (`org.freedesktop.Notifications`). Cards slide
in at the top right, lined up with the windows, use the system font and colours, and leave after 6 s (critical ones
stay until dismissed). Hovering pauses the timer. Click a card to open it (the app's default action), right-click
or use × to dismiss it, and action buttons work as usual. Volume and brightness levels (from `osd.sh`) show as a
single card at the top centre instead.

Each card that pops up plays the freedesktop `message-new-instant` sound (`dialog-warning` for critical ones)
through `canberra-gtk-play`, or the app's own `sound-file`/`sound-name`. Low-urgency notifications, ones that ask
for `suppress-sound`, updates to a card already on screen and anything held back by Do not disturb stay silent.

Cards that time out stay in the history: the bell on the bar shows how many there are, and its tab in the control
panel (click the bell or press Super+A) lists them. Enter opens one, Delete dismisses it, and the first rows turn
Do not disturb on or off (only critical notifications pop up) and clear the list. The history lives in
`$XDG_RUNTIME_DIR/dev.jasper.notifications.json`, so it survives a daemon restart but not a reboot.

Hyprland starts the daemon; `install.sh` also registers it as a D-Bus service so it starts on demand.

## Messages

Messages shows the texts (SMS) on the phone and sends new ones, over Bluetooth's Message Access Profile (the one
car stereos use), so it needs no app on the phone. A small service, `hypr/scripts/messages_service.py`, starts
with Hyprland, keeps the one Bluetooth connection and the history, and pops up a notification for each new text:
click it, or Reply, to open the conversation. Two front ends talk to it over D-Bus (`dev.jasper.messages.Service`,
which also starts it on demand):

- the window, `messages.py`: Messages in the launcher. Drag the divider to resize the conversation list (it is
  remembered); narrower than 600 px it shows the list or one conversation. It is see-through like Firefox.
  Ctrl+N starts a new conversation, Ctrl+W closes the window. Right-click or long-press a conversation (or press
  Menu) to pin it to the top.
- the terminal version, `messages` (`messages_tui.py`): one screen at a time, the list of conversations or one
  conversation. In the list, Up/Down or j/k choose, Right or Enter opens, n starts a new conversation, p pins or
  unpins one, r retries what failed, x deletes the last unsent message, q quits. In a conversation, Enter sends,
  Up/Down and PgUp/PgDn scroll, Left at the start of the text (or Esc) goes back to the list, Ctrl+R retries and
  Ctrl+X deletes. Text not sent yet stays as a draft, shown in the list (also when the terminal is closed; kept in
  `~/.cache/dev.jasper.messages/tui.json`). Frames and the selection use GNOME's accent colour, like the
  window, following changes live; unread conversations have a red bar and a count.

Pinned conversations stay at the top of the list in both (the service keeps the pins with the messages).

Both turn Slack-style codes into emoji: `:fire:` becomes 🔥 as the second colon is typed, and after `:` and two
letters a list of matches comes up (Up/Down, Tab or Enter to take it, Esc to close). The codes are Slack's names
plus GTK's emoji names (`emoji_codes.py`).

Sending is checked, and messages stay in order. Each one waits until every earlier message to the same person
has gone out, then is handed to the phone (retried up to 3 times if the phone doesn't take it, after checking
it really didn't). It counts as sent when the phone reports it sent or lists it in its sent folder; if the phone
reports a failure, or neither happens within 2 minutes, it shows "Not sent" with Retry and Delete, and a
notification says so. Later messages to that person wait until it is retried or deleted. Messages written while
the phone is away say "Waiting for phone" and go out, in order, once it is back, also after a restart.
"Delivered" shows under the last message when the phone reports it delivered.

Setup, once: pair the phone (Settings → Connected devices → Pair new device on Android) and allow access to text
messages when it asks. In the phone's Bluetooth settings for the laptop, turn off Phone calls and Media audio
unless you want those on the laptop too. Messages finds the paired phone by itself and reconnects whenever it is
in range; while it's away the window shows the saved history.

How it works: BlueZ's `obexd` opens a MAP session to the phone. `bt_map.py` lists the inbox and sent folders
(newest 1000 the first time, newest 50 after that), fetches the full text of messages whose listing is shortened,
and pushes new messages to the outbox. The phone reports new and sent messages to `obexd`, which makes the app
sync straight away; it also syncs every 10 minutes. Conversations are grouped by the other number's last 10
digits. Messages are kept in `~/.local/share/dev.jasper.messages/messages.json` (only readable by you). Opening a
conversation marks its texts read on the phone too. Picture messages (MMS) show their text only, and RCS chats
don't come through MAP at all.

## Launcher

Super+Space shows `hypr/scripts/launcher.py`, which stays resident (started at login, toggled through `launcher.sh`) so it appears instantly: type to find an app (apps you start often rank higher), Enter starts
it through `uwsm app`. Quick answers from `hypr/scripts/lookups.py` show up as the first row, and Enter copies them:

| Type | For | Source (free, no key) |
| --- | --- | --- |
| `12*7`, `2^10`, `sqrt(2)*pi` | maths | offline |
| `time in tokyo`, `chennai time` | the time there | Python's tz database, else Open-Meteo geocoding |
| `100 usd to cad`, `5 eur in inr` | currency | [Frankfurter](https://frankfurter.dev) (ECB daily rates) |
| `weather toronto`, `weather` | current weather (the last place is remembered) | [Open-Meteo](https://open-meteo.com) (CC BY 4.0) |
| `stock aapl`, `stock apple`, `$shop.to` | stock price and day change | Yahoo Finance (delayed) |

Newly installed apps appear automatically, even during a search. Online lookups wait for a pause in typing.
The clipboard picker (Super+V) is the same window in `--dmenu` mode.

## Control panel

The six icons on the right of the bar are the panel's tabs. Click one to open the panel on that tab, click it again
to close it, or click another icon to switch. In the panel, Left/Right switch tabs, Up/Down and Enter pick an item,
+/- change the volume, Delete dismisses a notification and Esc closes. The open tab is highlighted on the bar.

How it fits together: each icon's tooltip runs `ironbar/status.sh watch <tab>`, which checks the state every few
seconds, sets the icon through the ironvar `<tab>_icon` (and the notification count through `<tab>_label`) and adds
the `selected`/`warning`/`critical`/`unread` classes with `ironbar style`. `panel.py` writes the open tab to
`$XDG_RUNTIME_DIR/dev.jasper.panel.tab` and runs `status.sh refresh`, which wakes the watchers (SIGUSR1) so the
open tab's icon is highlighted straight away. The volume keys and the notification daemon do the same. Hyprland
places the panel with the window rule for class `dev.jasper.panel`.
