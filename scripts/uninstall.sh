#!/usr/bin/env bash
# Completely removes dejavu, its systemd units, config, state DB, .deb backups, and logs.
# Usage: sudo ./scripts/uninstall.sh [--yes]
set -euo pipefail

# ---- pure-bash UI helpers (0 dependencies, matches dejavu CLI palette) ----
if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
    C_RESET=$'\033[0m'
    C_BOLD=$'\033[1m'
    C_BRAND=$'\033[1;38;2;122;162;247m'   # #7aa2f7
    C_ACCENT=$'\033[1;38;2;88;209;235m'   # #58d1eb
    C_OK=$'\033[1;38;2;46;204;113m'       # #2ecc71
    C_WARN=$'\033[1;38;2;241;196;15m'     # #f1c40f
    C_BAD=$'\033[1;38;2;255;95;86m'       # #ff5f56
    C_MUTED=$'\033[38;2;127;132;156m'     # #7f849c
    C_BORDER=$'\033[38;2;69;71;90m'       # #45475a
else
    C_RESET="" C_BOLD="" C_BRAND="" C_ACCENT="" C_OK="" C_WARN="" C_BAD="" C_MUTED="" C_BORDER=""
fi

banner() {
    printf "%b╭──────────────────────────────────────────────────────────────╮%b\n" "$C_BAD" "$C_RESET"
    printf "%b│%b  %b◈ %bdejavu%b  ·  %buninstaller%b                                    %b│%b\n" \
        "$C_BAD" "$C_RESET" "$C_BAD" "$C_ACCENT" "$C_BORDER" "$C_MUTED" "$C_RESET" "$C_BAD" "$C_RESET"
    printf "%b│%b    %bcomplete removal of binaries, units, config & backups%b     %b│%b\n" \
        "$C_BAD" "$C_RESET" "$C_MUTED" "$C_RESET" "$C_BAD" "$C_RESET"
    printf "%b╰──────────────────────────────────────────────────────────────╯%b\n\n" "$C_BAD" "$C_RESET"
}

step() { printf " %b[%s]%b %b%s%b\n" "$C_BRAND" "$1" "$C_RESET" "$C_BOLD" "$2" "$C_RESET"; }
ok()   { printf "   %b✔%b %s\n" "$C_OK" "$C_RESET" "$1"; }
warn() { printf "   %b▲%b %b%s%b\n" "$C_WARN" "$C_RESET" "$C_WARN" "$1" "$C_RESET"; }
bad()  { printf "   %b✖%b %b%s%b\n" "$C_BAD" "$C_RESET" "$C_BAD" "$1" "$C_RESET" >&2; }
note() { printf "   %b%s%b\n" "$C_MUTED" "$1" "$C_RESET"; }

AUTO_YES=0
for arg in "$@"; do
    case "$arg" in
        -y|--yes)
            AUTO_YES=1
            ;;
        -h|--help)
            banner
            printf " %bUsage:%b sudo %s [--yes]\n" "$C_BOLD" "$C_RESET" "$0"
            note "Completely removes dejavu, systemd units, config, state DB, .deb backups, and logs."
            exit 0
            ;;
        *)
            bad "unknown option: $arg"
            note "Usage: sudo $0 [--yes]"
            exit 1
            ;;
    esac
done

banner

if [ "$(id -u)" -ne 0 ]; then
    bad "run this as root: sudo $0"
    exit 1
fi

