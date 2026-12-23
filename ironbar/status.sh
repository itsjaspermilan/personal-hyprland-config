#!/usr/bin/env bash
# State of the bar's control icons (Notifications, Wi-Fi, Bluetooth, Volume, Power, Session) for ironbar.
#
# Each icon in config.toml runs `status.sh watch <module>` as its tooltip script. The watcher prints the
# tooltip text and pushes everything else over ironbar's IPC: the theme icon into the ironvar <module>_icon,
# whether to show the module into <module>_show, an optional text next to the icon into <module>_label,
# and the state classes (selected, warning, critical) onto
# the module, which style.css colours. "selected" marks the tab that is open in the control panel
# (hypr/scripts/panel.py); the panel writes that tab's name to $tab_file.
#
# Watchers re-check on a timer, or straight away when they get SIGUSR1:
#   status.sh watch <module>          run by ironbar
#   status.sh refresh [module...]     used by panel.py, osd.sh and notifications.py (no modules = all)
set -u

modules=(notifications wifi bluetooth volume power session)
state_classes=(selected warning critical unread)
run_dir="${XDG_RUNTIME_DIR:-/tmp}/dev.jasper.bar"
tab_file="${XDG_RUNTIME_DIR:-/tmp}/dev.jasper.panel.tab"

# Each check sets $icon (theme icon name; empty hides the module), $tip, $classes (space-separated) and
# optionally $label.

# hypr/scripts/notifications.py keeps its state in this file and refreshes the module when it changes.
notifications() {
	local count dnd
	read -r count dnd < <(python3 -c 'import json, sys
d = json.load(open(sys.argv[1]))
print(len(d["notifications"]), int(d["dnd"]))' "${XDG_RUNTIME_DIR:-/tmp}/dev.jasper.notifications.json" 2>/dev/null)
	count=${count:-0} dnd=${dnd:-0}
	local text="No notifications"
	((count == 1)) && text="1 notification"
	((count > 1)) && text="$count notifications"
	((count)) && label=$count classes=unread
	if ((dnd)); then
		icon=notifications-disabled-symbolic tip="Do not disturb, ${text,}"
	else
		icon=preferences-system-notifications-symbolic tip=$text
	fi
}

wifi() {
	if nmcli -t -f TYPE,STATE device | grep -qx 'ethernet:connected'; then
		icon=network-wired-symbolic tip=Wired
		return
	fi
	if [[ $(nmcli -t -f WIFI general) != enabled ]]; then
		icon=network-wireless-disabled-symbolic tip="Wi-Fi is off"
		return
	fi
	# SSID is the last field, so colons inside it (escaped as \:) stay in that field.
	local active signal ssid level
	active=$(nmcli -t -f ACTIVE,SIGNAL,SSID device wifi list --rescan no | grep -m1 '^yes:')
	if [[ -z $active ]]; then
		icon=network-wireless-offline-symbolic tip="Wi-Fi: not connected"
		return
	fi
	signal=$(cut -d: -f2 <<<"$active")
	ssid=$(cut -d: -f3- <<<"$active" | sed 's/\\:/:/g; s/\\\\/\\/g')
	if ((signal >= 80)); then level=excellent
	elif ((signal >= 60)); then level=good
	elif ((signal >= 40)); then level=ok
	elif ((signal >= 20)); then level=weak
	else level=none
	fi
	icon=network-wireless-signal-$level-symbolic tip="$ssid ($signal%)"
}

bluetooth() {
	local info devices
	info=$(bluetoothctl show 2>/dev/null)
	[[ -n $info ]] || return # no adapter: hide
	if [[ $info != *"Powered: yes"* ]]; then
		icon=bluetooth-disabled-symbolic tip="Bluetooth is off"
		return
	fi
	icon=bluetooth-active-symbolic
	devices=$(bluetoothctl devices Connected | cut -d' ' -f3- | paste -sd, - | sed 's/,/, /g')
	tip=${devices:-"Bluetooth is on"}
}

volume() {
	local out pct level
	out=$(wpctl get-volume @DEFAULT_AUDIO_SINK@ 2>/dev/null) || return # no audio: hide
	pct=$(awk '{ printf "%d", $2 * 100 + 0.5 }' <<<"$out")
	if [[ $out == *MUTED* ]]; then
		icon=audio-volume-muted-symbolic tip="Muted ($pct%)"
		return
	fi
	if ((pct >= 67)); then level=high
	elif ((pct >= 34)); then level=medium
	else level=low
	fi
	icon=audio-volume-$level-symbolic tip="Volume $pct%"
}

power() {
	local bat capacity status level
	bat=$(compgen -G '/sys/class/power_supply/BAT*' | head -n1)
	if [[ -z $bat ]]; then
		icon=ac-adapter-symbolic tip="On AC power"
		return
	fi
	capacity=$(<"$bat/capacity")
	status=$(<"$bat/status")
	level=$(((capacity + 10) / 20 * 20)) # nearest icon step: 0, 20, ... 100
	case $status in
	Charging) icon=battery-level-$level-charging-symbolic tip="Battery $capacity%, charging" ;;
	Full | "Not charging") icon=battery-level-100-charged-symbolic tip="Battery $capacity%, plugged in" ;;
	*)
		icon=battery-level-$level-symbolic tip="Battery $capacity%"
		if ((capacity <= 10)); then classes=critical
		elif ((capacity <= 25)); then classes=warning
		fi
		;;
	esac
}

