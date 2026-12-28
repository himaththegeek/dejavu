import os
import re
import shutil
import subprocess
import time
from importlib.metadata import PackageNotFoundError, version

from rich import box
from rich.console import Console, Group
from rich.live import Live
from rich.panel import Panel
from rich.progress_bar import ProgressBar
from rich.table import Table
from rich.text import Text
from rich.theme import Theme

THEME = Theme(
    {
        "ok": "bold #2ecc71",
        "warn": "bold #f1c40f",
        "bad": "bold #ff5f56",
        "accent": "bold #58d1eb",
        "brand": "bold #7aa2f7",
        "muted": "#7f849c",
        "border": "#45475a",
    }
)

# highlight=False stops Rich from coloring and splitting numbers
console = Console(theme=THEME, highlight=False)

# errors must stay visible even in --json mode, where the normal console is silent
err_console = Console(theme=THEME, highlight=False, stderr=True)

TAG_STYLES = {
    "KERNEL": "bold #cba6f7",
    "CORE": "bold #f9e2af",
    "SSH": "bold #58d1eb",
}


def get_version():
    try:
        return version("dejavu")
    except PackageNotFoundError:
        return "dev"


def _make_table(title=None, show_header=True):
    return Table(
        title=title,
        title_style="bold white",
        title_justify="left",
        box=box.ROUNDED,
        border_style="border",
        header_style="accent",
        show_header=show_header,
        padding=(0, 1),
    )


def _kv_panel(title, rows, border_style="border"):
    grid = Table(box=None, show_header=False, padding=(0, 2, 0, 0), expand=False)
    grid.add_column(style="muted", no_wrap=True)
    grid.add_column()
    for row in rows:
        if row is None:
            grid.add_row("", "")
        else:
            grid.add_row(row[0], row[1])
    console.print(
        Panel(
            grid,
            title=Text(" " + title + " ", style="bold white"),
            title_align="left",
            box=box.ROUNDED,
            border_style=border_style,
            expand=False,
            padding=(0, 2),
        )
    )


def banner():
    text = Text()
    text.append("◈ ", style="brand")
    text.append("dejavu", style="accent")
    text.append("  v" + get_version(), style="muted")
    text.append("  ·  ", style="border")
    text.append("soak-aware apt upgrades with a way back\n", style="muted")
    text.append("  by ", style="muted")
    text.append("himaththegeek", style="bold white")
    console.print(
        Panel(
            text,
            box=box.ROUNDED,
            border_style="brand",
            expand=False,
            padding=(0, 2),
        )
    )


# ---- one-line messages ----

def say(icon, style, message, important=False):
    # Text (not markup) so brackets in package names can't break anything
    line = Text()
    line.append(" " + icon + " ", style=style)
    line.append(message)
    if important and console.quiet:
        err_console.print(line)
    else:
        console.print(line)


def warn(message):
    say("▲", "warn", message, True)


def bad(message):
    say("✖", "bad", message, True)


def good(message):
    say("✔", "ok", message)


def info(message):
    say("›", "accent", message)


def note(message):
    console.print(Text("   " + message, style="muted"))


def show_command(command):
    line = Text()
    line.append("   $ ", style="brand")
    line.append(" ".join(command), style="muted")
    console.print(line, soft_wrap=True)


# ---- small pieces for tables ----

def type_text(pkg):
    if pkg["security"]:
        return Text("● SECURITY", style="bad")
    return Text("● normal", style="ok")


def decision_text(decision):
    action = decision["action"]
    if action == "install":
        return Text("● install", style="ok")
    if action == "excluded":
        return Text("⊘ excluded", style="muted")
    if action == "quarantined":
        return Text("✖ quarantined", style="bad")
    return Text("◌ wait " + str(decision["days_left"]) + "d", style="warn")


def tag_text(tag):
    if tag == "":
        return Text("")
    return Text("[" + tag + "]", style=TAG_STYLES.get(tag, "brand"))


# ---- bigger blocks ----

