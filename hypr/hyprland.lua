-- Hyprland config (single file). Adwaita light/dark colours (see THEMES), no window borders.
-- Requires: ironbar (+ networkmanager bluez-utils wireplumber libpulse power-profiles-daemon for the control icons and panel) gtk4-layer-shell libnotify hyprpaper hyprlock hypridle hyprpolkitagent cliphist playerctl brightnessctl grim slurp swash wl-clipboard

---------- variables ----------
-- Hyprland default apps

TERMINAL     = "kitty"
FILE_MANAGER = "dolphin"
BROWSER      = "firefox"
EDITOR       = "gnome-text-editor --new-window"
CALCULATOR   = "gnome-calculator"

-- Monitors
MONITOR1 = ""
MONITOR2 = ""
MONITOR3 = ""
PRIMARY_MONITOR = MONITOR1

-- Workspaces
NUM_WPM = 3 -- Number of workspaces per monitor (Max 10)


---------- colors ----------
-- Adwaita colours for the light and dark themes. At load the GNOME color-scheme setting picks one;
-- hypr/scripts/theme.sh switches live with `hyprctl eval "set_theme('dark')"`.
-- Used by window shadows, group borders, the groupbar and the background behind the wallpaper (windows have no border).

THEMES = {
    light = {
        accent = "rgb(3584e4)", destructive = "rgb(e01b24)", fg = "rgb(333338)",
        surface = "rgb(ebebed)", inactive = "rgba(0000061f)", background = "rgb(fafafb)",
        shadow = "rgba(00000624)", shadow_inactive = "rgba(00000614)",
    },
    dark = {
        accent = "rgb(3584e4)", destructive = "rgb(c01c28)", fg = "rgb(ffffff)",
        surface = "rgb(2e2e32)", inactive = "rgba(ffffff1a)", background = "rgb(222226)",
        shadow = "rgba(00000666)", shadow_inactive = "rgba(00000640)",
    },
}

function set_theme(scheme)
    local c = THEMES[scheme] or THEMES.light
    hl.config({
        general = { col = { active_border = "rgb(ffffff)", inactive_border = c.inactive } },
        group = {
            col = {
                border_active = c.accent,
                border_inactive = c.inactive,
                border_locked_active = c.destructive,
                border_locked_inactive = c.inactive,
            },
            groupbar = {
                text_color = "rgb(ffffff)",
                text_color_inactive = c.fg,
                col = {
                    active = c.accent,
                    inactive = c.surface,
                    locked_active = c.destructive,
                    locked_inactive = c.surface,
                },
            },
        },
        decoration = { shadow = { color = c.shadow, color_inactive = c.shadow_inactive } },
        misc = { background_color = c.background, col = { splash = c.accent } },
    })
end

local function color_scheme()
    local gsettings = io.popen("gsettings get org.gnome.desktop.interface color-scheme 2>/dev/null")
    local value = gsettings and gsettings:read("*a") or ""
    if gsettings then gsettings:close() end
    return value:find("dark") and "dark" or "light"
end

set_theme(color_scheme())


---------- animations ----------
do
-- Default curves and animations, see https://wiki.hypr.land/Configuring/Advanced-and-Cool/Animations/

-- Default beziers
hl.curve("easeOutQuint",   { type = "bezier", points = { {0.23, 1},    {0.32, 1}    } })
hl.curve("easeInOutCubic", { type = "bezier", points = { {0.65, 0.05}, {0.36, 1}    } })
hl.curve("linear",         { type = "bezier", points = { {0, 0},       {1, 1}       } })
hl.curve("almostLinear",   { type = "bezier", points = { {0.5, 0.5},   {0.75, 1}    } })
hl.curve("quick",          { type = "bezier", points = { {0.15, 0},    {0.1, 1}     } })
hl.curve("overshoot",      { type = "bezier", points = { {0.5, 0.9}, {0.1, 1.1}     } })

-- Default springs
hl.curve("easy",           { type = "spring", mass = 1, stiffness = 500, dampening = 35 })
hl.curve("rubber",         { type = "spring", mass = 1, stiffness = 200,  dampening = 15 })

