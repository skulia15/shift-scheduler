"""Roll a finished roster forward into the next planning period."""

from __future__ import annotations

from datetime import timedelta

from .holidays import holidays_between
from .models import Assignment, LedgerEntry, Period, Project, StaffStats, same_day_next_month
from .validator import evaluate

HISTORY_DAYS = 7


def next_period(project: Project, roster: list[Assignment]) -> Project:
    """Same unit and rules, the following dates; the last week becomes history and the
    period's weekends, nights, holiday shifts and overtime are added to the ledger."""
    evaluation = evaluate(project, roster)
    start = project.period.start + timedelta(days=project.period.days)
    days = project.period.days
    if project.period.monthly:
        start = same_day_next_month(project.period.start)
        days = (same_day_next_month(start) - start).days
    prior = {e.staff_id: e for e in project.ledger}
    ledger = []
    for st in evaluation.staff:
        ledger.append(add_to_ledger(prior.get(st.staff_id, LedgerEntry(staff_id=st.staff_id)), st))
    return project.model_copy(
        update={
            "period": Period(start=start, days=days, monthly=project.period.monthly),
            "history": [a for a in roster if start - timedelta(days=HISTORY_DAYS) <= a.date < start],
            "ledger": ledger,
            "leave": [lv for lv in project.leave if lv.end >= start],
            "public_holidays": holidays_between(start, days, project.rules.agreement),
        }
    )


def add_to_ledger(entry: LedgerEntry, st: StaffStats) -> LedgerEntry:
    """One more period's totals on top of what a person already carries."""
    return LedgerEntry(
        staff_id=entry.staff_id,
        periods=entry.periods + 1,
        weekends=entry.weekends + st.weekends_worked,
        nights=entry.nights + st.night_shifts,
        holiday_shifts=entry.holiday_shifts + st.holiday_shifts,
        major_holiday_shifts=entry.major_holiday_shifts + st.major_holiday_shifts,
        overtime_hours=round(entry.overtime_hours + st.overtime_hours, 2),
        requests_denied=entry.requests_denied + st.requests_denied,
    )
