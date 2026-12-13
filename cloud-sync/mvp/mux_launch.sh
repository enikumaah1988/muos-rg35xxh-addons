#!/bin/sh
# HELP: Google Drive と手動で同期
# ICON: app
# GRID: Drive Sync

. /opt/muos/script/var/func.sh
APP_BIN=python3
SETUP_APP "$APP_BIN" ""
set -e
export PYTHONDONTWRITEBYTECODE=1

app_dir=/run/muos/storage/application/google-drive-sync
: "${HOME:?}"
umask 077
config_dir="$HOME/.config/google-drive-sync"
mkdir -p "$config_dir"
if [ ! -e "$config_dir/profile.json" ]; then
    cp -n "$app_dir/profile.example.json" "$config_dir/profile.json"
fi
"$APP_BIN" "$app_dir/drive_gui.py" "$config_dir"
