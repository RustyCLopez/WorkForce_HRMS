"""Calendar cutoff validation and salary allocation independent of split size."""
from calendar import monthrange
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from flask import abort


def cutoff_bounds(day, frequency):
    last = monthrange(day.year, day.month)[1]
    if frequency == "monthly":
        return day.replace(day=1), day.replace(day=last)
    if frequency == "semi-monthly":
        return day.replace(day=1 if day.day <= 15 else 16), day.replace(day=15 if day.day <= 15 else last)
    abort(400, "Select monthly or semi-monthly payroll.")


def allocation(monthly_amount, start, end):
    """Allocate half the monthly amount to each half; distribute rounding cents once.

    Taking cumulative differences keeps disjoint partial periods from paying the
    same salary or rounding cent twice, including when pay frequency changes.
    """
    amount = Decimal(str(monthly_amount))
    last = monthrange(start.year, start.month)[1]
    def through(day):
        if day < 1:
            return Decimal(0)
        fraction = Decimal(day) / 30 if day <= 15 else Decimal("0.5") + Decimal(day - 15) / (2 * (last - 15))
        return (amount * fraction).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return through(end.day) - through(start.day - 1)


def payroll_period(employee, start, end, frequency, versions):
    first, last = cutoff_bounds(start, frequency)
    if end < start or end > last:
        abort(400, "Use one calendar month, or one semi-monthly cutoff (1–15 or 16–month end).")
    paid_start = max(start, employee.hired_on)
    if paid_start > end:
        abort(400, "The payroll period ends before this employee's hire date.")
    if any(paid_start < effective <= end for effective in versions):
        abort(400, "A payroll configuration changes during this cutoff. Split the payroll period at its effective date.")
    segment_start = max(first, employee.hired_on,
                        max((day for day in versions if first <= day <= paid_start), default=first))
    segment_end = min(last, min((day - timedelta(days=1) for day in versions if day > paid_start), default=last))
    # A full cutoff may include pre-hire days; only employed days are paid.
    valid_start = start == segment_start or (start == first and segment_start == employee.hired_on)
    issue = None if valid_start and end == segment_end else f"Finalize the standard cutoff {segment_start} to {segment_end}. Short previews are prorated; arbitrary partial cutoffs cannot be finalized."
    return paid_start, {"method": "Calendar days within semi-monthly halves; cumulative cent rounding",
        "cutoff_start": str(first), "cutoff_end": str(last), "paid_start": str(paid_start),
        "paid_end": str(end), "paid_calendar_days": (end-paid_start).days+1,
        "cutoff_calendar_days": (last-first).days+1,
        "partial": paid_start != first or end != last, "finalization_issue": issue}
