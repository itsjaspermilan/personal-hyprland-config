# dotfiles

Hyprland setup in Adwaita colours, light or dark (borderless windows with soft shadows, translucent bar whose control icons double as the tabs of a popup control panel, gradient wallpapers), no Noctalia.

## Packages (Arch / CachyOS)

```
sudo pacman -S --needed hyprland uwsm kitty ironbar mako hyprpaper hyprlock hypridle hyprpolkitagent \
  cliphist playerctl brightnessctl grim slurp swash wl-clipboard imagemagick \
  python-gobject gtk4 networkmanager bluez-utils wireplumber libpulse power-profiles-daemon \
  ttf-meslo-nerd adw-gtk-theme qt6ct kconfig
```

## Install

```
./install.sh && hyprctl reload
```

## Layout

- `hypr/hyprland.lua`: the whole Hyprland config in one file (Lua syntax, Hyprland 0.57+), plus `hypr/scripts/` helpers (`panel.py` is the control panel popup, `launcher.py` the app launcher and clipboard picker (quick answers in `lookups.py`), `osd.sh` changes volume/brightness from the hardware keys and shows the level as a mako popup at the top centre, `theme.sh` switches light/dark and the wallpaper; also screenshot, clipboard, workspace helpers)
- `ironbar/`: bar config (GTK4, so it renders at the real 1.25 scale); `style.css` is the layout, `light.css`/`dark.css` the colours, `status.sh` feeds the Wi-Fi/Bluetooth/Volume/Power/Session icons
- `hypridle/`: locks the screen before suspend (closing the lid) and after 5 idle minutes, then turns the screen off 30 s later
- `mako/`, `hyprlock/`, `hyprpaper/`, `kitty/`: per-app configs, with `light`/`dark` colour files next to them
- `qt/`: Adwaita palettes for qt6ct and KDE apps (`kdeglobals` colour groups)
- `wallpapers/gen_wallpaper.py`: generates the gradient wallpapers, a light and a dark variant of each (no binaries in the repo)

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

## Keys (Super = mod)

Space launcher, M control panel (menu), V clipboard, A last notification, L lock, Alt+C session tab, Shift+D light/dark, Shift+W next wallpaper, Print / Super+Print screenshot.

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
