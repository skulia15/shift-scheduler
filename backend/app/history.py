"""Earlier periods from the planner's old workbooks: fairness totals and the last week's shifts.

Each old workbook is read as its own unit (its own clock times and people) and checked with the
current unit's agreement, so weekends, nights, holiday shifts and overtime are counted the way
they were worked. People are matched to the current unit by name. The totals replace the current
ledger, so reading the same files again gives the same result.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from pydantic import BaseModel

from .holidays import holidays_between
from .models import Assignment, LedgerEntry, Project
from .periods import HISTORY_DAYS, add_to_ledger
from .validator import evaluate
from .workbook import import_workbook


class PeriodRead(BaseModel):
    file: str
    start: date
    end: date
    people: int
    matched: int
    unmatched: list[str]


class HistoryImport(BaseModel):
    project: Project
    periods: list[PeriodRead]
    history_shifts: int
    warnings: list[str]


def _key(name: str) -> str:
    return re.sub(r"\s+", " ", name).strip().casefold()


def import_history(project: Project, files: list[tuple[str, bytes]]) -> HistoryImport:
    by_name = {_key(s.name): s.id for s in project.staff}
    by_number = {s.employee_number: s.id for s in project.staff if s.employee_number}
    warnings: list[str] = []

    read = []
    for filename, content in files:
        try:
            wb = import_workbook(content)
        except ValueError as e:
            warnings.append(f"{filename}: {e}")
            continue
        if not wb.named:
            warnings.append(f"{filename}: the sheet has no names, so people can't be matched; skipped")
            continue
        if wb.project.period.start >= project.period.start:
            warnings.append(f"{filename}: starts {wb.project.period.start}, not before the current period; skipped")
            continue
        read.append((filename, wb))
    read.sort(key=lambda x: x[1].project.period.start)
    starts = [wb.project.period.start for _, wb in read]
    for a, b in zip(starts, starts[1:]):
        if a == b:
            warnings.append(f"Two files start on {a}; both were counted")

    ledger = {s.id: LedgerEntry(staff_id=s.id) for s in project.staff}
    periods: list[PeriodRead] = []
    for filename, wb in read:
        old = wb.project
        p = old.model_copy(
            update={
                "rules": project.rules,
                "public_holidays": holidays_between(old.period.start, old.period.days, project.rules.agreement),
                "custom_rules": [],
            }
        )
        idmap: dict[str, str] = {}
        unmatched: list[str] = []
        for s in old.staff:
            sid = by_number.get(s.employee_number or "") or by_name.get(_key(s.name))
            if sid:
                idmap[s.id] = sid
            else:
                unmatched.append(s.name)
        for st in evaluate(p, wb.roster).staff:
            if st.staff_id in idmap:
                sid = idmap[st.staff_id]
                ledger[sid] = add_to_ledger(ledger[sid], st)
        dates = old.period.dates()
        periods.append(PeriodRead(file=filename, start=dates[0], end=dates[-1], people=len(old.staff), matched=len(idmap), unmatched=unmatched))

    # The week before the current period, for the rest rules: only from a file that ends right before it.
    history: list[Assignment] = []
    if read and read[-1][1].project.period.dates()[-1] + timedelta(days=1) == project.period.start:
        filename, wb = read[-1]
        by_clock = {(s.start, s.end): s.id for s in project.shift_types}
        clock = {s.id: (s.start, s.end) for s in wb.project.shift_types}
        idmap = {s.id: sid for s in wb.project.staff if (sid := by_number.get(s.employee_number or "") or by_name.get(_key(s.name)))}
        since = project.period.start - timedelta(days=HISTORY_DAYS)
        missing: set[str] = set()
        for a in wb.roster:
            if a.date < since or a.staff_id not in idmap:
                continue
            shift = by_clock.get(clock[a.shift_id])
            if shift is None:
                missing.add(f"{clock[a.shift_id][0]}-{clock[a.shift_id][1]}")
                continue
            history.append(Assignment(staff_id=idmap[a.staff_id], date=a.date, shift_id=shift))
        if missing:
            warnings.append(f"{filename}: clock times not in this unit, left out of last week: {', '.join(sorted(missing))}")
    elif read:
        warnings.append("The newest file doesn't end the day before this period, so last week's shifts weren't carried over")

    counted = [e for e in ledger.values() if e.periods]
    return HistoryImport(
        project=project.model_copy(update={"ledger": counted, "history": history if history else project.history}),
        periods=periods,
        history_shifts=len(history),
        warnings=warnings,
    )
