import datetime
import importlib.util
import json
import logging
import os
import shlex
import shutil
import socket
import subprocess
import tempfile
import time
from typing import Annotated

import typer

from dejavu import ui
from dejavu.apt import get_upgradable
from dejavu.checks import all_ok, run_all_checks
from dejavu.config import DEFAULT_CONFIG_FILE, find_config_file, load_config
from dejavu.installer import (
    check_disk_space,
    collect_backup_hashes,
    describe_backup_runs,
    download_command,
    prune_backups,
    run_quiet,
    run_with_progress,
    save_old_debs,
    upgrade_command,
)
from dejavu.lock import get_lock
from dejavu.logging_ import setup_logging
from dejavu.notify import build_payload, send_discord
from dejavu.perms import check_all_permissions, check_critical_permissions
from dejavu.policy import decide, split_backup
from dejavu.restarts import reboot_needed, reboot_reasons, services_needing_restart
from dejavu.rollback import do_rollback
from dejavu.state import (
    clear_quarantine,
    finish_upgrades,
    get_first_seen,
    get_history,
    get_last_run_time,
    get_quarantined,
    get_run,
    is_quarantined,
    open_db,
    quarantine_packages,
    record_seen,
    save_backup_hashes,
    save_upgrades,
)
from dejavu.window import describe_window, in_window, next_window_start, window_is_set

log = logging.getLogger("dejavu")

HELP = "Soak-aware apt upgrades with health checks and rollback. Run with sudo."

app = typer.Typer(help=HELP, no_args_is_help=True, add_completion=False)

# above this many packages we warn that the backup will be slow and big
BIG_RUN = 50

# after a reboot, only a run newer than this can be rolled back automatically
POSTBOOT_MAX_AGE = 24 * 3600

cli_state = {"verbose": False}

# shared options, so every command documents them the same way
ConfigFile = Annotated[
    str | None,
    typer.Option(
        "--config-file",
        "-c",
        help="Path to a TOML config file. Default: /etc/dejavu/config.toml.",
    ),
]
JsonFlag = Annotated[
    bool,
    typer.Option("--json", help="Print JSON and nothing else."),
]
NoNotify = Annotated[
    bool,
    typer.Option("--no-notify", help="Do not send Discord messages for this run."),
]


@app.callback(help=HELP)
def main(
    verbose: Annotated[
        bool,
        typer.Option("--verbose", "-v", help="Also print log lines on the screen."),
    ] = False,
):
    cli_state["verbose"] = verbose


# ---- small helpers ----

def require_root():
    if os.geteuid() != 0:
        ui.bad("dejavu changes system packages, so it must run as root (use sudo)")
        raise typer.Exit(1)


def start_output(as_json):
    # in --json mode the normal console is silent, so only the JSON is printed
    if as_json:
        ui.console.quiet = True
    else:
        ui.banner()


def get_config(config_file, notes=True):
    # --config-file wins, otherwise the standard file
    if config_file is None:
        config_file = find_config_file()

    if notes:
        if config_file is None:
            ui.note("config: none found, using built-in defaults")
        else:
            ui.note("config: " + config_file)

    try:
        config = load_config(config_file)
    except (ValueError, OSError) as error:
        ui.bad("config problem: " + str(error))
        raise typer.Exit(1)

    config["config_file"] = config_file

    problem = setup_logging(ui.console, config["log_file"], config["log_level"], cli_state["verbose"])
    if problem != "":
        ui.warn(problem)

    # fail closed on critical permission/symlink violations
    critical = check_critical_permissions(config)
    if len(critical) > 0:
        for err in critical:
            ui.bad(err)
            log.error(err)
        raise typer.Exit(1)

    # check permissions and ownership on all dejavu files by default
    for warning in check_all_permissions(config):
        ui.warn(warning)
        log.warning(warning)

    return config


def window_state(config):
    days = config["window_days"]
    start = config["window_start"]
    end = config["window_end"]

    if not window_is_set(days, start, end):
        return {"set": False, "text": "no window, any time", "open": True, "next": None}

    now = datetime.datetime.now()
    return {
        "set": True,
        "text": describe_window(days, start, end),
        "open": in_window(now, days, start, end),
        "next": next_window_start(now, days, start, end),
    }


def short_names(packages, limit=20):
    names = []
    for pkg in packages[:limit]:
        names.append(pkg["name"])
    text = ", ".join(names)
    if len(packages) > limit:
        text = text + " ... (+" + str(len(packages) - limit) + " more)"
    return text


def refresh_index():
    # apt update, always, so the list of new versions is fresh
    with ui.console.status("Updating package lists (apt update)..."):
        result = run_quiet(["apt-get", "update"])
    if result["code"] == 0:
        ui.good("package lists updated")
        log.info("apt update ok")
        return True
    ui.warn("apt update failed, the package list may be out of date")
    ui.show_output("last lines of output", result["output"])
    log.warning("apt update failed")
    return False


def make_plan(config, conn, now):
    # one row per upgradable package, with the policy's decision
    packages = get_upgradable(config["tags"])
    record_seen(conn, packages, now)

    # security first, then normal
    security = []
    normal = []
    for pkg in packages:
        if pkg["security"]:
            security.append(pkg)
        else:
            normal.append(pkg)

    rows = []
    for pkg in security + normal:
        first = get_first_seen(conn, pkg["name"], pkg["new_version"])
        quarantined = is_quarantined(conn, pkg["name"], pkg["new_version"])
        rows.append(
            {
                "pkg": pkg,
                "first_seen": first,
                "days_seen": (now - first) // 86400,
                "decision": decide(pkg, first, now, config, quarantined=quarantined),
            }
        )
    return rows


def open_state(config):
    try:
        return open_db(config["db_path"])
    except PermissionError as error:
        ui.bad(str(error))
        raise typer.Exit(1)


def take_lock(config):
    try:
        lock = get_lock(config["lock_path"])
    except PermissionError:
        ui.bad("cannot create " + config["lock_path"])
        raise typer.Exit(1)
    if lock is None:
        ui.bad("another run is already going, stopping")
        raise typer.Exit(1)
    return lock


def checks_with_spinner(checks, label):
    with ui.console.status(label):
        return run_all_checks(checks)