def show_plan(rows, limit):
    table = _make_table("Upgradable packages")
    table.add_column("Package", style="bold white")
    table.add_column("Installed", style="muted")
    table.add_column("New", style="white")
    table.add_column("Type")
    table.add_column("Age", justify="right", style="muted")
    table.add_column("Decision")
    table.add_column("Tag")

    if limit > 0:
        shown = rows[:limit]
    else:
        shown = rows

    for row in shown:
        pkg = row["pkg"]
        table.add_row(
            pkg["name"],
            pkg["old_version"],
            pkg["new_version"],
            type_text(pkg),
            str(row["days_seen"]) + "d",
            decision_text(row["decision"]),
            tag_text(pkg["tag"]),
        )

    console.print(table)

    hidden = len(rows) - len(shown)
    if hidden > 0:
        note("... " + str(hidden) + " more not shown (use --limit 0 to see all)")


def show_summary(rows):
    security = 0
    install = 0
    wait = 0
    excluded = 0
    quarantined = 0
    for row in rows:
        if row["pkg"]["security"]:
            security += 1
        action = row["decision"]["action"]
        if action == "install":
            install += 1
        elif action == "excluded":
            excluded += 1
        elif action == "quarantined":
            quarantined += 1
        else:
            wait += 1

    line = Text()
    line.append(str(install), style="ok")
    line.append(" ready", style="muted")
    line.append("   ·   ", style="border")
    line.append(str(wait), style="warn")
    line.append(" waiting", style="muted")
    line.append("   ·   ", style="border")
    line.append(str(security), style="bad")
    line.append(" security", style="muted")
    if excluded > 0:
        line.append("   ·   ", style="border")
        line.append(str(excluded), style="bold white")
        line.append(" excluded", style="muted")
    if quarantined > 0:
        line.append("   ·   ", style="border")
        line.append(str(quarantined), style="bad")
        line.append(" quarantined", style="muted")
    console.print(Panel(line, box=box.ROUNDED, border_style="border", expand=False, padding=(0, 2)))


def show_install_list(packages):
    table = _make_table("Selected packages")
    table.add_column("Package", style="bold white")
    table.add_column("From", style="muted")
    table.add_column("", style="border", justify="center")
    table.add_column("To", style="accent")
    for pkg in packages:
        table.add_row(pkg["name"], pkg["old_version"], "→", pkg["new_version"])
    console.print(table)


def show_checks(results):
    table = _make_table("Health checks")
    table.add_column("Check", style="bold white")
    table.add_column("Result")
    for result in results:
        if result["ok"]:
            table.add_row(result["name"], Text("✔ OK", style="ok"))
        else:
            table.add_row(result["name"], Text("✖ FAILED", style="bad"))
    console.print(table)


def show_output(title, output):
    # the last lines of a command's output, for when something failed
    lines = output.splitlines()
    last = "\n".join(lines[-15:])
    console.print(
        Panel(
            Text(last),
            title=Text(" " + title + " ", style="bad"),
            title_align="left",
            border_style="bad",
            box=box.ROUNDED,
            padding=(0, 2),
        )
    )


def show_done(count, run_id):
    line = Text()
    line.append("✔ ", style="ok")
    line.append(str(count) + " package(s) upgraded", style="bold white")
    line.append("   ·   ", style="border")
    line.append("run " + str(run_id), style="muted")
    console.print(Panel(line, box=box.ROUNDED, border_style="ok", expand=False, padding=(0, 2)))


def show_reboot(reasons, auto):
    text = Text()
    text.append("▲ ", style="warn")
    text.append("A reboot is required", style="warn")
    if len(reasons) > 0:
        text.append("\n  because of: ", style="muted")
        text.append(", ".join(reasons), style="white")
    if auto:
        text.append("\n  rebooting in 1 minute — cancel with: ", style="muted")
        text.append("shutdown -c", style="accent")
    console.print(Panel(text, box=box.ROUNDED, border_style="warn", expand=False, padding=(0, 2)))


def show_paths(config, config_path):
    if config_path is None:
        cfg_val = Text("none found (using built-in defaults)", style="warn")
    else:
        cfg_val = Text(config_path, style="white")

    rows = [
        ("Config file", cfg_val),
        ("Database", Text(config["db_path"], style="white")),
        ("Backups", Text(config["backup_dir"], style="white")),
        ("Lock file", Text(config["lock_path"], style="white")),
        ("Log file", Text(config["log_file"] or "off", style="white" if config["log_file"] else "muted")),
    ]
    _kv_panel("Where things live", rows)
    note("default config file: /etc/dejavu/config.toml")


