import os
from urllib.parse import urlparse

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore[no-redef]

from dejavu.window import DAY_NAMES, parse_time

DEFAULT_CONFIG_FILE = "/etc/dejavu/config.toml"
WEBHOOK_HOSTS = ("discord.com", "discordapp.com")

KNOWN_SETTINGS = [
    "lock_path",
    "db_path",
    "backup_dir",
    "backup",
    "backup_only",
    "backup_keep",
    "exclude",
    "min_free_disk_mb",
    "security_soak_days",
    "other_soak_days",
    "auto_rollback",
    "auto_reboot",
    "window_days",
    "window_start",
    "window_end",
    "discord_webhook",
    "notify_on_scan",
    "log_file",
    "log_level",
    "tags",
    "checks",
]

LOG_LEVELS = ["debug", "info", "warning", "error"]

# used when the config file has no [tags] table
DEFAULT_TAGS = {
    "libc6": "CORE",
    "systemd": "CORE",
    "dbus": "CORE",
    "openssh-server": "SSH",
}

# every kind of health check, and the keys it needs
REQUIRED_FOR_CHECK = {
    "systemd": ["unit"],
    "http": ["url"],
    "tcp": ["host", "port"],
    "command": ["command"],
}


def find_config_file(path=DEFAULT_CONFIG_FILE):
    # the standard config file, if it exists
    if os.path.isfile(path):
        return path
    return None


def validate_checks(checks):
    if not isinstance(checks, list):
        raise ValueError("checks must be written as [[checks]]")  # noqa: TRY004
    for check in checks:
        if not isinstance(check, dict):
            raise ValueError("each check must be a table, written as [[checks]]")  # noqa: TRY004
        kind = check.get("type")
        if kind not in REQUIRED_FOR_CHECK:
            raise ValueError("unknown check type: " + str(kind))
        for key in REQUIRED_FOR_CHECK[kind]:
            if key not in check:
                raise ValueError("a " + kind + " check needs: " + key)
        if kind == "http":
            url = check["url"]
            if not isinstance(url, str) or not url.startswith(("http://", "https://")):
                raise ValueError("http check url must start with http:// or https://")
        if kind == "tcp":
            port = check["port"]
            if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
                raise ValueError("tcp check port must be a number between 1 and 65535")
        if kind == "command":
            cmd = check["command"]
            if isinstance(cmd, list):
                if len(cmd) == 0 or not all(isinstance(part, str) for part in cmd):
                    raise ValueError("command check list must contain non-empty text arguments")
            elif not isinstance(cmd, str) or cmd.strip() == "":
                raise ValueError("command check must be a non-empty string or list of strings")


def is_valid_discord_webhook(url):
    if url == "":
        return True
    if any(c.isspace() for c in url):
        return False
    parsed = urlparse(url)
    return (
        parsed.scheme == "https"
        and parsed.netloc in WEBHOOK_HOSTS
        and parsed.path.startswith("/api/webhooks/")
        and len(parsed.path) > len("/api/webhooks/")
    )


def get_bool(settings, name, default):
    # "false" in quotes would be text, and text counts as true, so insist on a real true/false
    value = settings.get(name, default)
    if not isinstance(value, bool):
        raise ValueError(name + " must be true or false, without quotes")  # noqa: TRY004
    return value


def get_int(settings, name, default, minimum=0):
    value = settings.get(name, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(name + " must be a whole number")  # noqa: TRY004
    if value < minimum:
        raise ValueError(name + " must be at least " + str(minimum))
    return value


def get_text(settings, name, default):
    value = settings.get(name, default)
    if not isinstance(value, str):
        raise ValueError(name + " must be text, in quotes")  # noqa: TRY004
    return value


def get_text_list(settings, name):
    value = settings.get(name, [])
    if not isinstance(value, list):
        raise ValueError(name + ' must be a list, like ["a", "b"]')  # noqa: TRY004
    for item in value:
        if not isinstance(item, str):
            raise ValueError(name + " must only contain text")  # noqa: TRY004
    return value


def check_window(days, start, end):
    for day in days:
        if day not in DAY_NAMES:
            raise ValueError("window_days has an unknown day: " + day + " (use mon, tue, wed, thu, fri, sat, sun)")
    if (start == "") != (end == ""):
        raise ValueError("window_start and window_end must be set together")
    if start != "":
        parse_time(start)
        parse_time(end)
        if start == end:
            raise ValueError("window_start and window_end must be different")


def load_config(path=None):
    # settings from the user's file (empty if no file given)
    settings = {}
    if path is not None:
        with open(path, "rb") as f:
            settings = tomllib.load(f)

    # catch typos like "secuirty_soak_days"
    for key in settings:
        if key not in KNOWN_SETTINGS:
            raise ValueError("unknown setting: " + key)

    # tags must be a table, like [tags]
    tags = settings.get("tags", DEFAULT_TAGS)
    if not isinstance(tags, dict):
        raise ValueError("tags must be a table, write it as [tags]")  # noqa: TRY004

    # checks are checked now, so a typo fails here and not after an upgrade
    checks = settings.get("checks", [])
    validate_checks(checks)

    window_days = get_text_list(settings, "window_days")
    window_start = get_text(settings, "window_start", "")
    window_end = get_text(settings, "window_end", "")
    check_window(window_days, window_start, window_end)

    webhook = get_text(settings, "discord_webhook", "")
    if not is_valid_discord_webhook(webhook):
        raise ValueError("discord_webhook must start with https://discord.com/api/webhooks/")

    log_level = get_text(settings, "log_level", "info").lower()
    if log_level not in LOG_LEVELS:
        raise ValueError("log_level must be one of: " + ", ".join(LOG_LEVELS))

    # use the user's value if there is one, otherwise the default
    return {
        "lock_path": get_text(settings, "lock_path", "/run/dejavu.lock"),
        "db_path": get_text(settings, "db_path", "/var/lib/dejavu/state.db"),
        "backup_dir": get_text(settings, "backup_dir", "/var/lib/dejavu/debs"),
        "backup": get_bool(settings, "backup", True),
        "backup_only": get_text_list(settings, "backup_only"),
        "backup_keep": get_int(settings, "backup_keep", 1, minimum=0),
        "exclude": get_text_list(settings, "exclude"),
        "min_free_disk_mb": get_int(settings, "min_free_disk_mb", 500, minimum=0),
        "security_soak_days": get_int(settings, "security_soak_days", 0, minimum=0),
        "other_soak_days": get_int(settings, "other_soak_days", 3, minimum=0),
        "auto_rollback": get_bool(settings, "auto_rollback", True),
        "auto_reboot": get_bool(settings, "auto_reboot", False),
        "window_days": window_days,
        "window_start": window_start,
        "window_end": window_end,
        "discord_webhook": webhook,
        "notify_on_scan": get_bool(settings, "notify_on_scan", True),
        "log_file": get_text(settings, "log_file", "/var/log/dejavu/dejavu.log"),
        "log_level": log_level,
        "tags": tags,
        "checks": checks,
    }