def run_live_step(title, command):
    # runs one apt command with the live panel. shows its output only if it fails
    state = ui.start_live(title)

    def on_progress(progress):
        ui.update_live(state, progress)

    ok = False
    result = {"code": 1, "output": ""}
    try:
        result = run_with_progress(command, on_progress)
        ok = result["code"] == 0
    finally:
        ui.stop_live(state, ok)  # always runs, even if something crashed

    if not ok:
        ui.show_output("last lines of output", result["output"])
    return ok


def tell(config, no_notify, title, status, text, packages=None, extra_fields=None):
    # sends a Discord message unless notifications are off. never crashes the run
    if no_notify or config["discord_webhook"] == "":
        return
    payload = build_payload(title, status, text, packages, extra_fields=extra_fields)
    result = send_discord(config["discord_webhook"], payload)
    if result["ok"]:
        log.info("notification sent: " + title)
    else:
        ui.warn("could not send the Discord message: " + result["error"])
        log.warning("notification failed: " + result["error"])


def failed_check_names(results):
    names = []
    for item in results:
        if not item["ok"]:
            names.append(item["name"])
    return ", ".join(names)


def undo_run(conn, config, run_time, only=None):
    # puts the old versions of one run (or selected packages) back. returns True if it worked
    log.warning("rolling back run " + str(run_time))
    with ui.console.status("Rolling back..."):
        outcome = do_rollback(conn, config["backup_dir"], run_time, only=only)

    missing = outcome["missing"]
    if len(missing) > 5:
        ui.warn(str(len(missing)) + " packages had no saved old version and were left as is")
    else:
        for name in missing:
            ui.warn("no saved old version for " + name + ", left as is")
    if len(missing) > 0:
        log.warning("no saved old version for: " + ", ".join(missing))

    if not outcome["ok"]:
        finish_upgrades(conn, run_time, "rollback_failed", names=only)
        ui.bad("rollback failed, this needs a human")
        ui.show_output("last lines of output", outcome["output"])
        log.error("rollback failed")
        return False

    finish_upgrades(conn, run_time, "rolled_back", names=only)
    ui.good("rolled back to the old versions")
    log.info("rollback finished")

    if len(config["checks"]) > 0:
        ui.show_checks(checks_with_spinner(config["checks"], "Health checks after rollback..."))
    return True


def format_relative(delta_seconds):
    seconds = int(delta_seconds)
    if seconds <= 0:
        return "any moment"
    if seconds < 60:
        return "in " + str(seconds) + "s"
    minutes = seconds // 60
    if minutes < 60:
        return "in " + str(minutes) + "m"
    hours = minutes // 60
    rem_min = minutes % 60
    if hours < 24:
        if rem_min == 0:
            return "in " + str(hours) + "h"
        return "in " + str(hours) + "h " + str(rem_min) + "m"
    days = hours // 24
    rem_hours = hours % 24
    if rem_hours == 0:
        return "in " + str(days) + "d"
    return "in " + str(days) + "d " + str(rem_hours) + "h"


def parse_systemd_timestamp(raw, now=None):
    # handles "@1700000000" (from --timestamp=unix) or plain systemd timestamp strings
    value = raw.strip()
    if value in ("", "n/a", "0", "@0"):
        return None, None
    if value.startswith("@"):
        try:
            epoch = int(value[1:])
        except ValueError:
            return value, None
        if epoch <= 0:
            return None, None
        formatted = time.strftime("%a %Y-%m-%d %H:%M", time.localtime(epoch))
        if now is None:
            now = int(time.time())
        return formatted, format_relative(epoch - now)
    return value, None


def parse_timer_show(output, now=None):
    props = {}
    for line in output.splitlines():
        if "=" in line:
            key, val = line.split("=", 1)
            props[key.strip()] = val.strip()

    state = props.get("ActiveState", "") or "unknown"
    next_run, next_in = parse_systemd_timestamp(props.get("NextElapseUSecRealtime", ""), now=now)
    last_run, _ = parse_systemd_timestamp(props.get("LastTriggerUSec", ""), now=now)
    return {
        "timer": state,
        "next_timer_run": next_run,
        "next_timer_in": next_in,
        "last_timer_run": last_run,
    }


def timer_info():
    try:
        result = run_quiet(
            [
                "systemctl",
                "show",
                "dejavu.timer",
                "--property=ActiveState,NextElapseUSecRealtime,LastTriggerUSec",
                "--timestamp=unix",
            ]
        )
        if result["code"] != 0:
            result = run_quiet(
                [
                    "systemctl",
                    "show",
                    "dejavu.timer",
                    "--property=ActiveState,NextElapseUSecRealtime,LastTriggerUSec",
                ]
            )
    except FileNotFoundError:
        return {
            "timer": "no systemd",
            "next_timer_run": None,
            "next_timer_in": None,
            "last_timer_run": None,
        }
    return parse_timer_show(result["output"])


def backup_text(config):
    if not config["backup"]:
        return "off"
    keep = config["backup_keep"]
    keep_label = "keep all" if keep == 0 else "keep " + str(keep)
    if len(config["backup_only"]) > 0:
        return "only " + ", ".join(config["backup_only"]) + " (" + keep_label + ")"
    return "all packages (" + keep_label + ")"


def collect_status(config, conn):
    window = window_state(config)
    next_text = None
    if window["next"] is not None:
        next_text = window["next"].isoformat(timespec="minutes")

    last_runs = get_history(conn, 1)
    last_run = None
    if len(last_runs) > 0:
        last_run = last_runs[0]

    timer = timer_info()
    services = services_needing_restart()
    quarantined = get_quarantined(conn)

    return {
        "host": socket.gethostname(),
        "config_file": config["config_file"],
        "timer": timer["timer"],
        "next_timer_run": timer["next_timer_run"],
        "next_timer_in": timer["next_timer_in"],
        "last_timer_run": timer["last_timer_run"],
        "window": {
            "set": window["set"],
            "text": window["text"],
            "open": window["open"],
            "next": next_text,
        },
        "last_run": last_run,
        "reboot_required": reboot_needed(),
        "reboot_reasons": reboot_reasons(),
        "services_to_restart": services,
        "quarantined": len(quarantined),
        "backup": backup_text(config),
        "backup_keep": config["backup_keep"],
        "notifications": config["discord_webhook"] != "",
        "checks": len(config["checks"]),
        "log_file": config["log_file"],
    }


