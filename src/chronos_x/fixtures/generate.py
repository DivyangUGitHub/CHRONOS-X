"""SYNTHETIC hotel breakfast demand. No real guest records.

Separate RNG streams per series: latent demand, reporting (observation) and the historical
preparation policy. Latent demand is returned separately as simulator truth and must never
reach features, snapshots or the API.
"""

import math
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta

import numpy as np

UNIT = "portions"
EVENT_TIME = time(10, 30)  # breakfast service closes
REPORT_TIME = time(6, 0)  # first report lands the next morning
CORRECTION_TIME = time(12, 0)


@dataclass(frozen=True)
class HotelSpec:
    key: str
    base: float
    weekday_profile: tuple[float, ...]  # Mon..Sun multipliers
    timezone: str
    region: str = "all"


@dataclass(frozen=True)
class TenantSpec:
    slug: str
    name: str
    hotels: tuple[HotelSpec, ...]
    regime_day: int  # index where the latent level shifts (hidden)
    regime_lift: float


BUSINESS = (1.15, 1.2, 1.2, 1.15, 1.0, 0.75, 0.7)
LEISURE = (0.85, 0.8, 0.85, 0.9, 1.05, 1.35, 1.3)
MIXED = (1.0, 1.0, 1.05, 1.05, 1.0, 1.0, 0.9)

SMOKE_TENANTS = (
    TenantSpec(
        "northwind",
        "Northwind Hotels",
        (
            HotelSpec("hotel-01", 140, BUSINESS, "Europe/London", "city"),
            HotelSpec("hotel-02", 85, LEISURE, "Europe/London", "coast"),
            HotelSpec("hotel-03", 210, MIXED, "Europe/London", "city"),
        ),
        regime_day=330,
        regime_lift=1.22,
    ),
    TenantSpec(
        "harbor",
        "Harbor Inns",
        (
            HotelSpec("inn-a", 60, LEISURE, "Asia/Kolkata", "goa"),
            HotelSpec("inn-b", 120, BUSINESS, "Asia/Kolkata", "metro"),
            HotelSpec("inn-c", 95, MIXED, "Asia/Kolkata", "metro"),
        ),
        regime_day=345,
        regime_lift=0.82,
    ),
)