# ---- search with fzf ----

def fzf_available():
    return shutil.which("fzf") is not None


def ansi(text, code):
    # wraps text in terminal color codes, which fzf understands with --ansi
    return "\033[" + code + "m" + text + "\033[0m"


CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


def _sanitize_text(text):
    # strip control/escape characters so terminal escape injection cannot occur
    return CONTROL_CHARS_RE.sub("", str(text))


def fzf_lines(rows):
    # widest values, so the columns line up
    name_w = 0
    old_w = 0
    new_w = 0
    for row in rows:
        pkg = row["pkg"]
        name_w = max(name_w, len(_sanitize_text(pkg["name"])))
        old_w = max(old_w, len(_sanitize_text(pkg["old_version"])))
        new_w = max(new_w, len(_sanitize_text(pkg["new_version"])))

    lines = []
    for row in rows:
        pkg = row["pkg"]
        name = _sanitize_text(pkg["name"])
        old_ver = _sanitize_text(pkg["old_version"])
        new_ver = _sanitize_text(pkg["new_version"])
        tag = _sanitize_text(pkg["tag"])
        decision = row["decision"]

        if pkg["security"]:
            kind_plain = "SECURITY"
            kind = ansi("SECURITY", "1;31")
        else:
            kind_plain = "normal"
            kind = ansi("normal  ", "32")

        if decision["action"] == "install":
            decision_plain = "install"
            action = ansi("● install", "1;32")
        elif decision["action"] == "excluded":
            decision_plain = "excluded by config"
            action = ansi("⊘ excluded", "2")
        elif decision["action"] == "quarantined":
            decision_plain = "quarantined (failed previously)"
            action = ansi("✖ quarantined", "1;31")
        else:
            decision_plain = "wait " + str(decision["days_left"]) + " more days"
            action = ansi("◌ wait " + str(decision["days_left"]) + "d", "33")

        # the part you see and search in
        display = (
            ansi(name.ljust(name_w), "1")
            + "  "
            + ansi(old_ver.ljust(old_w), "2")
            + " → "
            + new_ver.ljust(new_w)
            + "   "
            + kind
            + "   "
            + action
        )

        # the part shown in the preview pane (escape backslashes so printf '%b' only expands our \n)
        first_seen = time.strftime("%Y-%m-%d %H:%M", time.localtime(row["first_seen"]))
        details = (
            "Installed   " + old_ver.replace("\\", "\\\\") + "\\n"
            + "New         " + new_ver.replace("\\", "\\\\") + "\\n"
            + "Type        " + kind_plain + "\\n"
            + "First seen  " + first_seen + "\\n"
            + "Age         " + str(row["days_seen"]) + " days\\n"
            + "Decision    " + decision_plain
        )
        if tag != "":
            details = details + "\\nTag         " + tag.replace("\\", "\\\\")

        # three fields split by tabs: what you see, the preview text, the plain name
        lines.append(display + "\t" + details + "\t" + name)
    return lines


def _fzf_env():
    # strip FZF_DEFAULT_OPTS / FZF_DEFAULT_COMMAND and pin SHELL/PATH so root fzf cannot be hijacked via env
    env = dict(os.environ)
    env.pop("FZF_DEFAULT_OPTS", None)
    env.pop("FZF_DEFAULT_COMMAND", None)
    env["PATH"] = "/usr/sbin:/usr/bin:/sbin:/bin"
    env["SHELL"] = "/bin/sh"
    return env


