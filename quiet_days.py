"""Tells a public holiday from a broken crawl, when a window comes back empty.

Nothing published on a working day is a broken crawl until shown otherwise. On a public holiday it is
the ordinary answer, but a crawl can break on a holiday too. So an empty holiday is believed only when
the same search still finds the last ordinary working day before it.

Only holidays set by law are listed. A day most offices merely take off stays a working day here: if it
comes back empty it reads as a failed discovery, and a person looks.
"""
import datetime

FIXED = frozenset("01-01 01-06 05-01 12-06 12-25 12-26".split())
AFTER_EASTER = (-2, 0, 1, 39, 49)  # days from Easter Sunday


def easter(year):
    """Easter Sunday, Gregorian (the anonymous algorithm of Meeus)."""
    a, b, c = year % 19, year // 100, year % 100
    d = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    e = (32 + 2 * (b % 4) + 2 * (c // 4) - d - c % 4) % 7
    f = d + e - 7 * ((a + 11 * d + 22 * e) // 451) + 114
    return datetime.date(year, f // 31, f % 31 + 1)


def holiday(day):
    """Is this ISO date a public holiday in Finland?"""
    date = datetime.date.fromisoformat(day)
    return day[5:] in FIXED or (date - easter(date.year)).days in AFTER_EASTER


def ordinary_day_before(day):
    """The last Monday to Friday before `day` that is no public holiday."""
    date = datetime.date.fromisoformat(day)
    while True:
        date -= datetime.timedelta(days=1)
        if date.weekday() < 5 and not holiday(date.isoformat()):
            return date.isoformat()


def rested(days, ask):
    """Did the country rest on all of `days`, the publishing days of an empty window?

    `ask` is the search the window was read with, called with one ISO date; it answers the rows.
    """
    if not days or not all(holiday(day) for day in days):
        return False
    before = ordinary_day_before(min(days))
    try:
        found = len(ask(before))
    except Exception as exc:
        print("  %s is a public holiday, but the search failed on %s: %s" % (days[0], before, str(exc)[:120]))
        return False
    print("  %s is a public holiday and came back empty; the same search finds %d on %s" % (days[0], found, before))
    return found > 0
