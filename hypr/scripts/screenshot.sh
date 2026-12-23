#!/bin/sh
# Usage: screenshot.sh region|full  -> opens the shot in swash for annotation
name="swash-$(date +'%Y-%m-%d_%H:%M:%S').png"
case "$1" in
  region) geom=$(slurp) || exit 0; grim -g "$geom" - ;;
  *) grim - ;;
esac | swash --stdin --name "$name"
