#!/usr/bin/env bash
# Installs dejavu on this machine. Run it from a copy of the project: sudo ./scripts/install.sh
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
    IS_TTY=1
else
    C_RESET="" C_BOLD="" C_BRAND="" C_ACCENT="" C_OK="" C_WARN="" C_BAD="" C_MUTED="" C_BORDER=""
    IS_TTY=0
fi

banner() {
    printf "%b╭──────────────────────────────────────────────────────────────╮%b\n" "$C_BRAND" "$C_RESET"
    printf "%b│%b  %b◈ %bdejavu%b  ·  %binstaller%b                                      %b│%b\n" \
        "$C_BRAND" "$C_RESET" "$C_BRAND" "$C_ACCENT" "$C_BORDER" "$C_MUTED" "$C_RESET" "$C_BRAND" "$C_RESET"
    printf "%b│%b    %bsoak-aware apt upgrades with health checks & rollback%b     %b│%b\n" \
        "$C_BRAND" "$C_RESET" "$C_MUTED" "$C_RESET" "$C_BRAND" "$C_RESET"
    printf "%b╰──────────────────────────────────────────────────────────────╯%b\n\n" "$C_BRAND" "$C_RESET"
}

step() { printf " %b[%s]%b %b%s%b\n" "$C_BRAND" "$1" "$C_RESET" "$C_BOLD" "$2" "$C_RESET"; }
ok()   { printf "   %b✔%b %s\n" "$C_OK" "$C_RESET" "$1"; }
warn() { printf "   %b▲%b %b%s%b\n" "$C_WARN" "$C_RESET" "$C_WARN" "$1" "$C_RESET"; }
bad()  { printf "   %b✖%b %b%s%b\n" "$C_BAD" "$C_RESET" "$C_BAD" "$1" "$C_RESET" >&2; }
note() { printf "   %b%s%b\n" "$C_MUTED" "$1" "$C_RESET"; }

