from datetime import date, timedelta


def business_days_between(start: date, end: date) -> int:
    """Monday-Friday dates in [start, end). Returns 0 when start >= end."""
    if start > end:
        return 0
    days = 0
    d = start
    while d <= end:
        if d.weekday() < 5:
            days += 1
        d += timedelta(days=1)
    return days
