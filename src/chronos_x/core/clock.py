from datetime import UTC, date, datetime, time

DECISION_TIME = time(20, 0)  # plans are made in the evening of a business date for the next day


def origin_instant(d: date) -> datetime:
    return datetime.combine(d, DECISION_TIME, tzinfo=UTC)