# Runs a command quietly with a spinner; dumps the tail of its log on failure.
run_step() {
    local label="$1"
    shift
    local log_file
    log_file="$(mktemp /tmp/dejavu-install.XXXXXX)"

    if [ "$IS_TTY" -eq 1 ]; then
        "$@" >"$log_file" 2>&1 &
        local pid=$!
        local frames=('⠋' '⠙' '⠹' '⠸' '⠼' '⠴' '⠦' '⠧' '⠇' '⠏')
        local i=0
        while kill -0 "$pid" 2>/dev/null; do
            printf "\r   %b%s%b %s" "$C_ACCENT" "${frames[$i]}" "$C_RESET" "$label"
            i=$(( (i + 1) % ${#frames[@]} ))
            sleep 0.1
        done
        local code=0
        wait "$pid" || code=$?
        printf "\r\033[K"
    else
        local code=0
        "$@" >"$log_file" 2>&1 || code=$?
    fi

    if [ "$code" -eq 0 ]; then
        ok "$label"
        rm -f "$log_file"
        return 0
    else
        bad "$label (exit $code)"
        printf "\n%b── last lines of output ───────────────────────────────────────%b\n" "$C_BAD" "$C_RESET" >&2
        tail -n 20 "$log_file" >&2
        printf "%b───────────────────────────────────────────────────────────────%b\n" "$C_BAD" "$C_RESET" >&2
        rm -f "$log_file"
        return "$code"
    fi
}

banner

if [ "$(id -u)" -ne 0 ]; then
    bad "run this as root: sudo $0"
    exit 1
fi

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PREFIX=/opt/dejavu

step "1/6" "Checking Python"
if python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
    PY_VER="$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}")')"
    ok "Python $PY_VER detected"
else
    bad "dejavu needs Python 3.11 or newer"
    exit 1
fi

step "2/6" "Installing system packages"
run_step "Updating APT package lists" env DEBIAN_FRONTEND=noninteractive apt-get update
run_step "Installing python3-venv, python3-apt, dpkg-repack" \
    env DEBIAN_FRONTEND=noninteractive apt-get install -y python3-venv python3-apt dpkg-repack
UNC_CANDIDATE="$(apt-cache policy update-notifier-common 2>/dev/null | awk '/Candidate:/ {print $2}')"
if [ -n "$UNC_CANDIDATE" ] && [ "$UNC_CANDIDATE" != "(none)" ]; then
    if run_step "Installing update-notifier-common" \
        env DEBIAN_FRONTEND=noninteractive apt-get install -y update-notifier-common; then
        :
    else
        warn "update-notifier-common failed to install; reboot-required files may not appear"
    fi
else
    note "update-notifier-common not in repos (normal on Debian); skipping"
fi
if run_step "Installing fzf (optional)" \
    env DEBIAN_FRONTEND=noninteractive apt-get install -y fzf; then
    :
else
    warn "fzf not installed; 'dejavu search' will be unavailable"
fi

step "3/6" "Creating virtual environment in $PREFIX/venv"
mkdir -p "$PREFIX"
# --system-site-packages is what lets the venv see python3-apt
run_step "Creating virtualenv (--system-site-packages)" python3 -m venv --system-site-packages "$PREFIX/venv"
run_step "Installing dejavu package" "$PREFIX/venv/bin/pip" install --no-cache-dir --upgrade --force-reinstall "$HERE"
ln -sf "$PREFIX/venv/bin/dejavu" /usr/local/bin/dejavu
ok "Linked /usr/local/bin/dejavu"

step "4/6" "Configuring directories and permissions"
mkdir -p /etc/dejavu /var/lib/dejavu /var/log/dejavu
chmod 700 /etc/dejavu /var/lib/dejavu
chmod 750 /var/log/dejavu
if [ ! -f /etc/dejavu/config.toml ]; then
    install -m 600 "$HERE/config.example.toml" /etc/dejavu/config.toml
    ok "Created /etc/dejavu/config.toml (mode 600)"
else
    ok "Kept existing /etc/dejavu/config.toml"
fi
chmod 600 /etc/dejavu/config.toml

step "5/6" "Disabling APT unattended-upgrades"
systemctl disable --now apt-daily-upgrade.timer 2>/dev/null || true
systemctl disable --now unattended-upgrades.service 2>/dev/null || true
cat >/etc/apt/apt.conf.d/99dejavu <<'EOF'
// dejavu does the upgrading, so apt's own unattended upgrades are switched off
APT::Periodic::Unattended-Upgrade "0";
EOF
ok "Wrote /etc/apt/apt.conf.d/99dejavu"

step "6/6" "Installing systemd units"
for unit in dejavu.service dejavu.timer dejavu-postboot.service; do
    install -m 644 "$HERE/systemd/$unit" "/etc/systemd/system/$unit"
done
systemctl daemon-reload
systemctl enable dejavu-postboot.service >/dev/null 2>&1
systemctl enable dejavu.timer >/dev/null 2>&1
ok "Installed and enabled dejavu.timer & dejavu-postboot.service"

printf "\n"
printf "%b╭─ %bInstallation complete%b ──────────────────────────────────────╮%b\n" "$C_OK" "$C_BOLD" "$C_OK" "$C_RESET"
printf "%b│%b  The timer is enabled but %bNOT started%b yet.                   %b│%b\n" "$C_OK" "$C_RESET" "$C_WARN" "$C_RESET" "$C_OK" "$C_RESET"
printf "%b│%b                                                              %b│%b\n" "$C_OK" "$C_RESET" "$C_OK" "$C_RESET"
printf "%b│%b  %b1.%b %bsudo dejavu edit%b              %b(window, checks, webhook)%b  %b│%b\n" "$C_OK" "$C_RESET" "$C_ACCENT" "$C_RESET" "$C_BOLD" "$C_RESET" "$C_MUTED" "$C_RESET" "$C_OK" "$C_RESET"
printf "%b│%b  %b2.%b %bsudo dejavu doctor%b            %b(preflight check)%b          %b│%b\n" "$C_OK" "$C_RESET" "$C_ACCENT" "$C_RESET" "$C_BOLD" "$C_RESET" "$C_MUTED" "$C_RESET" "$C_OK" "$C_RESET"
printf "%b│%b  %b3.%b %bsudo dejavu run --dry-run%b     %b(preview upgrades)%b         %b│%b\n" "$C_OK" "$C_RESET" "$C_ACCENT" "$C_RESET" "$C_BOLD" "$C_RESET" "$C_MUTED" "$C_RESET" "$C_OK" "$C_RESET"
printf "%b│%b  %b4.%b %bsudo systemctl start dejavu.timer%b                        %b│%b\n" "$C_OK" "$C_RESET" "$C_ACCENT" "$C_RESET" "$C_BOLD" "$C_RESET" "$C_OK" "$C_RESET"
printf "%b╰──────────────────────────────────────────────────────────────╯%b\n" "$C_OK" "$C_RESET"
