"""HTTP API. Stateless: every request carries the whole Project."""

import base64
import logging
import os
import resource
import secrets
import sys
from datetime import date
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from .history import HistoryImport, import_history
from .holidays import holidays_between
from .periods import next_period
from .models import Agreement, Evaluation, Project, PublicHoliday, RepairRequest, SolveResult, ValidateRequest
from .sample import sample_project
from .solver import build_time_scale, repair, solve
from .spreadsheet import ImportResult, export_roster, import_roster
from .workbook import WorkbookImport, import_workbook
from .validator import evaluate
from .wishes import WishSuggestion, suggest_rules

app = FastAPI(title="Shift Scheduler")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173"], allow_methods=["*"], allow_headers=["*"])

# Hosted copy: one shared password (any user name) via HTTP Basic auth. Unset locally.
APP_PASSWORD = os.environ.get("APP_PASSWORD", "")


def _password_ok(header: str) -> bool:
    scheme, _, encoded = header.partition(" ")
    if scheme.lower() != "basic":
        return False
    try:
        _, _, password = base64.b64decode(encoded).decode().partition(":")
    except ValueError:
        return False
    return secrets.compare_digest(password.encode(), APP_PASSWORD.encode())


@app.middleware("http")
async def require_password(request: Request, call_next):
    if APP_PASSWORD and not _password_ok(request.headers.get("authorization", "")):
        return Response("Lykilorð vantar", status_code=401, headers={"WWW-Authenticate": 'Basic realm="Vaktaplan"'})
    return await call_next(request)


Lang = Literal["en", "is"]

log = logging.getLogger("uvicorn.error")


def _log_solve(what: str, project: Project, roster_size: int, result: SolveResult | None = None) -> None:
    """Counts only, never names or notes. The line before the solve is what is left if it is killed."""
    size = f"staff={len(project.staff)} days={project.period.days} shift_types={len(project.shift_types)} custom_rules={len(project.custom_rules)} roster={roster_size} limit={project.solve_seconds}s"
    if result is None:
        log.warning("%s start %s", what, size)
        return
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024 if sys.platform == "darwin" else 1024)
    errors = sum(v.severity == "error" for v in result.violations)
    log.warning("%s done %s status=%s errors=%d seconds=%s instance_peak_mb=%d", what, size, result.status, errors, result.solve_seconds, peak)


@app.get("/api/sample")
def get_sample(lang: Lang = "en") -> Project:
    return sample_project(lang)


@app.get("/api/holidays")
def get_holidays(start: date, days: int, agreement: Agreement = "sfv") -> list[PublicHoliday]:
    return holidays_between(start, days, agreement)


@app.get("/api/build-time")
def get_build_time() -> dict[str, float]:
    """How long generate and regenerate really run here, so the UI can say so."""
    factor, cap = build_time_scale()
    return {"factor": factor, "max_seconds": cap}


@app.post("/api/solve")
async def post_solve(project: Project, lang: Lang = "en") -> SolveResult:
    # CP-SAT blocks for up to `solve_seconds`; keep the event loop free.
    _log_solve("generate", project, 0)
    result = await run_in_threadpool(solve, project, lang)
    _log_solve("generate", project, 0, result)
    return result


@app.post("/api/repair")
async def post_repair(body: RepairRequest, lang: Lang = "en") -> SolveResult:
    _log_solve(body.mode, body.project, len(body.roster))
    result = await run_in_threadpool(repair, body.project, body.roster, body.today, body.mode, lang)
    _log_solve(body.mode, body.project, len(body.roster), result)
    return result


@app.post("/api/import/roster")
async def post_import_roster(file: UploadFile = File(...), project: str = Form(...)) -> ImportResult:
    content = await file.read()
    try:
        return import_roster(Project.model_validate_json(project), file.filename or "", content)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


@app.post("/api/import/workbook")
async def post_import_workbook(file: UploadFile = File(...), lang: Lang = "is") -> WorkbookImport:
    """A whole unit from a planner's roster workbook: people, shift types, roster and staffing."""
    content = await file.read()
    try:
        return await run_in_threadpool(import_workbook, content, lang)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


@app.post("/api/import/history")
async def post_import_history(files: list[UploadFile] = File(...), project: str = Form(...)) -> HistoryImport:
    """Fairness totals and last week's shifts from the planner's earlier workbooks, matched by name."""
    read = [(f.filename or "", await f.read()) for f in files]
    try:
        current = Project.model_validate_json(project)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return await run_in_threadpool(import_history, current, read)


@app.post("/api/wishes/suggest")
def post_suggest_wishes(project: Project) -> list[WishSuggestion]:
    """Rules suggested from each person's wish note (not yet in the project)."""
    return suggest_rules(project)


@app.post("/api/export/roster.xlsx")
def post_export_roster(body: ValidateRequest) -> Response:
    data = export_roster(body.project, body.roster)
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="vaktaplan.xlsx"'},
    )


@app.post("/api/next-period")
def post_next_period(body: ValidateRequest) -> Project:
    return next_period(body.project, body.roster)


@app.post("/api/validate")
def post_validate(body: ValidateRequest, lang: Lang = "en") -> Evaluation:
    return evaluate(body.project, body.roster, lang)


# Hosted copy: the built UI (scripts/deploy.sh copies frontend/dist here). Mounted last so
# /api routes win. Absent in local dev, where Vite serves the UI.
WEB_DIR = Path(__file__).resolve().parents[1] / "web"
if WEB_DIR.is_dir():
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
