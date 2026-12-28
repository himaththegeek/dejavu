import datetime

# index matches datetime.weekday(): Monday is 0
DAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def parse_time(text):
    # "02:30" becomes minutes since midnight (150)
    pieces = text.split(":")
    if len(pieces) != 2:
        raise ValueError("a time must look like 02:30, got: " + text)
    try:
        hours = int(pieces[0])
        minutes = int(pieces[1])
    except ValueError:
        raise ValueError("a time must look like 02:30, got: " + text)
    if hours < 0 or hours > 23 or minutes < 0 or minutes > 59:
        raise ValueError("a time must look like 02:30, got: " + text)
    return hours * 60 + minutes


def window_is_set(days, start, end):
    return len(days) > 0 or start != ""


def day_allowed(day, days):
    # no days listed means every day
    if len(days) == 0:
        return True
    return DAY_NAMES[day.weekday()] in days


def in_window(now, days, start, end):
    today = now.date()

    if start == "":
        return day_allowed(today, days)

    start_min = parse_time(start)
    end_min = parse_time(end)
    minutes = now.hour * 60 + now.minute

    if start_min < end_min:
        return day_allowed(today, days) and start_min <= minutes < end_min

    # overnight window, like 22:00 to 04:00. It belongs to the day it started on
    if minutes >= start_min:
        return day_allowed(today, days)
    if minutes < end_min:
        return day_allowed(today - datetime.timedelta(days=1), days)
    return False


def next_window_start(now, days, start, end):
    # when does the window open next? None if there is no window
    if not window_is_set(days, start, end):
        return None

    start_min = 0
    if start != "":
        start_min = parse_time(start)

    for offset in range(9):
        day = now.date() + datetime.timedelta(days=offset)
        if not day_allowed(day, days):
            continue
        candidate = datetime.datetime.combine(day, datetime.time(start_min // 60, start_min % 60))
        if candidate > now:
            return candidate
    return None


def describe_window(days, start, end):
    if not window_is_set(days, start, end):
        return "any time"
    if len(days) > 0:
        text = ",".join(days)
    else:
        text = "every day"
    if start != "":
        text = text + " " + start + "-" + end
    return text
