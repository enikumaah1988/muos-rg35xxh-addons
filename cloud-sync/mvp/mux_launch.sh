#!/bin/sh
# HELP: Google Drive と手動で同期
# ICON: gdrivesync
# GRID: Drive 同期

. /opt/muos/script/var/func.sh
APP_BIN=python3
SETUP_APP "$APP_BIN" ""
set -e
export PYTHONDONTWRITEBYTECODE=1

entry=${1:-${0%/*}}
case "${entry##*/}" in
    google-drive-sync)
        name=google-drive-sync
        template=profile.example.json ;;
    google-drive-sync-production)
        name=google-drive-sync-production
        template=profile.production.example.json ;;
    *) exit 1 ;;
esac
app_dir="/run/muos/storage/application/$name"
: "${HOME:?}"
umask 077
config_dir="$HOME/.config/$name"
mkdir -p "$config_dir"
if [ ! -e "$config_dir/profile.json" ]; then
    cp -n "$app_dir/$template" "$config_dir/profile.json"
fi
"$APP_BIN" "$app_dir/drive_gui.py" "$config_dir"
