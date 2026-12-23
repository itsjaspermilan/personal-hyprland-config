#!/usr/bin/env bash
# Hardware keys: change volume/brightness, then show the new level as a popup with a progress
# bar at the top centre (notifications.py draws notifications from app "osd" that way and keeps
# them out of the history). Each press replaces the previous popup instead of stacking a new one.
#   osd.sh volume up|down|mute
#   osd.sh mic mute
#   osd.sh brightness up|down
set -euo pipefail

step=5
idfile="${XDG_RUNTIME_DIR:-/tmp}/dev.jasper.osd.id"

# show <icon> <label> <percent>
show() {
	exec 9>"$idfile.lock"
	flock 9
	local id=0
	[[ -s $idfile ]] && id=$(<"$idfile")
	notify-send -a osd -u low -t 1500 -i "$1" -h "int:value:$3" -r "$id" -p "$2" "$3%" >"$idfile"
}

# read_volume <wpctl node>: sets $level (0-100) and $muted
read_volume() {
	local out
	out=$(wpctl get-volume "$1")
	level=$(awk '{ printf "%d", $2 * 100 + 0.5 }' <<<"$out")
	muted=false
	[[ $out == *MUTED* ]] && muted=true
	return 0
}

case "${1:-} ${2:-}" in
"volume up") wpctl set-volume -l 1 @DEFAULT_AUDIO_SINK@ "$step%+" ;;
"volume down") wpctl set-volume @DEFAULT_AUDIO_SINK@ "$step%-" ;;
"volume mute") wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle ;;
"mic mute") wpctl set-mute @DEFAULT_AUDIO_SOURCE@ toggle ;;
"brightness up") brightnessctl -q set "$step%+" ;;
"brightness down") brightnessctl -q set "$step%-" ;;
*)
	echo "usage: ${0##*/} volume up|down|mute | mic mute | brightness up|down" >&2
	exit 2
	;;
esac

case $1 in
volume)
	# Let the bar's volume icon update straight away (see ironbar/status.sh)
	~/.config/ironbar/status.sh refresh volume || true
	read_volume @DEFAULT_AUDIO_SINK@
	if $muted || ((level == 0)); then icon=audio-volume-muted-symbolic
	elif ((level < 34)); then icon=audio-volume-low-symbolic
	elif ((level < 67)); then icon=audio-volume-medium-symbolic
	else icon=audio-volume-high-symbolic
	fi
	$muted && label="Volume (muted)" || label=Volume
	show "$icon" "$label" "$level"
	;;
mic)
	read_volume @DEFAULT_AUDIO_SOURCE@
	if $muted; then
		show microphone-sensitivity-muted-symbolic "Microphone (muted)" "$level"
	else
		show audio-input-microphone-symbolic Microphone "$level"
	fi
	;;
brightness)
	level=$(brightnessctl -m | cut -d, -f4)
	show display-brightness-symbolic Brightness "${level%\%}"
	;;
esac
