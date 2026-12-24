"""Earlier periods read from the planner's old workbooks."""

import io
from datetime import date, timedelta

from openpyxl import Workbook

from app.history import import_history
from app.workbook import import_workbook

NIGHT, DAY = "23:59-07:59", "08:00-16:00"


def sheet(start: date, rows: dict[str, list[str | None]], named: bool = True) -> bytes:
    days = [start + timedelta(days=k) for k in range(7)]
    wb = Workbook()
    ws = wb.active
    ws.append(["Nafn", *days, "Hlutfall"] if named else [*days, "Hlutfall"])
    for name, cells in rows.items():
        ws.append([name, *cells, 0.8] if named else [*cells, 0.8])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


W1, W2, W3 = date(2027, 1, 4), date(2027, 1, 11), date(2027, 1, 18)
CURRENT = sheet(W3, {"Anna Jónsdóttir": [DAY] * 3 + [None] * 4, "Bjarni Pálsson": [DAY] * 3 + [None] * 4})


def current():
    return import_workbook(CURRENT).project


def test_old_workbooks_add_up_per_person_matched_by_name():
    w1 = sheet(W1, {"Anna Jónsdóttir": [NIGHT, NIGHT] + [None] * 5, "Bjarni Pálsson": [DAY] * 5 + [None] * 2})
    w2 = sheet(W2, {"anna  jónsdóttir": [NIGHT] + [None] * 6, "Bjarni Pálsson": [None] * 5 + [DAY, DAY]})
    project = current()
    result = import_history(project, [("feb.xlsx", w2), ("jan.xlsx", w1)])  # any order
    ids = {s.name: s.id for s in project.staff}
    ledger = {e.staff_id: e for e in result.project.ledger}
    assert ledger[ids["Anna Jónsdóttir"]].nights == 3
    assert ledger[ids["Anna Jónsdóttir"]].periods == 2
    assert ledger[ids["Bjarni Pálsson"]].weekends == 1
    assert [p.file for p in result.periods] == ["jan.xlsx", "feb.xlsx"]
    assert all(p.matched == 2 and not p.unmatched for p in result.periods)


def test_reading_the_same_files_again_gives_the_same_totals():
    w1 = sheet(W1, {"Anna Jónsdóttir": [NIGHT] * 2 + [None] * 5})
    once = import_history(current(), [("jan.xlsx", w1)]).project
    twice = import_history(once, [("jan.xlsx", w1)]).project
    assert once.ledger == twice.ledger


def test_last_week_carries_over_when_the_file_ends_the_day_before():
    w2 = sheet(W2, {"Anna Jónsdóttir": [None] * 6 + [NIGHT], "Bjarni Pálsson": [None] * 6 + ["07:00-15:00"]})
    project = current()
    result = import_history(project, [("feb.xlsx", w2)])
    anna = next(s.id for s in project.staff if s.name == "Anna Jónsdóttir")
    # Anna's night is a clock time this unit doesn't have yet, Bjarni's too: both reported, none guessed.
    assert result.history_shifts == 0
    assert any("23:59-07:59" in w and "07:00-15:00" in w for w in result.warnings)
    w2 = sheet(W2, {"Anna Jónsdóttir": [None] * 6 + [DAY]})
    result = import_history(project, [("feb.xlsx", w2)])
    assert [(a.staff_id, a.date) for a in result.project.history] == [(anna, W3 - timedelta(days=1))]


def test_unknown_people_unnamed_sheets_and_later_files_are_reported():
    w1 = sheet(W1, {"Anna Jónsdóttir": [DAY] + [None] * 6, "Guðrún Ný": [DAY] + [None] * 6})
    unnamed = sheet(W2, {"x": [DAY] + [None] * 6}, named=False)
    later = sheet(W3 + timedelta(days=7), {"Anna Jónsdóttir": [DAY] + [None] * 6})
    result = import_history(current(), [("jan.xlsx", w1), ("nonames.xlsx", unnamed), ("later.xlsx", later)])
    assert [p.unmatched for p in result.periods] == [["Guðrún Ný"]]
    assert any(w.startswith("nonames.xlsx") for w in result.warnings)
    assert any(w.startswith("later.xlsx") for w in result.warnings)
