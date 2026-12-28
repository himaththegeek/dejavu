from dejavu.notify import build_payload, format_packages

PKGS = [{"name": "curl", "old_version": "1.0", "new_version": "2.0"}]


def test_format_packages():
    assert format_packages(PKGS) == "curl 1.0 -> 2.0"


def test_format_packages_cuts_long_lists():
    text = format_packages(PKGS * 20, limit=15)
    assert text.splitlines()[-1] == "... and 5 more"


def test_payload_shape():
    payload = build_payload("Upgrade finished", "ok", "1 packages upgraded", PKGS, host="web1")
    embed = payload["embeds"][0]
    assert embed["title"] == "Upgrade finished"
    assert embed["fields"][0]["value"] == "web1"
    assert "curl 1.0 -> 2.0" in embed["fields"][1]["value"]


def test_payload_stays_under_discord_limits():
    many = [{"name": "p" * 60, "old_version": "1" * 30, "new_version": "2" * 30}] * 50
    embed = build_payload("t", "ok", "x" * 5000, many, host="h")["embeds"][0]
    assert len(embed["description"]) <= 2000
    assert len(embed["fields"][1]["value"]) <= 1024


def test_payload_supports_info_extra_fields_and_timestamp():
    payload = build_payload(
        "Scan completed",
        "info",
        "No updates ready",
        host="web1",
        extra_fields=[{"name": "Scanned at", "value": "2026-12-23 19:30:00", "inline": True}],
        timestamp="2026-12-23T14:00:00+00:00",
    )
    embed = payload["embeds"][0]
    assert embed["timestamp"] == "2026-12-23T14:00:00+00:00"
    assert embed["fields"][1]["name"] == "Scanned at"
    assert embed["fields"][1]["value"] == "2026-12-23 19:30:00"