def pick_row(rows):
    result = subprocess.run(
        [
            "fzf",
            "--ansi",
            "--layout", "reverse",
            "--height", "70%",
            "--border", "rounded",
            "--border-label", " ◈ dejavu ",
            "--prompt", "search ❯ ",
            "--pointer", "▶",
            "--info", "inline",
            "--header", "type to filter · enter to pick · esc to cancel",
            "--delimiter", "\t",
            "--with-nth", "1",
            "--preview", "printf '%b' {2}",
            "--preview-window", "right,38%,border-rounded",
            "--color", "bg+:#2a2f3a,fg+:white,hl:#58d1eb,hl+:#58d1eb,pointer:#7aa2f7,prompt:#58d1eb,info:8,border:#45475a,header:8",
        ],
        input="\n".join(fzf_lines(rows)),
        env=_fzf_env(),
        stdout=subprocess.PIPE,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return None  # esc, ctrl-c, or nothing matched

    name = result.stdout.strip().split("\t")[-1]
    for row in rows:
        if row["pkg"]["name"] == name:
            return row
    return None


def show_package(row):
    pkg = row["pkg"]
    rows = [
        ("Installed", Text(pkg["old_version"], style="muted")),
        ("New", Text(pkg["new_version"], style="accent")),
        ("Type", type_text(pkg)),
        ("First seen", Text(time.strftime("%Y-%m-%d %H:%M", time.localtime(row["first_seen"])), style="white")),
        ("Age", Text(str(row["days_seen"]) + " days", style="white")),
        ("Decision", decision_text(row["decision"])),
    ]
    if pkg["tag"] != "":
        rows.append(("Tag", tag_text(pkg["tag"])))
    _kv_panel(pkg["name"], rows, border_style="brand")


# ---- live view while apt works ----

LIVE_WIDTH = 74  # the panel is always this wide (or the terminal width, if smaller)
LIVE_LINES = 6  # rows reserved for finished packages, so the height never changes


def render_live(state):
    if state["ended"] is None:
        elapsed = int(time.time() - state["started"])
    else:
        elapsed = int(state["ended"] - state["started"])

    # every piece has a fixed width, so the row never grows or shrinks
    top = Table.grid(padding=(0, 2))
    top.add_row(
        ProgressBar(
            total=100,
            completed=state["percent"],
            width=32,
            complete_style="accent",
            finished_style="ok",
            pulse_style="brand",
        ),
        Text(format(state["percent"], "5.1f") + "%", style="accent"),
        Text((str(len(state["done"])) + " done").rjust(8), style="muted"),
        Text((str(elapsed) + "s").rjust(5), style="muted"),
    )

    # no_wrap + ellipsis: a long line is cut with "..." instead of wrapping
    lines = Text(no_wrap=True, overflow="ellipsis")
    lines.append("› ", style="brand")
    lines.append(state["now"], style="white")

    shown = state["done"][-LIVE_LINES:]
    for i in range(LIVE_LINES):
        lines.append("\n")
        if i < len(shown):
            lines.append("✔ ", style="ok")
            lines.append(shown[i], style="muted")

    if state["status"] == "ok":
        border = "ok"
    elif state["status"] == "failed":
        border = "bad"
    else:
        border = "brand"

    return Panel(
        Group(top, Text(""), lines),
        title=Text(" " + state["title"] + " ", style="bold white"),
        title_align="left",
        box=box.ROUNDED,
        border_style=border,
        width=min(LIVE_WIDTH, console.width),
        padding=(0, 2),
    )


def start_live(title):
    state = {
        "title": title,
        "percent": 0.0,
        "now": "starting...",
        "done": [],
        "status": "running",
        "started": time.time(),
        "ended": None,
    }
    # Live calls render_live again about 8 times a second, so the timer keeps ticking.
    # vertical_overflow="crop" cuts the panel on a very short terminal instead of leaving ghosts
    live = Live(
        get_renderable=lambda: render_live(state),
        console=console,
        refresh_per_second=8,
        vertical_overflow="crop",
    )
    state["live"] = live
    live.start()
    return state


def update_live(state, progress):
    state["percent"] = progress["percent"]
    state["now"] = progress["text"]
    # apt prints "Installed <package> (<version>)" when one package is completely done
    if progress["text"].startswith("Installed "):
        state["done"].append(progress["text"][len("Installed "):])


def stop_live(state, ok):
    if ok:
        state["percent"] = 100.0
        state["status"] = "ok"
        state["now"] = "finished"
    else:
        state["status"] = "failed"
        state["now"] = "failed"
    state["ended"] = time.time()
    state["live"].refresh()
    state["live"].stop()


# ---- history and status ----

STATUS_STYLES = {
    "ok": ("● ok", "ok"),
    "rolled_back": ("↺ rolled_back", "warn"),
    "started": ("◌ started", "muted"),
    "failed": ("✖ failed", "bad"),
    "unhealthy": ("▲ unhealthy", "bad"),
    "rollback_failed": ("✖ rollback_failed", "bad"),
}


def status_text(status):
    label, style = STATUS_STYLES.get(status, (status, "muted"))
    return Text(label, style=style)


def format_time(seconds):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(seconds))