# ---- commands ----

@app.command(rich_help_panel="Daily use")
def plan(
    config_file: ConfigFile = None,
    limit: Annotated[
        int,
        typer.Option("--limit", "-n", help="How many rows to show. 0 shows all."),
    ] = 25,
    as_json: JsonFlag = False,
):
    """Show what would be upgraded, and what is still waiting."""
    start_output(as_json)
    require_root()
    config = get_config(config_file, notes=not as_json)
    now = int(time.time())
    conn = open_state(config)

    refresh_index()

    with ui.console.status("Asking apt what is upgradable..."):
        rows = make_plan(config, conn, now)

    if as_json:
        print(json.dumps(rows, indent=2))
        return

    ui.show_plan(rows, limit)
    ui.show_summary(rows)

    window = window_state(config)
    if window["set"]:
        if window["open"]:
            ui.note("maintenance window " + window["text"] + ": open now")
        else:
            ui.note("maintenance window " + window["text"] + ": closed, opens " + window["next"].strftime("%a %Y-%m-%d %H:%M"))

    timer = timer_info()
    if timer["next_timer_run"] is not None:
        next_msg = "next timer run: " + timer["next_timer_run"]
        if timer["next_timer_in"]:
            next_msg = next_msg + " (" + timer["next_timer_in"] + ")"
        ui.note(next_msg)


@app.command(rich_help_panel="Daily use")
def search(config_file: ConfigFile = None):
    """Fuzzy-search the upgradable packages with fzf and show details."""
    ui.banner()
    require_root()

    if not ui.fzf_available():
        ui.bad("fzf is not installed (sudo apt install fzf)")
        raise typer.Exit(1)

    config = get_config(config_file)
    now = int(time.time())
    conn = open_state(config)

    refresh_index()

    with ui.console.status("Asking apt what is upgradable..."):
        rows = make_plan(config, conn, now)

    if len(rows) == 0:
        ui.info("nothing is upgradable")
        return

    row = ui.pick_row(rows)
    if row is None:
        ui.info("nothing picked")
        return

    ui.show_package(row)


