# Notes for AI agents

Read `README.md` first for what everything does. This file collects the gotchas.

## Working in this repo

- `install.sh` symlinks the files into `~/.config`, so editing the repo edits the live config. Don't write
  generated or per-machine files into the repo (runtime state goes in `$XDG_RUNTIME_DIR` or `~/.cache`).
- Keep it a clean repo: small focused commits pushed to `main`, comments only where something isn't obvious, and
  `README.md` kept in step with behaviour (keys table, layout, theme, launcher, bar).
- Keep this file current: when you learn a gotcha, change how something works, or find a note here is wrong,
  update it in the same commit as the change.
- No binaries: wallpapers come from `wallpapers/gen_wallpaper.py` (pure Python at 1/4 size, upscaled with
  ImageMagick; numpy isn't installed).
- Check shell scripts with `sh -n`, and Python with `python3 -m py_compile`. Remove `__pycache__` afterwards.

## Hyprland (0.57, Lua config)

- Reload with `hyprctl reload`, then `hyprctl configerrors` (empty output = fine).
- `hyprctl eval '<lua>'` runs in the config's Lua state, so globals such as `set_theme()` and `THEMES` are
  reachable. It's also the quickest way to probe whether an option or rule field exists (unknown fields error out).
  Reload afterwards to drop probes.
- Lua option names: `decoration.shadow.{range,render_power,offset,color,color_inactive}`, `misc.background_color`,
  `group.groupbar.text_color_inactive`. `gaps_out` takes `{ top, right, bottom, left }`.
- Window rules support `rounding`, `opacity = "1.0 override"` and `animation = "popin 100%"` (a plain fade). Layer
  rules have no shadow option, so the bar draws its own CSS shadow (see README "Bar").
- The global `active_opacity` is 0.95; popups (panel, launcher) override it to 1.0.
- Never kill or search for processes by pattern (`pgrep -f` and friends) from an agent shell: it can match the
  agent's own shell. Use `pidof` and kill specific PIDs. Some agent sandboxes also reject `kill $var` written
  inline. Put such commands in a script file and run that.
- Start long-lived programs through Hyprland so they aren't tied to the agent's shell:
  `hyprctl dispatch 'hl.dsp.exec_cmd("...")'`.
- Send keys to a window:
  `hyprctl dispatch 'hl.dsp.send_shortcut({ mods = "", key = "Right", window = "class:^dev.jasper.panel$" })'`.
  Characters that need Shift (e.g. `*`) don't arrive with `mods = ""`; use keypad keysyms like `KP_Multiply`.

## Theme

- The GNOME `color-scheme` gsetting is the source of truth; `hypr/scripts/theme.sh` applies it everywhere.
- GTK 4.24's CssProvider has a `prefers-color-scheme` property that apps must bind themselves. The panel and
  launcher bind it to `gtk-interface-color-scheme`; ironbar doesn't, so `@media (prefers-color-scheme)` never
  applies there. Instead ironbar runs with `-t $XDG_RUNTIME_DIR/ironbar-theme.css`, a one-line `@import` of
  `light.css` or `dark.css` that `theme.sh` rewrites; ironbar reloads it live (no restart).
- The wallpaper choice is stored only in the `~/.config/hypr/wallpaper.png` symlink target
  (`<name>-<scheme>.png`).
- Qt apps only pick up palette changes when restarted.

## Ironbar

- Use CSS sizes in multiples of 0.8px at the 1.25 scale, so they land on whole physical pixels. Icon sizes that
  are multiples of 4 do too (12 → 15 physical px).
- Avoid `/*` inside CSS comments: ironbar refuses to start.
- If you change `config.toml`, restart ironbar fully: kill it, wait until `pidof ironbar` is empty, then start it
  through `hyprctl dispatch` with the `-t` path above.
- The control icons are driven by `ironbar/status.sh watch <tab>` (one watcher per icon, 6 in total; more means a
  leak).

## Panel and launcher (GTK4, python-gobject)

- Both close when they lose focus. Starting them again while open closes them (the panel only does this when you
  open the same tab again). In tests, check no instance is left over before starting a new one, or the second
  start just closes the first.
- Keep a reference to `Gio.AppInfoMonitor` on the resident launcher or it stops receiving app changes.
  Refresh the results directly: `reset()` skips visible windows.
- The launcher's online lookups (`lookups.py`) call Open-Meteo, Frankfurter (`api.frankfurter.dev`; the old
  `.app` domain redirects) and Yahoo's chart/search endpoints (needs a User-Agent). Test them headlessly:
  `python3 -c 'import lookups as L; r = L.lookup("100 usd to cad"); print(r.fetch().title)'` from `hypr/scripts`.