-- Animations
hl.animation({ leaf = "global",              enabled = true, speed = 3, bezier = "quick"                 })
hl.animation({ leaf = "windows",             enabled = true, speed = 3, spring = "easy",  style = "slide" })
hl.animation({ leaf = "workspaces",          enabled = true, speed = 2.5, bezier = "quick", style = "slide" })
hl.animation({ leaf = "specialWorkspaceIn",  enabled = true, speed = 2, bezier = "quick", style = "slide top"})
-- Hyprland reverses the slide direction on exit: "bottom" sends the scratchpad up.
hl.animation({ leaf = "specialWorkspaceOut", enabled = true, speed = 2, bezier = "quick", style = "slide bottom"})

end

---------- autostart ----------
do
-- Auto-start config
-- if you dont use UWSM add your auto start programs here, otherwise use XDG autostart https://wiki.archlinux.org/title/XDG_Autostart

hl.on("hyprland.start", function ()
    hl.exec_cmd("dbus-update-activation-environment --systemd --all")
    hl.exec_cmd("~/.config/hypr/scripts/theme.sh apply") -- light/dark theme; also starts ironbar
    hl.exec_cmd("~/.config/hypr/scripts/notifications.py") -- notifications and the volume/brightness popup
    hl.exec_cmd("~/.config/hypr/scripts/messages_service.py") -- texts from the phone over Bluetooth, with notifications
    hl.exec_cmd("~/.config/hypr/scripts/launcher.py --daemon") -- Super+Space launcher, kept resident
    hl.exec_cmd("~/.config/hypr/scripts/automount.py")
    hl.exec_cmd("hyprpaper")
    hl.exec_cmd("systemd-cat -t hypridle hypridle") -- locks before suspend (lid close) and when idle, see hypridle/hypridle.conf; log (with hyprlock): journalctl --user -t hypridle
    hl.exec_cmd("/usr/lib/hyprpolkitagent/hyprpolkitagent")
    hl.exec_cmd("wl-paste --watch cliphist store")
    hl.exec_cmd("xhost +SI:localuser:root")
    hl.exec_cmd("~/.config/hypr/scripts/ssh-add-kwallet.sh") -- finish PAM wallet login before loading the SSH key

    -- Launch directly so Hyprland can associate each workspace rule with its child process.
    hl.exec_cmd(TERMINAL, { workspace = "1" })
    hl.exec_cmd(TERMINAL, { workspace = "1" })
    hl.exec_cmd(BROWSER, { workspace = "2 silent" })
    hl.exec_cmd(TERMINAL .. " -e ~/.local/bin/messages", { workspace = "special silent", no_initial_focus = true })
end)

end

---------- decorations ----------
do
-- Look and feel configuration