@app.command(rich_help_panel="Daily use")
def run(
    config_file: ConfigFile = None,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Show what would happen, change nothing."),
    ] = False,
    only: Annotated[
        str | None,
        typer.Option("--only", help="Only upgrade these packages, comma separated. Good for first tests."),
    ] = None,
    no_backup: Annotated[
        bool,
        typer.Option(
            "--no-backup",
            help="Skip saving the old versions. Much faster on big runs, but rollback is not possible.",
        ),
    ] = False,
    force: Annotated[
        bool,
        typer.Option("--force", help="Run even outside the maintenance window."),
    ] = False,
    no_notify: NoNotify = False,
):
    """Install the upgrades the policy allows, with checks and automatic rollback."""
    ui.banner()
    require_root()
    config = get_config(config_file)

    lock = take_lock(config)  # noqa: F841  # keep this variable alive, the lock lasts as long as it does
    log.info("run started")

    # the maintenance window is checked here, so the timer can simply fire every hour
    window = window_state(config)
    if not dry_run and not force and not window["open"]:
        ui.info("outside the maintenance window (" + window["text"] + "), nothing done")
        if window["next"] is not None:
            ui.note("next window opens " + window["next"].strftime("%a %Y-%m-%d %H:%M") + ", or use --force to run now")
        log.info("outside the maintenance window, nothing done")
        return

    scan_time = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S %Z").strip()

    if not refresh_index():
        ui.bad("cannot continue without fresh package lists")
        log.error("apt update failed, run stopped")
        tell(
            config,
            no_notify,
            "Upgrade failed",
            "bad",
            "Updating package lists (apt update) failed, so the run stopped.",
            extra_fields=[{"name": "Scanned at", "value": scan_time, "inline": True}],
        )
        raise typer.Exit(1)

    now = int(time.time())
    conn = open_state(config)

    with ui.console.status("Asking apt what is upgradable..."):
        rows = make_plan(config, conn, now)

    only_names = None
    if only is not None:
        only_names = only.split(",")

    # keep only the packages the policy says are ready
    to_install = []
    waiting_count = 0
    excluded_count = 0
    quarantined_pkgs = []
    security_count = 0
    for row in rows:
        if row["pkg"]["security"]:
            security_count += 1
        action = row["decision"]["action"]
        if action == "wait":
            waiting_count += 1
            continue
        if action == "excluded":
            excluded_count += 1
            continue
        if action == "quarantined":
            quarantined_pkgs.append(row["pkg"])
            continue
        if only_names is not None and row["pkg"]["name"] not in only_names:
            continue
        to_install.append(row["pkg"])

    parts_summary = [
        str(len(to_install)) + " ready",
        str(waiting_count) + " waiting",
        str(security_count) + " security",
    ]
    if excluded_count > 0:
        parts_summary.append(str(excluded_count) + " excluded")
    if len(quarantined_pkgs) > 0:
        parts_summary.append(str(len(quarantined_pkgs)) + " quarantined")

    scan_summary = str(len(rows)) + " upgradable (" + ", ".join(parts_summary) + ")"
    scan_fields = [
        {"name": "Scanned at", "value": scan_time, "inline": True},
        {"name": "Scan summary", "value": scan_summary, "inline": True},
    ]
    if len(quarantined_pkgs) > 0:
        q_list = ", ".join(p["name"] + "=" + p["new_version"] for p in quarantined_pkgs[:10])
        if len(quarantined_pkgs) > 10:
            q_list += " (+" + str(len(quarantined_pkgs) - 10) + " more)"
        scan_fields.append({"name": "Quarantined (skipped)", "value": q_list, "inline": False})

    timer = timer_info()
    if timer["next_timer_run"] is not None:
        next_val = timer["next_timer_run"]
        if timer["next_timer_in"]:
            next_val = next_val + " (" + timer["next_timer_in"] + ")"
        scan_fields.append({"name": "Next timer run", "value": next_val, "inline": True})

    if len(to_install) == 0:
        ui.info("nothing to install")
        log.info("nothing to install (" + scan_summary + ")")
        if not dry_run and config["notify_on_scan"]:
            if len(rows) == 0:
                desc = "Scan finished at " + scan_time + ". System is up to date; no upgradable packages found."
            else:
                reasons = []
                if waiting_count > 0:
                    reasons.append(str(waiting_count) + " soaking")
                if len(quarantined_pkgs) > 0:
                    reasons.append(str(len(quarantined_pkgs)) + " quarantined")
                if excluded_count > 0:
                    reasons.append(str(excluded_count) + " excluded")
                reason_text = ", ".join(reasons) if len(reasons) > 0 else "filtered by --only"
                desc = (
                    "Scan finished at "
                    + scan_time
                    + ". Found "
                    + str(len(rows))
                    + " upgradable package(s), but none are ready to install ("
                    + reason_text
                    + ")."
                )
            status_level = "warn" if len(quarantined_pkgs) > 0 else "info"
            tell(config, no_notify, "Scan completed", status_level, desc, extra_fields=scan_fields)
        return

    ui.show_install_list(to_install)
    log.info("selected " + str(len(to_install)) + " packages: " + short_names(to_install))

    # the flag wins over the config. backup_only narrows it down to some packages
    do_backup = config["backup"] and not no_backup
    parts = {"backup": [], "skip": to_install}
    if do_backup:
        parts = split_backup(to_install, config["backup_only"])

    # pre-upgrade disk space guard
    disk_paths = ["/", "/var/cache/apt/archives", config["backup_dir"]]
    disk_checks = check_disk_space(disk_paths, config["min_free_disk_mb"])
    low_disk = [d for d in disk_checks if not d["ok"]]

    if dry_run:
        ui.warn("dry run, nothing will be changed. These commands would run:")
        ui.show_command(download_command(to_install))
        ui.show_command(upgrade_command(to_install))
        if do_backup:
            ui.note(str(len(parts["backup"])) + " packages would be backed up, " + str(len(parts["skip"])) + " would not")
        else:
            ui.note("no backup would be made")
        for item in low_disk:
            ui.warn(
                "low disk space on "
                + item["path"]
                + ": "
                + str(item["free_mb"])
                + " MB free (min_free_disk_mb = "
                + str(config["min_free_disk_mb"])
                + ")"
            )
        return

    if len(low_disk) > 0:
        details = ", ".join(d["path"] + " (" + str(d["free_mb"]) + " MB free)" for d in low_disk)
        ui.bad(
            "not enough free disk space (min "
            + str(config["min_free_disk_mb"])
            + " MB): "
            + details
        )
        log.error("low disk space, run stopped: " + details)
        tell(
            config,
            no_notify,
            "Upgrade not started",
            "bad",
            "Not enough free disk space (minimum "
            + str(config["min_free_disk_mb"])
            + " MB required): "
            + details,
            extra_fields=scan_fields,
        )
        raise typer.Exit(1)

    checks = config["checks"]

    # 0. is the system healthy BEFORE we touch it?
    if len(checks) > 0:
        before = checks_with_spinner(checks, "Health checks before the upgrade...")
        if not all_ok(before):
            ui.show_checks(before)
            ui.bad("the system is already unhealthy, stopping")
            log.error("unhealthy before the upgrade, run stopped")
            failed = failed_check_names(before)
            tell(
                config,
                no_notify,
                "Upgrade not started",
                "bad",
                "Health checks already fail before the upgrade (" + failed + "), so nothing was installed.",
                extra_fields=scan_fields,
            )
            raise typer.Exit(1)
        ui.good("health checks passed (before)")

    # 1. keep a copy of the old versions of the chosen packages
    backed_up = []
    if do_backup:
        to_backup = parts["backup"]

        if len(parts["skip"]) > 0:
            ui.note(str(len(parts["skip"])) + " packages are not in backup_only, they get no backup")

        if len(to_backup) > BIG_RUN:
            ui.warn(
                str(len(to_backup))
                + " packages to back up. This can take a long time and use a lot of disk space. "
                + "Use --no-backup to skip it."
            )

        not_saved = []
        if len(to_backup) > 0:
            with ui.console.status("Saving old versions of the packages..."):
                not_saved = save_old_debs(to_backup, config["backup_dir"], now)

        # a package we meant to back up but could not is skipped, it could not be undone
        keep = []
        for pkg in to_install:
            if pkg["name"] in not_saved:
                ui.warn("skipping " + pkg["name"] + ", no saved old version so it could not be rolled back")
                log.warning("skipped " + pkg["name"] + ", old version could not be saved")
            else:
                keep.append(pkg)
        to_install = keep

        for pkg in to_backup:
            if pkg["name"] not in not_saved:
                backed_up.append(pkg["name"])

        if len(to_install) == 0:
            ui.info("nothing left to install")
            log.warning("backup failed for all selected packages, nothing installed")
            tell(
                config,
                no_notify,
                "Upgrade skipped",
                "warn",
                "Old versions could not be backed up (" + ", ".join(not_saved) + "), so nothing was installed.",
                extra_fields=scan_fields,
            )
            return

        if len(backed_up) > 0:
            ui.good("old versions saved for " + str(len(backed_up)) + " packages")
        else:
            ui.warn("nothing was backed up (no package matched backup_only), this run cannot be rolled back")
    else:
        ui.warn("backup skipped, this run cannot be rolled back")

    can_roll_back = len(backed_up) > 0

    # 2. write down what we are replacing (and SHA-256 hashes of saved .debs)
    save_upgrades(conn, to_install, now)
    if can_roll_back:
        hashes = collect_backup_hashes(to_install, config["backup_dir"], now)
        save_backup_hashes(conn, now, hashes)
    ui.info("run id " + str(now))
    log.info("run id " + str(now) + ", " + str(len(to_install)) + " packages, " + str(len(backed_up)) + " backed up")

    # 3. download everything first, so a network drop can't leave us half upgraded
    if not run_live_step("Downloading packages", download_command(to_install)):
        finish_upgrades(conn, now, "failed")
        log.error("download failed")
        tell(
            config,
            no_notify,
            "Upgrade failed",
            "bad",
            "Downloading the packages failed, nothing was installed.",
            to_install,
            extra_fields=scan_fields,
        )
        raise typer.Exit(1)

    # 4. upgrade
    if not run_live_step("Installing packages", upgrade_command(to_install)):
        finish_upgrades(conn, now, "failed")
        log.error("install failed")
        tell(
            config,
            no_notify,
            "Upgrade failed",
            "bad",
            "Installing failed. The system may be half upgraded, check it with: dejavu history",
            to_install,
            extra_fields=scan_fields,
        )
        raise typer.Exit(1)

    # 5. is the system still healthy AFTER?
    if len(checks) > 0:
        after = checks_with_spinner(checks, "Health checks after the upgrade...")
        ui.show_checks(after)
        if not all_ok(after):
            ui.bad("health checks failed after the upgrade")
            log.error("health checks failed after the upgrade")
            failed = failed_check_names(after)
            quarantine_packages(conn, to_install, now, "health checks failed (" + failed + ")")
            ui.warn("quarantined failed version(s) so future runs will skip them (see: dejavu quarantine)")
            log.warning("quarantined " + str(len(to_install)) + " package version(s)")
            q_val = ", ".join(p["name"] + "=" + p["new_version"] for p in to_install[:10])
            if len(to_install) > 10:
                q_val += " (+" + str(len(to_install) - 10) + " more)"
            quarantine_fields = scan_fields + [{"name": "Quarantined", "value": q_val, "inline": False}]
            if config["auto_rollback"] and can_roll_back:
                if undo_run(conn, config, now):
                    tell(
                        config,
                        no_notify,
                        "Upgrade rolled back",
                        "warn",
                        "Health checks failed after the upgrade (" + failed + "), so the old versions were put back and the new versions were quarantined.",
                        to_install,
                        extra_fields=quarantine_fields,
                    )
                else:
                    tell(
                        config,
                        no_notify,
                        "Rollback failed",
                        "bad",
                        "Health checks failed after the upgrade (" + failed + ") and the rollback failed too. The new versions were quarantined. This needs a human.",
                        to_install,
                        extra_fields=quarantine_fields,
                    )
            else:
                finish_upgrades(conn, now, "unhealthy")
                if not can_roll_back:
                    ui.warn("nothing was backed up, so nothing was rolled back")
                tell(
                    config,
                    no_notify,
                    "Upgrade unhealthy",
                    "bad",
                    "Health checks failed after the upgrade (" + failed + ") and nothing was rolled back. The new versions were quarantined.",
                    to_install,
                    extra_fields=quarantine_fields,
                )
            raise typer.Exit(2)

    finish_upgrades(conn, now, "ok")
    ui.show_done(len(to_install), now)
    log.info("run finished ok")

    # automatically remove older .deb backups after successful runs (keeping backup_keep generations)
    if config["backup_keep"] > 0:
        pruned = prune_backups(config["backup_dir"], keep=config["backup_keep"])
        if len(pruned["removed"]) > 0:
            freed = ui.format_bytes(pruned["freed_bytes"])
            ui.info("removed " + str(len(pruned["removed"])) + " old backup generation(s), freed " + freed)
            log.info("pruned " + str(len(pruned["removed"])) + " old backup generation(s), freed " + freed)

    text = str(len(to_install)) + " packages upgraded."
    needs_reboot = reboot_needed()
    if needs_reboot:
        reasons = reboot_reasons()
        ui.show_reboot(reasons, config["auto_reboot"])
        text = text + "\nA reboot is required because of: " + ", ".join(reasons)
        log.info("reboot required")

    services = services_needing_restart()
    if len(services) > 0:
        ui.show_services_to_restart(services)
        log.info("services using outdated libraries: " + ", ".join(services))
        scan_fields.append(
            {
                "name": "Services needing restart",
                "value": ", ".join(services[:10]) + (" +" + str(len(services) - 10) + " more" if len(services) > 10 else ""),
                "inline": False,
            }
        )

    tell(config, no_notify, "Upgrade finished", "ok", text, to_install, extra_fields=scan_fields)

    # 6. reboot, only if needed and only if allowed
    if needs_reboot and config["auto_reboot"]:
        log.warning("rebooting in 1 minute")
        run_quiet(["shutdown", "-r", "+1", "dejavu: rebooting after upgrades"])


