from dejavu.cli import format_relative, parse_systemd_timestamp, parse_timer_show


def test_format_relative():
    assert format_relative(-5) == "any moment"
    assert format_relative(45) == "in 45s"
    assert format_relative(180) == "in 3m"
    assert format_relative(3600) == "in 1h"
    assert format_relative(3600 + 15 * 60) == "in 1h 15m"
    assert format_relative(2 * 86400 + 3 * 3600) == "in 2d 3h"


def test_parse_systemd_timestamp_unix():
    formatted, rel = parse_systemd_timestamp("@1700003600", now=1700000000)
    assert formatted is not None
    assert rel == "in 1h"


def test_parse_systemd_timestamp_empty():
    assert parse_systemd_timestamp("") == (None, None)
    assert parse_systemd_timestamp("n/a") == (None, None)
    assert parse_systemd_timestamp("@0") == (None, None)


def test_parse_timer_show_active():
    sample = (
        "ActiveState=active\n"
        "NextElapseUSecRealtime=@1700001800\n"
        "LastTriggerUSec=@1699998200\n"
    )
    info = parse_timer_show(sample, now=1700000000)
    assert info["timer"] == "active"
    assert info["next_timer_run"] is not None
    assert info["next_timer_in"] == "in 30m"
    assert info["last_timer_run"] is not None


def test_parse_timer_show_inactive():
    sample = "ActiveState=inactive\nNextElapseUSecRealtime=n/a\nLastTriggerUSec=n/a\n"
    info = parse_timer_show(sample, now=1700000000)
    assert info["timer"] == "inactive"
    assert info["next_timer_run"] is None
    assert info["next_timer_in"] is None
    assert info["last_timer_run"] is None