def local_tenants(days: int, hotels: int = 12) -> tuple[TenantSpec, TenantSpec]:
    """Local profile. One tenant changes level inside the final evaluation period, the other changed
    long before it and serves as the stable control."""
    rng = np.random.default_rng(12)
    regions = ("north", "south", "coast")

    def specs(prefix: str, zone: str) -> tuple[HotelSpec, ...]:
        return tuple(
            HotelSpec(f"{prefix}-{i + 1:02d}", float(rng.integers(50, 260)),
                      (BUSINESS, LEISURE, MIXED)[i % 3], zone, regions[i // 2 % 3])
            for i in range(hotels)
        )  # fmt: skip

    return (
        TenantSpec("meridian", "Meridian Hotels", specs("meridian", "Europe/London"),
                   regime_day=days - 110, regime_lift=1.25),
        TenantSpec("lakeside", "Lakeside Lodges", specs("lakeside", "Asia/Kolkata"),
                   regime_day=days // 2, regime_lift=0.85),
    )  # fmt: skip


@dataclass
class SeriesData:
    key: str
    timezone: str
    events: list[dict[str, str]] = field(default_factory=list)
    truth: list[tuple[date, int]] = field(default_factory=list)
    covariates: list[dict[str, str]] = field(default_factory=list)
    region: str = "all"


def _at(d: date, t: time, minutes: int = 0) -> datetime:
    return datetime.combine(d, t, tzinfo=UTC) + timedelta(minutes=minutes)


def _iso(ts: datetime) -> str:
    return ts.strftime("%Y-%m-%dT%H:%M:%SZ")


def holidays(start: date, days: int) -> set[date]:
    fixed = [(1, 1), (5, 1), (8, 15), (12, 24), (12, 25), (12, 31)]
    years = {start.year + i for i in range(days // 365 + 2)}
    return {date(y, m, d) for y in years for m, d in fixed}


def generate_series(
    spec: HotelSpec, tenant: TenantSpec, start: date, days: int, seq: np.random.SeedSequence
) -> SeriesData:
    demand_rng, report_rng, policy_rng = (np.random.default_rng(s) for s in seq.spawn(3))
    hol = holidays(start, days)
    dates = [start + timedelta(i) for i in range(days)]

    mu = np.empty(days)
    for i, d in enumerate(dates):
        annual = 1 + 0.12 * math.sin(2 * math.pi * d.timetuple().tm_yday / 365.25)
        m = spec.base * spec.weekday_profile[d.weekday()] * annual
        if d in hol:
            m *= 1.35
        if i >= tenant.regime_day:
            m *= tenant.regime_lift
        mu[i] = m
    event_days: set[int] = set()
    for _ in range(max(1, days // 70)):  # planned events: two-day uplift
        i = int(demand_rng.integers(0, days - 1))
        mu[i : i + 2] *= 1.5
        event_days.update((i, i + 1))
    for _ in range(max(1, days // 200)):  # demand shocks: 3-5 day slump
        i = int(demand_rng.integers(0, days - 5))
        mu[i : i + int(demand_rng.integers(3, 6))] *= 0.6

    dispersion = 30.0
    demand = demand_rng.negative_binomial(dispersion, dispersion / (dispersion + mu))
    prepared = np.round(mu * policy_rng.normal(1.25, 0.06, days)).astype(int)
    sales = np.minimum(demand, prepared)

    out = SeriesData(
        spec.key,
        spec.timezone,
        region=spec.region,
        truth=list(zip(dates, demand.tolist(), strict=True)),
    )
    for i, d in enumerate(dates):
        if report_rng.random() < 0.015:  # missing day: no report at all
            continue
        value, censored = int(sales[i]), bool(demand[i] > prepared[i])
        late_days = int(report_rng.integers(2, 5)) if report_rng.random() < 0.02 else 1
        available = _at(d + timedelta(late_days), REPORT_TIME, int(report_rng.integers(0, 90)))
        first = value
        corrected = report_rng.random() < 0.06
        if corrected:
            first = int(round(value * report_rng.uniform(0.7, 0.92)))
        base = {
            "series_id": spec.key,
            "period": d.isoformat(),
            "event_at": _iso(_at(d, EVENT_TIME)),
        }
        base |= {"unit": UNIT, "censored": str(censored).lower(), "source": "demo"}
        out.events.append(
            base
            | {
                "event_id": f"{spec.key}-{d.isoformat()}-r1",
                "available_at": _iso(available),
                "revision": "1",
                "target": str(first),
            }
        )
        if corrected:
            fix_at = _at(d + timedelta(late_days + int(report_rng.integers(1, 4))), CORRECTION_TIME)
            out.events.append(
                base
                | {
                    "event_id": f"{spec.key}-{d.isoformat()}-r2",
                    "available_at": _iso(fix_at),
                    "revision": "2",
                    "target": str(value),
                }
            )
    # A fourth stream, spawned after the first three, leaves the demand and reports unchanged.
    rng = np.random.default_rng(seq.spawn(1)[0])
    out.covariates = _covariates(spec.key, dates, event_days, rng)
    return out


def _covariates(
    key: str, dates: list[date], event_days: set[int], rng: np.random.Generator
) -> list[dict[str, str]]:
    """Event calendar and weather as published over time.

    Events are announced 3-30 days ahead, one in five only on the day itself. Weather has a seven-day
    outlook, a next-day forecast and the realized value (published that evening). Temperature does not
    influence demand: it is a deliberately uninformative covariate.
    """
    rows: list[dict[str, str]] = []

    def add(name: str, target: date, value: float, issued: datetime) -> None:
        rows.append({"series_id": key, "name": name, "target_date": target.isoformat(),
                     "value": f"{value:g}", "issued_at": _iso(issued)})  # fmt: skip

    for i, d in enumerate(dates):
        add("planned_event", d, 0, _at(d - timedelta(120), time(9)))
        if i in event_days:
            ahead = 0 if rng.random() < 0.2 else int(rng.integers(3, 31))
            add("planned_event", d, 1, _at(d - timedelta(ahead), time(23)))
        real = 12 + 8 * math.sin(2 * math.pi * (d.timetuple().tm_yday - 100) / 365.25)
        real += rng.normal(0, 3)
        add("temperature", d, round(real + rng.normal(0, 3), 1), _at(d - timedelta(7), time(5)))
        add("temperature", d, round(real + rng.normal(0, 1), 1), _at(d - timedelta(1), time(5)))
        add("temperature", d, round(real, 1), _at(d, time(23)))
    return rows


def generate_tenant(
    tenant: TenantSpec, start: date, days: int, seq: np.random.SeedSequence
) -> list[SeriesData]:
    return [
        generate_series(h, tenant, start, days, s)
        for h, s in zip(tenant.hotels, seq.spawn(len(tenant.hotels)), strict=True)
    ]


def generate(
    seed: int = 42,
    days: int = 420,
    start: date = date(2025, 3, 3),
    tenants: tuple[TenantSpec, ...] = SMOKE_TENANTS,
) -> dict[str, list[SeriesData]]:
    root = np.random.SeedSequence(seed)
    return {
        t.slug: generate_tenant(t, start, days, s)
        for t, s in zip(tenants, root.spawn(len(tenants)), strict=True)
    }


CSV_COLUMNS = (
    "event_id", "series_id", "period", "event_at", "available_at",
    "revision", "target", "unit", "censored", "source",
)  # fmt: skip


def injected_errors(first_key: str) -> list[dict[str, str]]:
    """Deliberately invalid rows so the quality screen shows real quarantine behaviour."""
    row = {
        "series_id": first_key, "period": "2025-03-10", "event_at": "2025-03-10T10:30:00Z",
        "available_at": "2025-03-11T06:00:00Z", "revision": "3", "target": "50",
        "unit": "portions", "censored": "false", "source": "demo-injected-error",
    }  # fmt: skip
    return [
        row | {"event_id": "bad-negative", "target": "-12"},
        row | {"event_id": "bad-unit", "unit": "kg"},
        row | {"event_id": "bad-naive-time", "available_at": "2025-03-11 06:00:00"},
        row | {"event_id": "bad-date", "period": "2025-02-30"},
        row | {"event_id": "bad-before-event", "available_at": "2025-03-09T06:00:00Z"},
    ]
