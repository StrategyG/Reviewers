#!/usr/bin/env bash
# Install (or remove) the scheduled GDE backup (R3.4, Fase 5).
#
# The backup itself is scripts/backup_db.sh (pg_dump + storage/
# tarball, retention 7). This script only schedules it:
#
#   scripts/schedule_backup.sh                 # install daily timer
#   scripts/schedule_backup.sh --dry-run       # print what it would do
#   scripts/schedule_backup.sh --uninstall     # remove the schedule
#   scripts/schedule_backup.sh --dest-dir DIR  # write units to DIR
#                                              # instead of installing
#                                              # (tests / dry-run)
#
# Scheduler, in order of preference:
#   1. systemd timer (deploy/systemd/gde-backup.{service,timer}) when
#      systemd is PID 1 — the normal case on Ubuntu 24.04. Installing
#      into /etc/systemd/system needs root; re-run with sudo, or pass
#      --dest-dir to stage the units somewhere writable first.
#   2. cron (crontab) when systemd is unavailable but cron is — one
#      line, `0 3 * * * <repo>/scripts/backup_db.sh`, idempotent
#      (any older gde-backup line is removed first).
#   3. Otherwise it fails with instructions instead of pretending a
#      backup is scheduled.
#
# The unit files carry @REPO_DIR@ / @USER@ placeholders; the installer
# substitutes the real repo directory and the invoking user. No
# credential is ever printed or written into a unit file.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SERVICE_SRC="$REPO_DIR/deploy/systemd/gde-backup.service"
TIMER_SRC="$REPO_DIR/deploy/systemd/gde-backup.timer"
DEST_DIR="/etc/systemd/system"
DRY_RUN=0
UNINSTALL=0
USER_NAME="${SUDO_USER:-${USER:-$(id -un)}}"

usage() {
    echo "Usage: $0 [--dry-run] [--uninstall] [--user USER] [--dest-dir DIR]" >&2
    exit 2
}

while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run) DRY_RUN=1 ;;
        --uninstall) UNINSTALL=1 ;;
        --user) shift; USER_NAME="${1:-}"; [ -n "$USER_NAME" ] || usage ;;
        --dest-dir) shift; DEST_DIR="${1:-}"; [ -n "$DEST_DIR" ] || usage ;;
        *) usage ;;
    esac
    shift
done

has_systemd() {
    [ -d /run/systemd/system ] && command -v systemctl >/dev/null 2>&1
}

render_unit() {
    # $1 = source template, $2 = destination file ("-" = stdout)
    if [ "$2" = "-" ]; then
        sed -e "s|@REPO_DIR@|$REPO_DIR|g" -e "s|@USER@|$USER_NAME|g" "$1"
    else
        sed -e "s|@REPO_DIR@|$REPO_DIR|g" -e "s|@USER@|$USER_NAME|g" "$1" > "$2"
    fi
}

install_systemd() {
    if [ "$DRY_RUN" -eq 1 ]; then
        echo "# --dry-run: units that would be installed to $DEST_DIR"
        render_unit "$SERVICE_SRC" -
        echo "# ---"
        render_unit "$TIMER_SRC" -
        return 0
    fi
    mkdir -p "$DEST_DIR"
    render_unit "$SERVICE_SRC" "$DEST_DIR/gde-backup.service"
    render_unit "$TIMER_SRC" "$DEST_DIR/gde-backup.timer"
    if [ "$DEST_DIR" = "/etc/systemd/system" ]; then
        systemctl daemon-reload
        systemctl enable --now gde-backup.timer
        systemctl status gde-backup.timer --no-pager | head -8
    else
        echo "Units written to $DEST_DIR (not installed — re-run without --dest-dir, with sudo, to install)."
    fi
    echo "Scheduled: gde-backup runs daily (OnCalendar=daily, Persistent=true)."
}

uninstall_systemd() {
    if systemctl list-unit-files gde-backup.timer >/dev/null 2>&1 \
        && systemctl is-enabled gde-backup.timer >/dev/null 2>&1; then
        systemctl disable --now gde-backup.timer || true
    fi
    rm -f /etc/systemd/system/gde-backup.service /etc/systemd/system/gde-backup.timer
    systemctl daemon-reload || true
    echo "Uninstalled: gde-backup timer/service removed."
}

install_cron() {
    local line="0 3 * * * $REPO_DIR/scripts/backup_db.sh  # gde-backup"
    if [ "$DRY_RUN" -eq 1 ]; then
        echo "# --dry-run: cron line that would be installed:"
        echo "$line"
        return 0
    fi
    (crontab -l 2>/dev/null | grep -v "gde-backup" || true; echo "$line") | crontab -
    echo "Scheduled: daily backup via cron (03:00)."
}

uninstall_cron() {
    (crontab -l 2>/dev/null | grep -v "gde-backup" || true) | crontab -
    echo "Uninstalled: gde-backup cron line removed."
}

if [ "$UNINSTALL" -eq 1 ]; then
    if has_systemd; then uninstall_systemd; elif command -v crontab >/dev/null 2>&1; then uninstall_cron; else
        echo "Nothing to uninstall: no systemd timer and no crontab." >&2
    fi
    exit 0
fi

if has_systemd; then
    install_systemd
elif command -v crontab >/dev/null 2>&1; then
    install_cron
else
    echo "ERROR: no scheduler found — this machine has neither systemd nor cron." >&2
    echo "Install one (e.g. 'sudo apt-get install -y cron'), then re-run $0." >&2
    exit 1
fi