printf "%b╭─ %bWill permanently remove%b ────────────────────────────────────╮%b\n" "$C_WARN" "$C_BOLD" "$C_WARN" "$C_RESET"
printf "%b│%b  %b•%b /opt/dejavu                   %b(virtualenv)%b                %b│%b\n" "$C_WARN" "$C_RESET" "$C_BAD" "$C_RESET" "$C_MUTED" "$C_RESET" "$C_WARN" "$C_RESET"
printf "%b│%b  %b•%b /usr/local/bin/dejavu         %b(CLI symlink)%b               %b│%b\n" "$C_WARN" "$C_RESET" "$C_BAD" "$C_RESET" "$C_MUTED" "$C_RESET" "$C_WARN" "$C_RESET"
printf "%b│%b  %b•%b /etc/systemd/system/dejavu*   %b(timer & services)%b          %b│%b\n" "$C_WARN" "$C_RESET" "$C_BAD" "$C_RESET" "$C_MUTED" "$C_RESET" "$C_WARN" "$C_RESET"
printf "%b│%b  %b•%b /etc/apt/apt.conf.d/99dejavu  %b(APT override)%b              %b│%b\n" "$C_WARN" "$C_RESET" "$C_BAD" "$C_RESET" "$C_MUTED" "$C_RESET" "$C_WARN" "$C_RESET"
printf "%b│%b  %b•%b /etc/dejavu                   %b(config.toml)%b               %b│%b\n" "$C_WARN" "$C_RESET" "$C_BAD" "$C_RESET" "$C_MUTED" "$C_RESET" "$C_WARN" "$C_RESET"
printf "%b│%b  %b•%b /var/lib/dejavu               %b(state.db & .deb backups)%b   %b│%b\n" "$C_WARN" "$C_RESET" "$C_BAD" "$C_RESET" "$C_MUTED" "$C_RESET" "$C_WARN" "$C_RESET"
printf "%b│%b  %b•%b /var/log/dejavu               %b(logs)%b                      %b│%b\n" "$C_WARN" "$C_RESET" "$C_BAD" "$C_RESET" "$C_MUTED" "$C_RESET" "$C_WARN" "$C_RESET"
printf "%b│%b  %b•%b /run/dejavu.lock              %b(lock file)%b                 %b│%b\n" "$C_WARN" "$C_RESET" "$C_BAD" "$C_RESET" "$C_MUTED" "$C_RESET" "$C_WARN" "$C_RESET"
printf "%b╰──────────────────────────────────────────────────────────────╯%b\n\n" "$C_WARN" "$C_RESET"

if [ "$AUTO_YES" -ne 1 ]; then
    printf " %b?%b Continue and remove everything? %b[y/N]%b " "$C_WARN" "$C_RESET" "$C_MUTED" "$C_RESET"
    read -r reply
    case "$reply" in
        [yY]|[yY][eE][sS])
            printf "\n"
            ;;
        *)
            note "Cancelled — nothing was removed."
            exit 0
            ;;
    esac
fi

step "1/3" "Stopping and removing systemd units"
if command -v systemctl >/dev/null 2>&1; then
    systemctl disable --now dejavu.timer 2>/dev/null || true
    systemctl disable --now dejavu-postboot.service 2>/dev/null || true
    systemctl stop dejavu.service 2>/dev/null || true
fi

for unit in dejavu.service dejavu.timer dejavu-postboot.service; do
    rm -f "/etc/systemd/system/$unit"
done

if command -v systemctl >/dev/null 2>&1; then
    systemctl daemon-reload 2>/dev/null || true
    systemctl reset-failed dejavu.service dejavu.timer dejavu-postboot.service 2>/dev/null || true
fi
ok "Removed systemd units and reloaded daemon"

step "2/3" "Restoring APT unattended-upgrades configuration"
rm -f /etc/apt/apt.conf.d/99dejavu
if command -v systemctl >/dev/null 2>&1; then
    systemctl enable --now apt-daily-upgrade.timer 2>/dev/null || true
    systemctl enable --now unattended-upgrades.service 2>/dev/null || true
fi
ok "Removed /etc/apt/apt.conf.d/99dejavu"

step "3/3" "Deleting binary, virtualenv, config, state, backups, and logs"
rm -f /usr/local/bin/dejavu
rm -f /run/dejavu.lock
rm -rf /opt/dejavu /etc/dejavu /var/lib/dejavu /var/log/dejavu
ok "Removed all dejavu files and directories"

printf "\n"
printf "%b╭─ %bUninstall complete%b ─────────────────────────────────────────╮%b\n" "$C_OK" "$C_BOLD" "$C_OK" "$C_RESET"
printf "%b│%b  %b✔%b dejavu has been completely removed.                       %b│%b\n" "$C_OK" "$C_RESET" "$C_OK" "$C_RESET" "$C_OK" "$C_RESET"
printf "%b│%b  %bShared system packages (python3-apt, dpkg-repack, fzf)%b      %b│%b\n" "$C_OK" "$C_RESET" "$C_MUTED" "$C_RESET" "$C_OK" "$C_RESET"
printf "%b│%b  %bwere kept installed in case other tools use them.%b           %b│%b\n" "$C_OK" "$C_RESET" "$C_MUTED" "$C_RESET" "$C_OK" "$C_RESET"
printf "%b╰──────────────────────────────────────────────────────────────╯%b\n" "$C_OK" "$C_RESET"
