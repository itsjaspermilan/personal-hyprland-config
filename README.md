# personal-hyprland-config

My Hyprland desktop on a ThinkPad T14 (CachyOS, display at 1.25 scale): Adwaita colours in light or dark,
borderless windows with soft shadows, a translucent ironbar whose control icons are the tabs of a popup control
panel, a GTK4 app launcher with quick answers (maths, time zones, currency, weather, stocks) and gradient
wallpapers. Everything follows the GNOME light/dark setting.

## Packages (Arch / CachyOS)

```
sudo pacman -S --needed hyprland uwsm kitty ironbar mako hyprpaper hyprlock hypridle hyprpolkitagent \
  cliphist playerctl brightnessctl grim slurp swash wl-clipboard hyprpicker imagemagick \
  python-gobject gtk4 networkmanager bluez-utils wireplumber libpulse power-profiles-daemon \
  ttf-meslo-nerd adwaita-icon-theme adw-gtk-theme qt6ct kconfig
```

Optional: `fprintd` (fingerprint unlock on the lock screen), `kwallet` and `ksshaskpass` (SSH key unlocked at
login), and the default apps set at the top of `hyprland.lua` (`dolphin`, `firefox`, `gnome-text-editor`,
`gnome-calculator`, `btop`).

## Install

```
git clone git@github.com:itsjaspermilan/personal-hyprland-config.git ~/dotfiles
cd ~/dotfiles && ./install.sh && hyprctl reload
```

`install.sh` symlinks the configs into `~/.config` (anything already there is moved to `*.bak-<time>`), generates
the wallpapers into `~/Pictures/Wallpapers`, sets GTK font hinting for fractional scaling and applies the theme.
Because the files are symlinks, edits in the repo take effect on the next reload.

## Layout

- `hypr/hyprland.lua`: the whole Hyprland config in one file (Lua syntax, Hyprland 0.57+)
- `hypr/scripts/`:
  - `panel.py`: the control panel popup (Wi-Fi, Bluetooth, Volume, Power profile, Session)
  - `launcher.py`: the app launcher and clipboard picker; `lookups.py` has its quick answers
  - `theme.sh`: switches light/dark and the wallpaper
  - `osd.sh`: volume/brightness keys, with the level shown as a mako popup at the top centre
  - `clipboard.sh`, `screenshot.sh`, `ws-cycle.sh`, `ws-goto.sh`, `ssh-add-kwallet.sh`: small helpers
- `ironbar/`: the bar (GTK4, so it renders at the real fractional scale); `style.css` is the layout,
  `light.css`/`dark.css` the colours, `status.sh` feeds the Wi-Fi/Bluetooth/Volume/Power/Session icons
- `hypridle/`: locks the screen before suspend (closing the lid) and after 5 idle minutes, then turns the screen
  off 30 s later
- `mako/`, `hyprlock/`, `hyprpaper/`, `kitty/`: per-app configs, with `light`/`dark` colour files next to them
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
`theme.sh` does the rest: it sets the GTK 3 theme (`adw-gtk3` / `adw-gtk3-dark`), recolours Hyprland
(`set_theme()` in `hyprland.lua`, via `hyprctl eval`), points ironbar at `light.css` or `dark.css` (it reloads the stylesheet live), relinks the
colour files for mako (`~/.config/mako/theme.conf`) and hyprlock
(`~/.config/hypr/hyprlock-theme.conf`), and writes the qt6ct/KDE palettes (Qt apps pick them up when started).

Wallpapers: calm, ember, lagoon, meadow, aurora and sunset, each with a light and a dark variant in
`~/Pictures/Wallpapers`. `~/.config/hypr/wallpaper.png` links to the current one (hyprpaper and hyprlock use it).
Cycle with Super+Shift+W, the panel's Session tab or `theme.sh wallpaper next|prev|<name>`.

## Firefox

The toolbar and tab sidebar are translucent (Adwaita colours, light or dark following the system), so the window
blur shows through; pages stay opaque. Two prefs in `firefox/user.js` make it work:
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
| Super+1–9/0, Super+Shift+1–3 | go to workspace N (a new one only right after the last), move window to workspace 1–3 |
| Super+Tab, Super+Ctrl+Left/Right | next workspace |
| Super+S, Super+Shift+S | scratchpad, move window to it |
| Super+M, Super+Alt+C | control panel, its Session tab |
| Super+V | clipboard history |
| Super+A | show the last notification again |
| Super+L | lock |
| Super+Shift+D, Super+Shift+W | light/dark, next wallpaper |
| Print, Super+Print | screenshot of a region, of the screen |
| Super+P | colour picker |
| Super+Plus/Minus | zoom |

## Bar

Ironbar sits 8px from the screen edges and 8px above the windows, with the same 6px corner radius as the
windows. Hyprland can't draw shadows on layer surfaces, so the bar draws its own CSS shadow: the 8px gap is
`#bar`'s margin inside the bar's surface (not ironbar's `[margin]`), which is why `gaps_out` in `hyprland.lua` has
no top gap. The background is 70% opaque with Hyprland's blur behind it.

## Launcher

Super+Space opens `hypr/scripts/launcher.py`: type to find an app (apps you start often rank higher), Enter starts
it through `uwsm app`. Quick answers from `hypr/scripts/lookups.py` show up as the first row, and Enter copies them:

| Type | For | Source (free, no key) |
| --- | --- | --- |
| `12*7`, `2^10`, `sqrt(2)*pi` | maths | offline |
| `time in tokyo`, `chennai time` | the time there | Python's tz database, else Open-Meteo geocoding |
| `100 usd to cad`, `5 eur in inr` | currency | [Frankfurter](https://frankfurter.dev) (ECB daily rates) |
| `weather toronto`, `weather` | current weather (the last place is remembered) | [Open-Meteo](https://open-meteo.com) (CC BY 4.0) |
| `stock aapl`, `stock apple`, `$shop.to` | stock price and day change | Yahoo Finance (delayed) |

Online lookups wait for a pause in typing. The clipboard picker (Super+V) is the same window in `--dmenu` mode.

## Control panel

The five icons on the right of the bar are the panel's tabs. Click one to open the panel on that tab, click it
again to close it, or click another icon to switch. In the panel, Left/Right switch tabs, Up/Down and Enter pick
an item, +/- change the volume and Esc closes. The open tab is highlighted on the bar.

How it fits together: each icon's tooltip runs `ironbar/status.sh watch <tab>`, which checks the state every
few seconds, sets the icon through the ironvar `<tab>_icon` and adds the `selected`/`warning`/`critical` classes
with `ironbar style`. `panel.py` writes the open tab to `$XDG_RUNTIME_DIR/dev.jasper.panel.tab` and runs
`status.sh refresh`, which wakes the watchers (SIGUSR1) so the open tab's icon is highlighted straight away. The
volume keys do the same. Hyprland places the panel with the window rule for class
`dev.jasper.panel`.
