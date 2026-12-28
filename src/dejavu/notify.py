import datetime
import http.client
import json
import socket
import urllib.error
import urllib.request

COLORS = {
    "ok": 0x2ECC71,
    "info": 0x3498DB,
    "warn": 0xF1C40F,
    "bad": 0xE74C3C,
}


def format_packages(packages, limit=15):
    lines = []
    for pkg in packages[:limit]:
        lines.append(pkg["name"] + " " + str(pkg["old_version"]) + " -> " + pkg["new_version"])
    hidden = len(packages) - limit
    if hidden > 0:
        lines.append("... and " + str(hidden) + " more")
    return "\n".join(lines)


def build_payload(title, status, text, packages=None, host=None, extra_fields=None, timestamp=None):
    if host is None:
        host = socket.gethostname()
    if timestamp is None:
        timestamp = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")

    fields = [{"name": "Host", "value": host, "inline": True}]

    if packages:
        # Discord cuts fields at 1024 characters, so stay under that
        body = format_packages(packages)[:950]
        fields.append(
            {
                "name": "Packages (" + str(len(packages)) + ")",
                "value": "```\n" + body + "\n```",
            }
        )

    if extra_fields:
        for field in extra_fields:
            fields.append(
                {
                    "name": str(field["name"])[:256],
                    "value": str(field["value"])[:1024],
                    "inline": bool(field.get("inline", False)),
                }
            )

    embed = {
        "title": title[:256],
        "description": text[:2000],
        "color": COLORS[status],
        "fields": fields,
        "timestamp": timestamp,
    }
    return {"username": "dejavu", "embeds": [embed]}


def send_discord(webhook, payload):
    # never raises, and never puts the webhook address in an error message
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        webhook,
        data=data,
        headers={"Content-Type": "application/json", "User-Agent": "dejavu/0.1"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10):
            return {"ok": True, "error": ""}
    except urllib.error.HTTPError as error:
        return {"ok": False, "error": "Discord answered with status " + str(error.code)}
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as error:
        return {"ok": False, "error": type(error).__name__}