- Testing a weather lookup saves the place to `~/.cache/dev.jasper.launcher/weather-place.json`, and launching
  apps records them in `history.json` there. Delete test entries afterwards.
- Testing "Enter copies" overwrites the user's clipboard and adds to cliphist. Save and restore it, starting
  `wl-copy` through `hyprctl dispatch` so it outlives the shell, and remove the test entry with `cliphist delete`.

## Notifications (`hypr/scripts/notifications.py`)

- Loads `libgtk4-layer-shell.so` with ctypes before importing Gtk; layer shell needs that order.
- Only one program can own `org.freedesktop.Notifications`. If mako or another daemon is running, the script
  exits with a message; stop the other one first. Restarting the daemon to test changes: kill the `python3`
  process (not the `sh -c` wrapper `exec_cmd` leaves), then start it through `hyprctl dispatch exec_cmd` with
  output redirected to a log. Notifying while none runs D-Bus-activates it from
  `~/.local/share/dbus-1/services` (systemd transient unit).
- The cards are opaque on purpose: Hyprland only blurs what's behind a layer surface when
  `decoration:blur:new_optimizations` is off, and it should stay on. Shadows are CSS inside the surface, so
  the surface has padding around the cards (and negative layer-shell margins to keep them aligned with windows).
- Animations are GTK CSS (`@keyframes`, `transition`, `transform`) plus a `Gtk.Revealer` per card; the
  Hyprland layer rule sets `no_anim` so they don't stack with Hyprland's.
- Test with `notify-send` (`-p` prints the id, `-A` adds actions and waits). The daemon's own interface is
  `dev.jasper.Notifications` at `/dev/jasper/Notifications` (Open, Dismiss, Clear, SetDnd), callable with
  `gdbus call`. Clear test notifications afterwards; the user's real ones are in the same history.

## Messages (`hypr/scripts/messages_service.py`, `messages.py`, `messages_tui.py`, `bt_map.py`)

- The user's real texts are private: don't screenshot the window or print message text. For tests, run
  `messages_service.py` with `STORE` pointing at a temp file and `bt_map.MapClient` replaced by a fake GObject with
  the same signals (`state-changed`, `messages`, `message-added`, `message-status`) and methods that emits sample
  messages and send events, then the window and `messages_tui.py` (in `kitty -o allow_remote_control=yes`, keys via
  `kitty @ send-text`) on a headless output (see Firefox below), with a runtime window rule for their classes.
  Check the real service through its log and counts from the store.
- Test on a private bus, never the session bus: the user's open `messages`/window restarts the real service
  (D-Bus activation) within seconds of it stopping, the fake one then just hands off to it and exits, and the
  test shows real texts. Run the fake service and the front end together under `dbus-run-session` with
  `XDG_DATA_HOME`/`XDG_CACHE_HOME` pointing at empty temp dirs (no activation file, no real store) and
  `GSETTINGS_BACKEND=memory`; start the front end only after `gdbus wait --session dev.jasper.messages.Service`
  and checking the owner's PID is the fake one.