def format_bytes(num_bytes):
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            if unit == "B":
                return str(int(value)) + " B"
            return format(value, ".1f") + " " + unit
        value /= 1024.0
    return str(num_bytes) + " B"


def show_next_run(info):
    if info["timer"] == "active":
        timer_text = Text("● active", style="ok")
    else:
        timer_text = Text("○ " + info["timer"], style="warn")

    if info["next_timer_run"] is not None:
        next_text = Text(info["next_timer_run"], style="accent")
        if info["next_timer_in"]:
            next_text.append("  (" + info["next_timer_in"] + ")", style="muted")
    else:
        next_text = Text("not scheduled", style="muted")

    if info["last_timer_run"] is not None:
        last_text = Text(info["last_timer_run"], style="white")
    else:
        last_text = Text("none yet", style="muted")

    rows = [
        ("Timer", timer_text),
        ("Next run", next_text),
        ("Last run", last_text),
    ]

    window = info.get("window")
    if window is not None:
        window_text = Text(window["text"], style="white")
        if window["set"]:
            if window["open"]:
                window_text.append("   ● open now", style="ok")
            else:
                window_text.append("   ○ closed", style="warn")
                if window["next"] is not None:
                    window_text.append(" · opens " + window["next"].replace("T", " "), style="muted")
        rows.append(("Window", window_text))

    _kv_panel("Next scheduled run", rows, border_style="brand")


def show_history(runs):
    table = _make_table("Upgrade history")
    table.add_column("When", style="white")
    table.add_column("Run id", style="muted")
    table.add_column("Packages", justify="right", style="bold white")
    table.add_column("Status")
    table.add_column("What", style="muted")

    for run in runs:
        names = ", ".join(run["packages"][:4])
        if len(run["packages"]) > 4:
            names = names + " +" + str(len(run["packages"]) - 4) + " more"
        table.add_row(
            format_time(run["run_time"]),
            str(run["run_time"]),
            str(run["count"]),
            status_text(run["status"]),
            names,
        )
    console.print(table)


def show_status(info):
    if info["config_file"] is None:
        config_text = Text("built-in defaults", style="muted")
    else:
        config_text = Text(info["config_file"], style="white")

    if info["timer"] == "active":
        timer_text = Text("● active", style="ok")
    else:
        timer_text = Text("○ " + info["timer"], style="warn")

    if info.get("next_timer_run") is not None:
        next_timer_text = Text(info["next_timer_run"], style="accent")
        if info.get("next_timer_in"):
            next_timer_text.append("  (" + info["next_timer_in"] + ")", style="muted")
    else:
        next_timer_text = Text("not scheduled", style="muted")

    window = info["window"]
    window_text = Text(window["text"], style="white")
    if window["set"]:
        if window["open"]:
            window_text.append("   ● open now", style="ok")
        else:
            window_text.append("   ○ closed", style="warn")
            if window["next"] is not None:
                window_text.append(" · opens " + window["next"].replace("T", " "), style="muted")

    last = info["last_run"]
    if last is None:
        last_text = Text("none yet", style="muted")
    else:
        last_text = Text()
        last_text.append(format_time(last["run_time"]), style="white")
        last_text.append("  ·  ", style="border")
        last_text.append(str(last["count"]) + " pkg(s)", style="muted")
        last_text.append("  ·  ", style="border")
        last_text.append_text(status_text(last["status"]))

    if info["reboot_required"]:
        reboot_text = Text("▲ yes  (" + ", ".join(info["reboot_reasons"]) + ")", style="warn")
    else:
        reboot_text = Text("✔ no", style="ok")

    services = info.get("services_to_restart", [])
    if len(services) > 0:
        services_text = Text(
            "▲ " + ", ".join(services[:5]) + (" +" + str(len(services) - 5) + " more" if len(services) > 5 else ""),
            style="warn",
        )
    else:
        services_text = Text("✔ none", style="ok")

    quarantined_count = info.get("quarantined", 0)
    if quarantined_count > 0:
        quarantine_text = Text(
            "▲ " + str(quarantined_count) + " package(s)  (dejavu quarantine)",
            style="warn",
        )
    else:
        quarantine_text = Text("✔ none", style="ok")

    if info["notifications"]:
        notify_text = Text("● Discord on", style="ok")
    else:
        notify_text = Text("○ off (log file only)", style="muted")

    log_text = Text("off", style="muted") if info["log_file"] == "" else Text(info["log_file"], style="white")

    rows = [
        ("Host", Text(info["host"], style="bold white")),
        ("Config", config_text),
        None,
        ("Timer", timer_text),
        ("Next timer run", next_timer_text),
        ("Window", window_text),
        ("Last run", last_text),
        None,
        ("Reboot needed", reboot_text),
        ("Service restarts", services_text),
        ("Quarantined", quarantine_text),
        None,
        ("Backup", Text(info["backup"], style="white")),
        ("Notifications", notify_text),
        ("Health checks", Text(str(info["checks"]), style="white")),
        ("Log file", log_text),
    ]
    _kv_panel("System status", rows, border_style="brand")