hl.config({
    general = {
        gaps_in = 3,
        -- No top gap: the bar's layer surface already includes the 8px under it (room for its shadow).
        gaps_out = { top = 0, right = 8, bottom = 8, left = 8 },
        border_size = 0, -- no window borders; focus shows through inactive_opacity
        extend_border_grab_area = 10,
        resize_on_border = true,
    },
    decoration = {
        dim_inactive = false,
        dim_strength = 0.3,
        dim_special = 0.3,
        rounding = 6,
        border_part_of_window = false,
        active_opacity = 0.95,
        inactive_opacity = 0.55,
        fullscreen_opacity = 1,
        blur = {
            size = 5,
            passes = 4,
            special = true,
        },
        -- Soft Adwaita-like shadow (Hyprland's default is a tight, nearly opaque one that looks like a dark border);
        -- the colours are in THEMES
        shadow = {
            range = 16,
            render_power = 3,
            offset = { 0, 0 }, -- centred, so it falls evenly on every side
        },
    },
})

end

---------- environment ----------
do
-- Environmental variables (for reference https://wiki.hypr.land/Configuring/Advanced-and-Cool/Environment-variables/)
-- if you use UWSM, define your variables in ~/.config/uwsm/env
-- if you don't use UWSM, define your variables here (e.g. hl.env("QT_QPA_PLATFORM", "wayland"))

hl.env("SSH_AUTH_SOCK", "/run/user/1000/ssh-agent.socket") -- systemd user ssh-agent.socket

-- if you have an NVIDIA GPU uncomment the following lines:

-- hl.env("GBM_BACKEND", "nvidia-drm") -- force GBM as a backend
-- hl.env("__GLX_VENDOR_LIBRARY_NAME", "nvidia") -- force GBM as a backend
-- hl.env("LIBVA_DRIVER_NAME", "nvidia") -- Hardware acceleration on NVIDIA GPUs
-- hl.env("__GL_GSYNC_ALLOWED", "1") -- Controls if G-Sync capable monitors should use Variable Refresh Rate (VRR)

end

---------- inputs ----------
do
-- Input configuration

hl.config({
    input = {
        -- sensitivity = -0.25,
        accel_profile = "flat",
        kb_options = "ctrl:nocaps",
        touchpad = {
            natural_scroll = true,
        },
    },
    -- Uncomment the section below to enable software cursors; this can help with cursor display or behavior issues
    -- cursor = {
    --     no_hardware_cursors = 1,
    -- },
})

-- Stop the swipe at the last workspace instead of creating an empty one
hl.config({ gestures = { workspace_swipe_create_new = false } })
hl.gesture({ fingers = 3, direction = "horizontal", action = "workspace" })
hl.gesture({ fingers = 4, direction = "down",       action = "close" })
local scratchpad = os.getenv("HOME") .. "/.local/lib/hyprland/scratchpad.so"
local plugin = io.open(scratchpad, "r")
if plugin then
    plugin:close()
    if not hl.plugin.scratchpad then
        hl.exec_cmd('hyprctl plugin load "$HOME/.local/lib/hyprland/scratchpad.so"')
    end
    hl.gesture({ fingers = 3, direction = "vertical", action = {
        start = function(e)
            if hl.plugin.scratchpad then hl.plugin.scratchpad.start(e.direction == "DOWN") end
        end,
        update = function(e)
            if hl.plugin.scratchpad then hl.plugin.scratchpad.update(e.delta.y) end
        end,
        finish = function(e)
            if hl.plugin.scratchpad then hl.plugin.scratchpad.finish(e.cancelled) end
        end,
    } })
end

end

---------- binds ----------
do
local mainMod = "SUPER"
local launchPrefix = "uwsm app -- " -- if you are not using UWSM, make this empty (e.g. "")

-- AZERTY fix: the number-row keys emit symbols (& é " ' ...) without Shift, so
-- binding to the digit characters fails. Bind by physical keycode instead.
-- Digit d -> evdev keycode: 1..9 => 10..18, 0 => 19
local function digitCode(d)
    return "code:" .. (d == 0 and 19 or (9 + d))
end

---------------------------
---- WINDOW MANAGEMENT ----
---------------------------

-- Window manipulation
hl.bind(mainMod .. " + Escape",      hl.dsp.exec_cmd("hyprctl kill"))
hl.bind(mainMod .. " + Q",           hl.dsp.window.close())
hl.bind(mainMod .. " + ALT + Space", hl.dsp.window.float({ action = "toggle" }))
hl.bind(mainMod .. " + D",           hl.dsp.window.fullscreen({ mode = 1 }))
hl.bind(mainMod .. " + F",           hl.dsp.window.fullscreen())
hl.bind(mainMod .. " + J",           hl.dsp.layout("togglesplit"))

-- IJKL arrows: ALT + I/J/K/L sends Up/Left/Down/Right to the active window
hl.bind("ALT + J", hl.dsp.send_shortcut({ mods = "", key = "Left" }),  { repeating = true })
hl.bind("ALT + K", hl.dsp.send_shortcut({ mods = "", key = "Down" }),  { repeating = true })
hl.bind("ALT + I", hl.dsp.send_shortcut({ mods = "", key = "Up" }),    { repeating = true })
hl.bind("ALT + L", hl.dsp.send_shortcut({ mods = "", key = "Right" }), { repeating = true })

-- Change focus
hl.bind(mainMod .. " + Left",  hl.dsp.focus({ direction = "left" }))
hl.bind(mainMod .. " + Right", hl.dsp.focus({ direction = "right" }))
hl.bind(mainMod .. " + Up",    hl.dsp.focus({ direction = "up" }))
hl.bind(mainMod .. " + Down",  hl.dsp.focus({ direction = "down" }))
hl.bind("ALT + Tab",           hl.dsp.window.cycle_next({ next = false }))
hl.bind("ALT + SHIFT + Tab",   hl.dsp.window.cycle_next())
-- Super + Tab / Super + Shift + Tab: next / previous desktop, wrapping around
hl.bind(mainMod .. " + Tab",         hl.dsp.exec_cmd("~/.config/hypr/scripts/ws-toggle.sh"))
hl.bind(mainMod .. " + SHIFT + Tab", hl.dsp.exec_cmd("~/.config/hypr/scripts/ws-toggle.sh prev"))

-- Move active window around workspaces & monitors
hl.bind(mainMod .. " + SHIFT + Up",                   hl.dsp.window.move({ direction = "u" }))
hl.bind(mainMod .. " + SHIFT + Right",                hl.dsp.window.move({ direction = "r" }))
hl.bind(mainMod .. " + SHIFT + Left",                 hl.dsp.window.move({ direction = "l" }))
hl.bind(mainMod .. " + SHIFT + Down",                 hl.dsp.window.move({ direction = "d" }))
hl.bind(mainMod .. " + SHIFT + CONTROL + " .. digitCode(1), hl.dsp.window.move({ monitor = MONITOR1 }))
hl.bind(mainMod .. " + SHIFT + CONTROL + " .. digitCode(2), hl.dsp.window.move({ monitor = MONITOR2 }))
hl.bind(mainMod .. " + SHIFT + CONTROL + " .. digitCode(3), hl.dsp.window.move({ monitor = MONITOR3 }))
hl.bind(mainMod .. " + SHIFT + mouse_up",             hl.dsp.window.move({ monitor   = "-1" }))
hl.bind(mainMod .. " + SHIFT + mouse_down",           hl.dsp.window.move({ monitor   = "+1" }))
hl.bind(mainMod .. " + CONTROL + SHIFT + Right",      hl.dsp.window.move({ workspace = "m+1" }))
hl.bind(mainMod .. " + CONTROL + SHIFT + Left",       hl.dsp.window.move({ workspace = "m-1" }))
hl.bind(mainMod .. " + CONTROL + SHIFT + mouse_up",   hl.dsp.window.move({ workspace = "m-1" }))
hl.bind(mainMod .. " + CONTROL + SHIFT + mouse_down", hl.dsp.window.move({ workspace = "m+1" }))
-- Super + Shift + 1-3: move the window to that desktop and follow it
for i = 1, NUM_WPM do
    hl.bind(mainMod .. " + SHIFT + " .. digitCode(i % 10), hl.dsp.window.move({ workspace = i }))
end
for i = 1, NUM_WPM do
    local key = i % 10
    hl.bind(mainMod .. " + SHIFT + ALT + " .. digitCode(key), hl.dsp.window.move({ workspace = "m~" .. i, follow = false }))
end

-- Move & Resize with mouse
hl.bind(mainMod .. " + mouse:272", hl.dsp.window.drag())
hl.bind(mainMod .. " + mouse:273", hl.dsp.window.resize())

-- Zoom
local function zoomfunction(value)
    local zoomvalue = hl.get_config("cursor:zoom_factor")
    if (zoomvalue + value) > 3.0 then
        hl.config({ cursor = { zoom_factor = 3.0 } })
    elseif (zoomvalue + value) < 1.0 then
        hl.config({ cursor = { zoom_factor = 1.0 } })
    else
        hl.config({ cursor = { zoom_factor = zoomvalue + value } })
    end
end
hl.bind(mainMod .. " + Minus", function() zoomfunction(-0.3) end, { repeating = true})
hl.bind(mainMod .. " + Plus", function() zoomfunction(0.3) end, { repeating = true })

--# Zoom with keypad
hl.bind(mainMod .. " + code:82", function() zoomfunction(-0.3) end, { repeating = true })
hl.bind(mainMod .. " + code:86", function() zoomfunction(0.3) end, { repeating = true })


------------------
---- LAUNCHER ----
------------------

hl.bind(mainMod .. " + Return",     hl.dsp.exec_cmd(launchPrefix .. TERMINAL))
hl.bind(mainMod .. " + E",          hl.dsp.exec_cmd(launchPrefix .. FILE_MANAGER))
hl.bind(mainMod .. " + T",          hl.dsp.exec_cmd(launchPrefix .. EDITOR))
hl.bind(mainMod .. " + C",          hl.dsp.exec_cmd(launchPrefix .. CALCULATOR))
hl.bind("XF86Calculator",           hl.dsp.exec_cmd(launchPrefix .. CALCULATOR))
hl.bind(mainMod .. " + W",          hl.dsp.exec_cmd(launchPrefix .. BROWSER))
hl.bind("CONTROL + SHIFT + Escape", hl.dsp.exec_cmd(launchPrefix .. TERMINAL .. " -e btop"))
hl.bind(mainMod .. " + M",          hl.dsp.exec_cmd("~/.config/hypr/scripts/panel.py wifi"))
hl.bind(mainMod .. " + SHIFT + D",  hl.dsp.exec_cmd("~/.config/hypr/scripts/theme.sh toggle")) -- light/dark
hl.bind(mainMod .. " + SHIFT + W",  hl.dsp.exec_cmd("~/.config/hypr/scripts/theme.sh wallpaper next"))
hl.bind(mainMod .. " + Space",      hl.dsp.exec_cmd("~/.config/hypr/scripts/launcher.sh"))
hl.bind(mainMod .. " + L",          hl.dsp.exec_cmd("hyprlock"))
hl.bind(mainMod .. " + ALT + C",    hl.dsp.exec_cmd("~/.config/hypr/scripts/panel.py session"))

---------------------------
---- HARDWARE CONTROLS ----
---------------------------

-- Audio (osd.sh changes the level, shows the popup and updates the bar's volume icon)
local osd = "~/.config/hypr/scripts/osd.sh "
hl.bind("XF86AudioRaiseVolume", hl.dsp.exec_cmd(osd .. "volume up"),   { locked = true, repeating = true })
hl.bind("XF86AudioLowerVolume", hl.dsp.exec_cmd(osd .. "volume down"), { locked = true, repeating = true })
hl.bind("XF86AudioMute",        hl.dsp.exec_cmd(osd .. "volume mute"), { locked = true })
hl.bind("XF86AudioMicMute",     hl.dsp.exec_cmd(osd .. "mic mute"),    { locked = true })

-- Media
hl.bind("XF86AudioPlay",  hl.dsp.exec_cmd("playerctl play-pause"),   { locked = true })
hl.bind("XF86AudioPause", hl.dsp.exec_cmd("playerctl play-pause"),   { locked = true })
hl.bind("XF86AudioNext",  hl.dsp.exec_cmd("playerctl next"),     { locked = true })
hl.bind("XF86AudioPrev",  hl.dsp.exec_cmd("playerctl previous"), { locked = true })

-- Brightness
hl.bind("XF86MonBrightnessUp",   hl.dsp.exec_cmd(osd .. "brightness up"),   { locked = true, repeating = true })
hl.bind("XF86MonBrightnessDown", hl.dsp.exec_cmd(osd .. "brightness down"), { locked = true, repeating = true })

-------------------
---- UTILITIES ----
-------------------

-- Screen Capture
hl.bind(mainMod .. " + P",     hl.dsp.exec_cmd("hyprpicker -a -n"))
hl.bind("Print",               hl.dsp.exec_cmd("~/.config/hypr/scripts/screenshot.sh region"))
hl.bind(mainMod .. " + Print", hl.dsp.exec_cmd("~/.config/hypr/scripts/screenshot.sh full"))

-- Clipboard
hl.bind(mainMod .. " + V", hl.dsp.exec_cmd("~/.config/hypr/scripts/clipboard.sh"))

-- Notifications
hl.bind(mainMod .. " + A", hl.dsp.exec_cmd("~/.config/hypr/scripts/panel.py notifications"))

-------------------------------
---- WORKSPACES & MONITORS ----
-------------------------------

-- Super + 1-3: go to that desktop
for i = 1, NUM_WPM do
    hl.bind(mainMod .. " + " .. digitCode(i % 10), hl.dsp.focus({ workspace = i }))
end

-- Focus on workspace number
-- Absolute
for i = 1, NUM_WPM do
    local key = i % 10
    hl.bind(mainMod .. " + ALT + " .. digitCode(key), hl.dsp.focus({ workspace = i }))
end
-- Relative
for i = 1, NUM_WPM do
    local key = i % 10
    hl.bind(mainMod .. " + CONTROL + " .. digitCode(key), hl.dsp.focus({ workspace = "m~" .. i }))
end

-- Move to adjacent workspaces and next empty on a given monitor
hl.bind(mainMod .. " + CONTROL + Right",       hl.dsp.focus({ workspace = "m+1" }))
hl.bind(mainMod .. " + CONTROL + Left",        hl.dsp.focus({ workspace = "m-1" }))

-- Scroll through existing workspaces & monitors
hl.bind(mainMod .. " + mouse_down",           hl.dsp.focus({ workspace = "m-1" }))
hl.bind(mainMod .. " + mouse_up",             hl.dsp.focus({ workspace = "m+1" }))
hl.bind(mainMod .. " + CONTROL + mouse_up",   hl.dsp.focus({ workspace = "m-1" }))
hl.bind(mainMod .. " + CONTROL + mouse_down", hl.dsp.focus({ workspace = "m+1" }))

-- Special workspace (scratchpad)
hl.bind(mainMod .. " + SHIFT + S", hl.dsp.window.move({ workspace = "special" }))
hl.bind(mainMod .. " + S",         hl.dsp.workspace.toggle_special())

end

---------- misc ----------
do
hl.config({
    dwindle = {
        preserve_split = true,
    },
    ecosystem = {
        no_update_news = true,
        no_donation_nag = true,
    },
    misc = {
        middle_click_paste = false,
        enable_swallow = false,
        vrr = 3,
        key_press_enables_dpms = true, -- any key or mouse move wakes a screen that hypridle turned off
        mouse_move_enables_dpms = true,
    },
    render = {
        direct_scanout = 2,
        -- Use the option below if you find games constantly black screening for a couple seconds whenever direct scanout enables/disables
        -- non_shader_cm = 0,
    },
    xwayland = {
        force_zero_scaling = true
    },
})

end

---------- monitors ----------
do
-- Monitor wiki https://wiki.hypr.land/Configuring/Basics/Monitors/
-- Example: output can be found with hyprctl monitors. Edit variables.lua for the monitor outputs instead of here directly
-- hl.monitor({
--     output    = MONITOR1,
--     mode      = "1920x1080@60",
--     position  = "0x0",
--     scale     = "1",
-- })

hl.monitor({
    output    = MONITOR1,
    mode      = "preferred",
    position  = "auto",
    scale     = "1.25", -- 14" 1920x1200 panel: 1536x960 logical, ~130 dpi
})

end

---------- windowrules ----------
do
-- Window rules wiki https://wiki.hypr.land/Configuring/Basics/Window-Rules/

-- Generic floating position
hl.window_rule({ match = { float = true }, persistent_size = true })

-- Picture-in-Picture
hl.window_rule({
    match             = { title = "^([Pp]icture[-\\s]?[Ii]n[-\\s]?[Pp]icture)(.*)$" },
    float             = true,
    keep_aspect_ratio = true,
    size              = { "max(monitor_w, monitor_h)*0.25", "min(monitor_w, monitor_h)*0.25" },
    pin               = true,
})

-- Gaming
local gamingApps = "^(steam_app.*|gamescope)$"
local gamingWorkspace = "name:gaming"

hl.window_rule({ match = { content = "game" }, workspace = gamingWorkspace })
hl.window_rule({ match = { xdg_tag = "^(.*game.*)$" }, workspace = gamingWorkspace, fullscreen_state = 2, content = "game", sync_fullscreen = true })
hl.window_rule({ match = { class = gamingApps }, workspace = gamingWorkspace })
hl.window_rule({ match = { class = "^(steam)$", title = "^(Friends List)$" }, float = true })
hl.window_rule({ match = { class = "^(steam)$", title = "^(Launching\\.{3})$" }, float = true, center = true, workspace = gamingWorkspace })
hl.window_rule({
    match = {
        class         = gamingApps,
        title         = "^(.+)$",
        initial_title = "negative:^(.*\\\\home\\\\.*)$",
    },
    content          = "game",
    decorate         = false,
    fullscreen_state = 2,
    size             = { "monitor_w", "monitor_h" },
    sync_fullscreen  = true,
})
hl.window_rule({
    match = {
        class         = "^(steam_app.*)$",
        initial_title = "^$",
    },
    center           = true,
    float            = true,
    fullscreen       = false,
    fullscreen_state = 0,
    workspace        = gamingWorkspace,
})

-- Apps
hl.window_rule({ match = { class = "^(.*\\.exe)$", float = true }, monitor = PRIMARY_MONITOR, center = true, fullscreen_state = 0 })
hl.window_rule({ match = { class = "^(.*[Ll]auncher.*)$" }, float = true, monitor = PRIMARY_MONITOR })
hl.window_rule({ match = { class = "^(vesktop|discord)$" }, monitor = PRIMARY_MONITOR })
hl.window_rule({ match = { class = "^(.*[Cc]alc.*)$" }, float = true, size = { "max(monitor_w, monitor_h)*0.17", "min(monitor_w, monitor_h)*0.43" } })
hl.window_rule({ match = { class = "^(org\\.kde\\.keditfiletype)$" }, float = true })
hl.window_rule({ match = { class = "^(org\\.kde\\.ark)$" }, size = { "max(monitor_w, monitor_h)*0.40", "min(monitor_w, monitor_h)*0.40" } })
hl.window_rule({ match = { class = "^(.*swash)$", title = "^(Swash)$" }, min_size = { "max(monitor_w, monitor_h)*0.35", "min(monitor_w, monitor_h)*0.35" }, float = true })
hl.window_rule({
    match = {
        class = "^(org\\.kde\\.dolphin)$",
        title = "negative:^(Moving.*|Create New.*|Extract.*|Compress.*|Copying.*|Progress.*|Configure.*|Properties.*|Choose\\sApplication.*)$",
    },
    float = true,
    size = { "max(monitor_w, monitor_h)*0.50", "min(monitor_w, monitor_h)*0.55" },
    move = {
        "max(20, min(cursor_x - (window_w*0.50), monitor_w - window_w + 20))", -- X axis clamping
        "max(20, min(cursor_y - 50, monitor_h - window_h + 20))" -- Y axis clamping
    },
})

-- Opacity Overrides
local terminals = "^(kitty|ghostty|[Kk]onsole|Alacritty|gnome-terminal|xfce[0-9]?-terminal)$"

hl.window_rule({ match = { class = "^(firefox|zen)$" }, opacity = "1.0 override" })
hl.window_rule({ match = { class = "^(dev\\.jasper\\.messages)$" }, opacity = "1.0 override" }) -- see-through via its own CSS, so the text stays solid
hl.window_rule({ match = { class = terminals }, opacity = "1.0 override 0.6 override" }) -- Override opacity in favor of terminal settings for opacity. If your terminal doesn't support transparency, you can remove this rule.
hl.window_rule({ match = { class = "^(mpv|org.kde.haruna|.*plex.*|org\\.kde\\.gwenview|.*vlc.*)$" }, opacity = "1.0 override" })

-- Float Utility Windows
local floatApps = {
    { class = "^(kvantummanager|qt[56]ct|nwg-look)$" },
    { class = "^(org.pulseaudio.pavucontrol|blueman-manager|nm-applet|nm-connection-editor)$" },
    { title = "^(Winetricks.*|Protontricks.*)$" },
}
for _, m in ipairs(floatApps) do hl.window_rule({ match = m, float = true }) end

-- Float Common Modals
local modalMatches = {
    { title = "^(Open|Authentication Required|Add Folder to Workspace|Choose Files|Save As|Confirm to replace files|File Operation Progress)$" },
    { initial_title = "^(Open File)$" },
    { class = "^([Xx]dg-desktop-portal-gtk)$" },
    { title = "^(File Upload|Choose wallpaper|Library)(.*)$" },
    { class = "^(.*dialog.*)$" },
    { title = "^(.*dialog.*)$" },
    { class = "^(hyprland-share-picker)$"},
}
for _, m in ipairs(modalMatches) do hl.window_rule({ match = m, float = true }) end

-- Ignore maximize requests from all apps. You'll probably like this.
hl.window_rule({
    name  = "suppress-maximize-events",
    match = { class = ".*" },
    suppress_event = "maximize",
})

-- Fix some dragging issues with XWayland
hl.window_rule({
    name  = "fix-xwayland-drags",
    match = {
        class      = "^$",
        title      = "^$",
        xwayland   = true,
        float      = true,
        fullscreen = false,
        pin        = false,
    },
    no_focus = true,
})

-- Control panel popup (scripts/panel.py): floats just below the bar, right-aligned with it
hl.window_rule({
    match = { class = "^dev\\.jasper\\.panel$" },
    float = true,
    pin = true,
    border_size = 0,
    rounding = 12, -- matches the card's corners in panel.py, so the shadow follows them
    opacity = "1.0 override", -- no text showing through from below
    move = { "monitor_w - window_w - 8", "40" },
})

-- App launcher and clipboard picker (scripts/launcher.py): centred, a fifth of the way down the screen
hl.window_rule({
    match = { class = "^dev\\.jasper\\.launcher$" },
    float = true,
    pin = true,
    border_size = 0,
    rounding = 12, -- matches the card's corners in launcher.py, so the shadow follows them
    animation = "popin 100%", -- fade in and out in place instead of sliding
    opacity = "1.0 override", -- no text showing through from below
    move = { "(monitor_w - window_w) / 2", "monitor_h * 0.2" },
})

-- Layer rules: blur behind the bar
hl.layer_rule({
  name = "shell-blur",
  match = { namespace = "^ironbar$" },
  no_anim = true,
  ignore_alpha = 0.3,
  blur = true,
  blur_popups = true,
})

-- Notification cards and the volume/brightness popup (scripts/notifications.py) animate themselves in GTK.
-- They're opaque: layer blur only picks up what's behind it with blur:new_optimizations off.
hl.layer_rule({
  name = "notifications",
  match = { namespace = "^(notifications|osd)$" },
  no_anim = true,
})

end

---------- workspaces ----------
do
-- Workspace rules wiki https://wiki.hypr.land/Configuring/Basics/Workspace-Rules/
-- Add your workspace rules here. Increment the workspace number as you go. Do not have duplicate workspaces.
hl.workspace_rule({ workspace = "name:gaming", monitor = PRIMARY_MONITOR, default = true })
hl.workspace_rule({ workspace = "1", monitor = MONITOR1, default = true, persistent = true })
hl.workspace_rule({ workspace = "2", monitor = MONITOR1, default = true, persistent = true })
hl.workspace_rule({ workspace = "3", monitor = MONITOR1, default = true, persistent = true })
-- hl.workspace_rule({ workspace = "4", monitor = MONITOR2, default = true, persistent = true })
-- hl.workspace_rule({ workspace = "5", monitor = MONITOR2, default = true, persistent = true })
-- hl.workspace_rule({ workspace = "6", monitor = MONITOR2, default = true, persistent = true })

-- For other layouts such as scrolling, see example below
-- hl.workspace_rule({ workspace = "1", monitor = MONITOR1, default = true, persistent = true, layout = "scrolling" })

end