@app.command(rich_help_panel="Safety net")
def check(config_file: ConfigFile = None):
    """Run the health checks from the config right now."""
    ui.banner()
    require_root()
    config = get_config(config_file)
    if len(config["checks"]) == 0:
        ui.info("no checks in the config")
        return
    results = checks_with_spinner(config["checks"], "Running health checks...")
    ui.show_checks(results)
    if not all_ok(results):
        raise typer.Exit(1)


@app.command(rich_help_panel="Safety net")
def rollback(
    config_file: ConfigFile = None,
    run_id: Annotated[
        int | None,
        typer.Option("--run-id", help="Which run to undo. Default: the last one."),
    ] = None,
    only: Annotated[
        str | None,
        typer.Option("--only", help="Only roll back these packages, comma separated."),
    ] = None,
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Do not ask for confirmation."),
    ] = False,
    no_notify: NoNotify = False,
):
    """Put back the old versions of a run (the last one by default)."""
    ui.banner()
    require_root()
    config = get_config(config_file)

    lock = take_lock(config)  # noqa: F841  # keep this variable alive, the lock lasts as long as it does

    conn = open_state(config)
    if run_id is None:
        run_id = get_last_run_time(conn)
    if run_id is None:
        ui.info("no upgrade runs saved yet")
        return

    only_names = None
    if only is not None:
        only_names = [name.strip() for name in only.split(",") if name.strip() != ""]

    ui.info("run id " + str(run_id))
    packages = []
    for row in get_run(conn, run_id):
        if only_names is not None and row["name"] not in only_names:
            continue
        packages.append(
            {
                "name": row["name"],
                "old_version": row["new_version"],  # shown as "From": what is installed now
                "new_version": row["old_version"],  # shown as "To": what we go back to
            }
        )

    if len(packages) == 0:
        ui.info("no matching packages found in run " + str(run_id))
        return

    ui.show_install_list(packages)

    if not yes and not typer.confirm("Roll these packages back?"):
        return

    if not undo_run(conn, config, run_id, only=only_names):
        tell(
            config,
            no_notify,
            "Rollback failed",
            "bad",
            "Manual rollback of run " + str(run_id) + " failed. This needs a human.",
            packages,
        )
        raise typer.Exit(1)

    tell(
        config,
        no_notify,
        "Upgrade rolled back",
        "warn",
        "Manual rollback of run " + str(run_id) + " completed.",
        packages,
    )