- Outgoing messages are `pending-<n>` entries in the store until the phone lists them as sent; `Outbox` in
  `messages_service.py` keeps them in order per conversation. Pending ones sort after everything the phone lists
  (`messages_core.order_key`), because the phone dates a sent message when it sends it.
- The phone's MAP server (Android) rejects the `PeriodBegin` filter (Precondition Failed), returns the same
  `ConversationId` for every message, and lists newest first. The listing's `Subject` is the text with line breaks
  and some characters changed or cut off, so `Size != len(Subject)` messages get fetched with `Message1.Get`.
- obexd starts on demand (D-Bus activation), so `obex.service` showing as inactive is fine. Probe the phone with
  `dbus-python` on the session bus (`org.bluez.obex`, `Client1.CreateSession(addr, {"Target": "map"})`) and remove
  the session afterwards.
- Sending a test text costs a real SMS; only send to the user's own number, with his OK.

## Firefox

- `userChrome.css` makes `#main-window` the one tinted layer and clears the toolbox/toolbar/sidebar variables
  (`--toolbox-background-color`, `--toolbar-background-color`, `--sidebar-background-color`; names from Firefox
  162's `browser-colors.css`/`sidebar.css` in `browser/omni.ja`). Firefox updates can rename them.
- The same file puts tabs, URL bar and menu buttons in one row: `#navigator-toolbox` is a wrapping flex row,
  `#nav-bar` and `#nav-bar-customization-target` are `display: contents` so each button can get its own `order`,
  and the extensions, overflow and hamburger (`#PanelUI-button` in Firefox 162, not `#PanelUI-menu-button`)
  come after `#TabsToolbar`. Hamburger can't be dragged into the tab strip in customize mode, hence the CSS.
- Never edit `userChrome.css` with `sed -i` (or anything that replaces the file): the profile's copy is a symlink
  into this repo and it becomes a plain file, so the repo and the live file drift apart. Edit the repo file in place.
- Without `widget.transparent-windows` the window has no alpha and the chrome renders opaque. Hyprland's
  Firefox rule keeps opacity at 1.0 so pages aren't see-through.
- Profiles are in `~/.config/mozilla/firefox` (Firefox 147+). Don't kill the user's Firefox. Test in a throwaway
  instance on a headless output: `hyprctl output create headless`, then
  `firefox --new-instance --class fftest --profile /tmp/fftest` with a window rule sending `fftest` there.
  Remove the output afterwards.
- Firefox uses `~/.mozilla/firefox` whenever it exists, and only falls back to `~/.config/mozilla/firefox`
  otherwise. Even a `--profile /tmp/...` test run creates `~/.mozilla/firefox` (crash reports), and the user's
  next normal start then opens a new empty profile there (looks like being signed out with all data gone).
  After any test run, check that `~/.mozilla` doesn't exist and move it aside if it does (only once Firefox
  has quit).

## Removable storage

- Hyprland starts `hypr/scripts/automount.py` at login. It uses the UDisks 2 GI bindings; don't also run
  `udiskie`. Manual unmounts stick until reinsertion or the next login.

## Screenshots and measuring

- `grim -g "x,y wxh"` uses logical coordinates: the laptop screen is 1536x960 logical at scale 1.25 (1920x1200
  physical). The bar spans y 10–40 in physical pixels.
- grim and ImageMagick output files can appear 1–3 s late in the agent sandbox. Use fresh filenames and wait
  for the file before viewing it.
- Pixel-measure with `magick img.png -crop ... -threshold 60% txt:-` and parse the white pixels.
- Screenshots of the whole screen can show the user's private windows (mail, chats). Crop to the area under test.

## Don't

- Don't lock the screen for tests. The fingerprint reader can unlock it unexpectedly, and it interrupts the user.
- Don't run `sudo` (it needs a password). Package installs and removals are the user's job; tell them the
  command.
- Don't put secrets in the repo.