def show_quarantine(entries):
    table = _make_table("Quarantined versions")
    table.add_column("Package", style="bold white")
    table.add_column("Version", style="bad")
    table.add_column("When", style="muted")
    table.add_column("Reason", style="white")
    for item in entries:
        table.add_row(
            item["name"],
            item["version"],
            format_time(item["quarantined_at"]),
            item["reason"],
        )
    console.print(table)


def show_backups(backups):
    table = _make_table("Saved .deb backups")
    table.add_column("When", style="white")
    table.add_column("Run id", style="muted")
    table.add_column("Packages", justify="right", style="bold white")
    table.add_column("Size", justify="right", style="accent")
    table.add_column("What", style="muted")

    total_bytes = 0
    for item in backups:
        total_bytes += item["size_bytes"]
        names = ", ".join(item["packages"][:4])
        if len(item["packages"]) > 4:
            names = names + " +" + str(len(item["packages"]) - 4) + " more"
        table.add_row(
            format_time(item["run_id"]),
            str(item["run_id"]),
            str(len(item["packages"])),
            format_bytes(item["size_bytes"]),
            names,
        )
    console.print(table)
    note(str(len(backups)) + " generation(s)  ·  total " + format_bytes(total_bytes))


def show_doctor(results):
    table = _make_table("Doctor preflight")
    table.add_column("Check", style="bold white")
    table.add_column("Status")
    table.add_column("Details", style="muted")

    ok_count = 0
    warn_count = 0
    fail_count = 0
    for item in results:
        status = item["status"]
        if status == "ok":
            ok_count += 1
            badge = Text("✔ OK", style="ok")
        elif status == "warn":
            warn_count += 1
            badge = Text("▲ WARN", style="warn")
        else:
            fail_count += 1
            badge = Text("✖ FAIL", style="bad")
        table.add_row(item["name"], badge, item["detail"])
    console.print(table)

    summary = Text()
    summary.append(str(ok_count), style="ok")
    summary.append(" passed", style="muted")
    summary.append("   ·   ", style="border")
    summary.append(str(warn_count), style="warn")
    summary.append(" warnings", style="muted")
    summary.append("   ·   ", style="border")
    summary.append(str(fail_count), style="bad")
    summary.append(" failed", style="muted")
    console.print(Panel(summary, box=box.ROUNDED, border_style="border", expand=False, padding=(0, 2)))


def show_services_to_restart(services):
    text = Text()
    text.append("▲ ", style="warn")
    text.append("Services using outdated libraries", style="warn")
    text.append("\n  " + ", ".join(services), style="bold white")
    text.append("\n  restart with: ", style="muted")
    text.append("sudo systemctl restart " + " ".join(services[:5]), style="accent")
    console.print(Panel(text, box=box.ROUNDED, border_style="warn", expand=False, padding=(0, 2)))