@app.command(rich_help_panel="Safety net")
def prune(
    config_file: ConfigFile = None,
    keep: Annotated[
        int | None,
        typer.Option("--keep", "-k", help="How many backup generations to keep. Default: backup_keep from config (1)."),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Show what would be removed without deleting anything."),
    ] = False,
    list_only: Annotated[
        bool,
        typer.Option("--list", "-l", help="List saved backup generations without removing anything."),
    ] = False,
):
    """Remove old .deb backup runs, keeping only the newest generation(s)."""
    ui.banner()
    require_root()
    config = get_config(config_file)

    if list_only:
        saved = describe_backup_runs(config["backup_dir"])
        if len(saved) == 0:
            ui.info("no saved .deb backups found")
            return
        ui.show_backups(saved)
        return

    keep_count = config["backup_keep"] if keep is None else keep
    if keep_count < 0:
        ui.bad("--keep must be 0 or greater")
        raise typer.Exit(1)
    if keep_count == 0:
        ui.info("backup_keep is 0 (keep all); pass --keep 1 to prune older backups")
        return

    result = prune_backups(config["backup_dir"], keep=keep_count, dry_run=dry_run)
    if len(result["removed"]) == 0:
        ui.good("nothing to prune (" + str(len(result["kept"])) + " backup generation(s) present)")
        return

    freed = ui.format_bytes(result["freed_bytes"])
    if dry_run:
        ui.warn(
            "dry run: would remove "
            + str(len(result["removed"]))
            + " old backup generation(s) ("
            + freed
            + "), keeping "
            + str(len(result["kept"]))
        )
    else:
        ui.good(
            "removed "
            + str(len(result["removed"]))
            + " old backup generation(s), freed "
            + freed
            + " (kept "
            + str(len(result["kept"]))
            + ")"
        )
        log.info("manual prune removed " + str(len(result["removed"])) + " backup generation(s), freed " + freed)


@app.command(rich_help_panel="Safety net")
def backups(config_file: ConfigFile = None, as_json: JsonFlag = False):
    """List saved .deb backup generations with packages and disk usage."""
    start_output(as_json)
    require_root()
    config = get_config(config_file, notes=False)
    saved = describe_backup_runs(config["backup_dir"])

    if as_json:
        print(json.dumps(saved, indent=2))
        return
    if len(saved) == 0:
        ui.info("no saved .deb backups found")
        return
    ui.show_backups(saved)


@app.command(rich_help_panel="Safety net")
def quarantine(
    config_file: ConfigFile = None,
    clear: Annotated[
        str | None,
        typer.Option("--clear", help="Remove one package name from quarantine."),
    ] = None,
    clear_all: Annotated[
        bool,
        typer.Option("--clear-all", help="Remove all packages from quarantine."),
    ] = False,
    as_json: JsonFlag = False,
):
    """Show or clear package versions quarantined after a failed upgrade or rollback."""
    start_output(as_json)
    require_root()
    config = get_config(config_file, notes=False)
    conn = open_state(config)

    if clear_all:
        removed = clear_quarantine(conn)
        if as_json:
            print(json.dumps({"cleared": removed}, indent=2))
            return
        ui.good("cleared " + str(removed) + " quarantined entry/entries")
        log.info("cleared all quarantine entries (" + str(removed) + ")")
        return

    if clear is not None:
        removed = clear_quarantine(conn, clear)
        if as_json:
            print(json.dumps({"package": clear, "cleared": removed}, indent=2))
            return
        if removed == 0:
            ui.info(clear + " was not in quarantine")
        else:
            ui.good("cleared " + clear + " from quarantine (" + str(removed) + " version(s))")
            log.info("cleared " + clear + " from quarantine")
        return

    entries = get_quarantined(conn)
    if as_json:
        print(json.dumps(entries, indent=2))
        return
    if len(entries) == 0:
        ui.good("no quarantined package versions")
        return
    ui.show_quarantine(entries)