session() {
	icon=system-shutdown-symbolic tip="Lock, log out, suspend, reboot, shut down"
}

# Seconds between checks; SIGUSR1 also wakes a watcher early.
interval() {
	case $1 in
	power) echo 30 ;;
	session | notifications) echo 3600 ;; # changes come with a refresh
	*) echo 10 ;;
	esac
}

# Print the pid of the module's running watcher, checking it is still ours (pids get reused).
own_watcher() {
	local pid
	pid=$(cat "$run_dir/$1.pid" 2>/dev/null) || return 1
	tr '\0' ' ' <"/proc/$pid/cmdline" 2>/dev/null | grep -q "status.sh watch $1" && echo "$pid"
}

watch() {
	local module=$1 period last_icon=- last_tip=- last_classes=- last_label='' c old parent due=0 now
	period=$(interval "$module")
	parent=$(awk '{ print $4 }' /proc/$$/stat)
	mkdir -p "$run_dir"
	# "ironbar reload" starts new watchers without stopping the old ones, so take over from them here.
	old=$(own_watcher "$module") && [[ $old != "$$" ]] && kill "$old" 2>/dev/null
	echo $$ >"$run_dir/$module.pid"
	trap '[[ $(cat "$run_dir/$module.pid" 2>/dev/null) == "$$" ]] && rm -f "$run_dir/$module.pid"' EXIT
	trap 'due=0' USR1

	while :; do
		# Ironbar quit (this watcher was reparented) or a newer watcher took over: stop.
		[[ $(awk '{ print $4 }' /proc/$$/stat) == "$parent" ]] || exit 0
		[[ $(cat "$run_dir/$module.pid" 2>/dev/null) == "$$" ]] || exit 0

		printf -v now '%(%s)T' -1
		if ((now >= due)); then
			due=$((now + period))
			icon='' tip='' classes='' label=''
			"$module"
			[[ $(cat "$tab_file" 2>/dev/null) == "$module" ]] && classes+=" selected"

			if [[ $icon != "$last_icon" ]]; then
				if [[ -n $icon ]]; then
					ironbar var set "${module}_icon" "icon:$icon" >/dev/null
					ironbar var set "${module}_show" true >/dev/null
				else
					ironbar var set "${module}_show" false >/dev/null
				fi
				last_icon=$icon
			fi
			if [[ $label != "$last_label" ]]; then
				ironbar var set "${module}_label" "$label" >/dev/null
				last_label=$label
			fi
			if [[ $classes != "$last_classes" ]]; then
				for c in "${state_classes[@]}"; do
					if [[ " $classes " == *" $c "* ]]; then
						ironbar style add-class "$module" "$c" >/dev/null
					else
						ironbar style remove-class "$module" "$c" >/dev/null
					fi
				done
				last_classes=$classes
			fi
			if [[ $tip != "$last_tip" ]]; then
				printf '%s\n' "$tip" || exit 0
				last_tip=$tip
			fi
		fi

		# Wake at least every 10s for the checks above, even when the module's own period is longer.
		sleep $((period < 10 ? period : 10)) &
		wait $!
		kill $! 2>/dev/null
	done
}

refresh() {
	(($#)) || set -- "${modules[@]}"
	local module pid
	for module; do
		pid=$(own_watcher "$module") && kill -USR1 "$pid"
	done
	return 0
}

usage() {
	echo "usage: ${0##*/} watch notifications|wifi|bluetooth|volume|power|session | refresh [module...]" >&2
	exit 2
}

case ${1:-} in
watch)
	[[ " ${modules[*]} " == *" ${2:-} "* ]] || usage
	watch "$2"
	;;
refresh)
	shift
	refresh "$@"
	;;
*) usage ;;
esac
