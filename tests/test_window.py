import datetime

import pytest

from dejavu.window import describe_window, in_window, next_window_start, parse_time

SAT_3AM = datetime.datetime(2026, 12, 26, 3, 0)  # a Saturday
WED_10AM = datetime.datetime(2026, 12, 23, 10, 0)  # a Wednesday


def test_parse_time():
    assert parse_time("02:30") == 150


def test_parse_time_bad():
    with pytest.raises(ValueError):
        parse_time("25:00")
    with pytest.raises(ValueError):
        parse_time("noon")


def test_no_window_means_always_open():
    assert in_window(WED_10AM, [], "", "") is True


def test_inside_window():
    assert in_window(SAT_3AM, ["sat"], "02:00", "05:00") is True


def test_wrong_day():
    assert in_window(WED_10AM, ["sat"], "02:00", "05:00") is False


def test_wrong_time():
    assert in_window(datetime.datetime(2026, 12, 26, 6, 0), ["sat"], "02:00", "05:00") is False


def test_end_is_not_included():
    assert in_window(datetime.datetime(2026, 12, 26, 5, 0), ["sat"], "02:00", "05:00") is False


def test_overnight_window_belongs_to_the_day_it_started():
    # starts Saturday 22:00, ends Sunday 04:00
    assert in_window(datetime.datetime(2026, 12, 26, 23, 0), ["sat"], "22:00", "04:00") is True
    assert in_window(datetime.datetime(2026, 12, 27, 1, 0), ["sat"], "22:00", "04:00") is True
    assert in_window(datetime.datetime(2026, 12, 27, 23, 0), ["sat"], "22:00", "04:00") is False


def test_days_only():
    assert in_window(SAT_3AM, ["sat"], "", "") is True
    assert in_window(WED_10AM, ["sat"], "", "") is False


def test_next_window_start():
    assert next_window_start(WED_10AM, ["sat"], "02:00", "05:00") == datetime.datetime(2026, 12, 26, 2, 0)


def test_next_window_start_without_window():
    assert next_window_start(WED_10AM, [], "", "") is None


def test_describe_window():
    assert describe_window(["sat", "sun"], "02:00", "05:00") == "sat,sun 02:00-05:00"
    assert describe_window([], "", "") == "any time"