@app.command(rich_help_panel="Safety net")
def doctor(config_file: ConfigFile = None, as_json: JsonFlag = False):
    """Run preflight checks on config, permissions, dependencies, timer, and disk space."""
    start_output(as_json)
    require_root()

    results = []
    path = config_file if config_file is not None else find_config_file()

    # 1. Config check
    config = None
    try:
        config = load_config(path)
        config["config_file"] = path
        if path is None:
            results.append({"name": "Config file", "status": "warn", "detail": "none found, using built-in defaults"})
        else:
            results.append({"name": "Config file", "status": "ok", "detail": path})
    except (ValueError, OSError) as error:
        results.append({"name": "Config file", "status": "fail", "detail": str(error)})

    # 2. File permissions & ownership
    if config is not None:
        perm_warnings = check_all_permissions(config)
        if len(perm_warnings) == 0:
            results.append({"name": "File permissions", "status": "ok", "detail": "all checked files look safe"})
        else:
            results.append({"name": "File permissions", "status": "warn", "detail": "; ".join(perm_warnings)})

    # 3. System dependencies
    if importlib.util.find_spec("apt") is not None:
        results.append({"name": "python3-apt", "status": "ok", "detail": "installed"})
    else:
        results.append({"name": "python3-apt", "status": "fail", "detail": "missing (sudo apt install python3-apt)"})

    if shutil.which("dpkg-repack") is not None:
        results.append({"name": "dpkg-repack", "status": "ok", "detail": "installed"})
    else:
        results.append({"name": "dpkg-repack", "status": "warn", "detail": "missing; rollback backups will rely on mirror download only"})

    if os.path.isdir("/usr/lib/update-notifier") or os.path.exists("/usr/share/update-notifier/notify-reboot-required"):
        results.append({"name": "update-notifier-common", "status": "ok", "detail": "installed"})
    else:
        is_ubuntu = False
        try:
            with open("/etc/os-release", encoding="utf-8") as f:
                is_ubuntu = "ID=ubuntu" in f.read()
        except OSError:
            pass
        if is_ubuntu:
            results.append({"name": "update-notifier-common", "status": "warn", "detail": "missing; /var/run/reboot-required may not be created"})
        else:
            results.append({"name": "update-notifier-common", "status": "ok", "detail": "not needed on Debian"})

    if ui.fzf_available():
        results.append({"name": "fzf", "status": "ok", "detail": "installed"})
    else:
        results.append({"name": "fzf", "status": "warn", "detail": "optional, missing ('dejavu search' disabled)"})

    # 4. Systemd timer & postboot service
    timer = timer_info()
    if timer["timer"] == "active":
        detail = "active"
        if timer["next_timer_run"] is not None:
            detail += " (next: " + timer["next_timer_run"] + ")"
        results.append({"name": "dejavu.timer", "status": "ok", "detail": detail})
    else:
        results.append({"name": "dejavu.timer", "status": "warn", "detail": timer["timer"]})

    try:
        pb = run_quiet(["systemctl", "is-enabled", "dejavu-postboot.service"])
        pb_state = pb["output"].strip() or "unknown"
        results.append(
            {
                "name": "dejavu-postboot.service",
                "status": "ok" if pb_state == "enabled" else "warn",
                "detail": pb_state,
            }
        )
    except FileNotFoundError:
        results.append({"name": "dejavu-postboot.service", "status": "warn", "detail": "no systemd"})

    # 5. Free disk space
    if config is not None:
        disk_paths = ["/", "/var/cache/apt/archives", config["backup_dir"]]
        disk_results = check_disk_space(disk_paths, config["min_free_disk_mb"])
        low = [d for d in disk_results if not d["ok"]]
        if len(low) == 0:
            summary = ", ".join(d["path"] + ": " + str(d["free_mb"]) + " MB" for d in disk_results)
            results.append({"name": "Disk space", "status": "ok", "detail": summary})
        else:
            summary = ", ".join(d["path"] + ": " + str(d["free_mb"]) + " MB" for d in low)
            results.append(
                {
                    "name": "Disk space",
                    "status": "fail",
                    "detail": "below " + str(config["min_free_disk_mb"]) + " MB: " + summary,
                }
            )

        # 6. Quarantine status
        try:
            conn = open_db(config["db_path"])
            q = get_quarantined(conn)
            if len(q) == 0:
                results.append({"name": "Quarantine", "status": "ok", "detail": "no quarantined packages"})
            else:
                results.append(
                    {
                        "name": "Quarantine",
                        "status": "warn",
                        "detail": str(len(q)) + " package version(s) quarantined (see: dejavu quarantine)",
                    }
                )
        except PermissionError as error:
            results.append({"name": "Database", "status": "fail", "detail": str(error)})

    if as_json:
        print(json.dumps(results, indent=2))
    else:
        ui.show_doctor(results)

    if any(r["status"] == "fail" for r in results):
        raise typer.Exit(1)


@app.command("next-run", rich_help_panel="Daily use")
def next_run(config_file: ConfigFile = None, as_json: JsonFlag = False):
    """Show when the systemd timer will trigger dejavu next."""
    start_output(as_json)

    timer = timer_info()
    window_info = None
    path = config_file if config_file is not None else find_config_file()
    try:
        config = load_config(path)
        window = window_state(config)
        next_win = window["next"].isoformat(timespec="minutes") if window["next"] is not None else None
        window_info = {
            "set": window["set"],
            "text": window["text"],
            "open": window["open"],
            "next": next_win,
        }
    except (ValueError, OSError):
        # non-root users may not be able to read chmod 600 config.toml; still show timer info
        window_info = None

    info = {
        "timer": timer["timer"],
        "next_timer_run": timer["next_timer_run"],
        "next_timer_in": timer["next_timer_in"],
        "last_timer_run": timer["last_timer_run"],
        "window": window_info,
    }

    if as_json:
        print(json.dumps(info, indent=2))
        return
    ui.show_next_run(info)


@app.command(rich_help_panel="Safety net")
def postboot(config_file: ConfigFile = None, no_notify: NoNotify = False):
    """After a reboot: check health, and roll back the last run if it broke something."""
    ui.banner()
    require_root()
    config = get_config(config_file)

    lock = take_lock(config)  # noqa: F841  # keep this variable alive, the lock lasts as long as it does
    conn = open_state(config)
    log.info("post-boot check started")

    if len(config["checks"]) == 0:
        ui.info("no health checks in the config, nothing to verify")
        log.info("no checks configured, post-boot check skipped")
        return

    # is there a recent run that this reboot probably belongs to?
    run_id = get_last_run_time(conn)
    recent = run_id is not None and time.time() - run_id < POSTBOOT_MAX_AGE
    last_status = ""
    if run_id is not None:
        rows = get_run(conn, run_id)
        if len(rows) > 0:
            last_status = rows[0]["status"]

    # services need a while to come up after a boot, so wait longer than usual
    with ui.console.status("Health checks after the reboot..."):
        results = run_all_checks(config["checks"], tries=6, wait=10)
    ui.show_checks(results)

    if all_ok(results):
        ui.good("healthy after the reboot")
        log.info("healthy after the reboot")
        if recent:
            tell(config, no_notify, "Rebooted and healthy", "ok", "All health checks pass after the reboot.")
        return

    ui.bad("health checks failed after the reboot")
    log.error("health checks failed after the reboot")
    failed = failed_check_names(results)

    postboot_fields = []
    if recent and last_status == "ok":
        run_pkgs = get_run(conn, run_id)
        quarantine_packages(
            conn,
            run_pkgs,
            int(time.time()),
            "post-boot health checks failed (" + failed + ")",
        )
        log.warning("quarantined packages from run " + str(run_id) + " after post-boot failure")
        q_val = ", ".join(p["name"] + "=" + p["new_version"] for p in run_pkgs[:10])
        if len(run_pkgs) > 10:
            q_val += " (+" + str(len(run_pkgs) - 10) + " more)"
        postboot_fields.append({"name": "Quarantined", "value": q_val, "inline": False})

    if recent and last_status == "ok" and config["auto_rollback"]:
        ui.info("the last upgrade run was recent, rolling it back")
        if undo_run(conn, config, run_id):
            tell(
                config,
                no_notify,
                "Rolled back after reboot",
                "warn",
                "Health checks failed after the reboot (" + failed + "), so the last upgrade was rolled back and quarantined. Kernel packages only change after one more reboot.",
                extra_fields=postboot_fields,
            )
        else:
            tell(
                config,
                no_notify,
                "Rollback failed after reboot",
                "bad",
                "Health checks fail after the reboot (" + failed + ") and the rollback failed. The failed versions were quarantined. This needs a human.",
                extra_fields=postboot_fields,
            )
    else:
        tell(
            config,
            no_notify,
            "Unhealthy after reboot",
            "bad",
            "Health checks fail after the reboot (" + failed + "). The last upgrade was not rolled back (it is too old, already undone, or auto_rollback is off).",
            extra_fields=postboot_fields if len(postboot_fields) > 0 else None,
        )
    raise typer.Exit(2)


@app.command(rich_help_panel="Safety net")
def status(config_file: ConfigFile = None, as_json: JsonFlag = False):
    """Show the timer, window, last run and settings at a glance."""
    start_output(as_json)
    require_root()
    config = get_config(config_file, notes=False)
    conn = open_state(config)
    info = collect_status(config, conn)

    if as_json:
        print(json.dumps(info, indent=2))
        return
    ui.show_status(info)


@app.command(rich_help_panel="Safety net")
def history(
    config_file: ConfigFile = None,
    limit: Annotated[
        int,
        typer.Option("--limit", "-n", help="How many runs to show."),
    ] = 10,
    as_json: JsonFlag = False,
):
    """Show the latest upgrade runs and how they ended."""
    start_output(as_json)
    require_root()
    config = get_config(config_file, notes=False)
    conn = open_state(config)
    runs = get_history(conn, limit)

    if as_json:
        print(json.dumps(runs, indent=2))
        return
    if len(runs) == 0:
        ui.info("no upgrade runs yet")
        return
    ui.show_history(runs)


@app.command("notify-test", rich_help_panel="Safety net")
def notify_test(config_file: ConfigFile = None):
    """Send a test message to Discord."""
    ui.banner()
    require_root()
    config = get_config(config_file)

    if config["discord_webhook"] == "":
        ui.warn("no discord_webhook in the config, notifications are off")
        raise typer.Exit(1)

    payload = build_payload("dejavu test", "ok", "This is a test message from dejavu.")
    with ui.console.status("Sending..."):
        result = send_discord(config["discord_webhook"], payload)

    if result["ok"]:
        ui.good("sent, look in your Discord channel")
    else:
        ui.bad("could not send: " + result["error"])
        raise typer.Exit(1)


def pick_editor(override=None):
    # checks --editor, $VISUAL, $EDITOR, then common terminal editors
    candidates = [
        override,
        os.environ.get("VISUAL"),
        os.environ.get("EDITOR"),
        "nano",
        "vim",
        "vi",
    ]
    for candidate in candidates:
        if not candidate:
            continue
        parts = shlex.split(candidate)
        if len(parts) > 0 and shutil.which(parts[0]) is not None:
            return parts
    return None


@app.command(rich_help_panel="Daily use")
def edit(
    config_file: ConfigFile = None,
    editor: Annotated[
        str | None,
        typer.Option("--editor", "-e", help="Editor command to use. Default: $VISUAL, $EDITOR, nano, vim, or vi."),
    ] = None,
):
    """Safely edit config.toml and validate it before saving (like visudo)."""
    ui.banner()
    require_root()

    target = config_file if config_file is not None else DEFAULT_CONFIG_FILE
    if os.path.islink(target):
        ui.bad("refusing to edit symbolic link: " + target)
        raise typer.Exit(1)
    if not os.path.isfile(target):
        ui.bad("config file not found: " + target)
        raise typer.Exit(1)

    editor_cmd = pick_editor(editor)
    if editor_cmd is None:
        ui.bad("no editor found (set $EDITOR or pass --editor)")
        raise typer.Exit(1)

    with open(target, "rb") as f:
        original = f.read()

    # edit a private 0600 temp copy in the same directory so secrets never touch /tmp
    # and replacement can be performed atomically via os.replace()
    target_dir = os.path.dirname(os.path.abspath(target))
    fd, tmp_path = tempfile.mkstemp(prefix=".dejavu-edit-", suffix=".toml", dir=target_dir)
    try:
        os.chmod(tmp_path, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(original)

        while True:
            result = subprocess.run(editor_cmd + [tmp_path], check=False)
            if result.returncode != 0:
                ui.bad("editor exited with code " + str(result.returncode) + ", changes discarded")
                raise typer.Exit(1)

            with open(tmp_path, "rb") as f:
                updated = f.read()

            if updated == original:
                ui.info("no changes made")
                return

            try:
                load_config(tmp_path)
                break
            except (ValueError, OSError) as error:
                ui.bad("config problem: " + str(error))
                if not typer.confirm("Re-open the editor to fix it?", default=True):
                    ui.warn("changes discarded, live config was not modified")
                    raise typer.Exit(1) from None

        if os.path.islink(target):
            ui.bad("refusing to overwrite symbolic link: " + target)
            raise typer.Exit(1)
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, target)
        ui.good("saved valid config to " + target)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


@app.command(rich_help_panel="Safety net")
def paths(config_file: ConfigFile = None):
    """Show which config file and folders dejavu uses."""
    ui.banner()
    require_root()
    config = get_config(config_file, notes=False)
    ui.show_paths(config, config["config_file"])


@app.command(rich_help_panel="Safety net")
def restarts(as_json: JsonFlag = False):
    """Show whether a reboot or service restarts are needed."""
    start_output(as_json)
    needs_reboot = reboot_needed()
    reasons = reboot_reasons() if needs_reboot else []
    services = services_needing_restart()

    if as_json:
        print(
            json.dumps(
                {
                    "reboot_required": needs_reboot,
                    "reboot_reasons": reasons,
                    "services_to_restart": services,
                },
                indent=2,
            )
        )
        return

    if needs_reboot:
        ui.show_reboot(reasons, False)
    else:
        ui.good("no reboot required")

    if len(services) > 0:
        ui.show_services_to_restart(services)
    else:
        ui.good("no services using outdated libraries")
