"""Casos sintètics per provar la GENERACIÓ sencera: calendari base →
calendari de mòduls → restriccions operatives (guàrdies, absències) →
generate_weekday, amb dades inventades dins d'un directori temporal.

Les proves d'unitat del solver no passen per aquí i per això no veien
errors com la revisió fixa en postguàrdia o la màquina fixa «Tots els dies»
que es perdia en llegir el CSV."""
from __future__ import annotations

import contextlib
import io
import os
from pathlib import Path

import pandas as pd

from src.domain.schemas import CSV_HEADERS

# Capçaleres dels fitxers que la generació llegeix (les de CSV_HEADERS i
# les que no hi són).
_EXTRA_HEADERS = {
    "data/reductions/assignments.csv": "professional_id,start_day,end_day,reduction_pct,notes\n",
    "data/metrics/targets.csv": "calendari,professional_id,target_tc,target_rm,max_peonada_days\n",
    "data/metrics/machine_targets.csv": "professional_id,slot_id,target_count\n",
}
_FILES = [
    "data/professionals.csv", "data/eligibility.csv", "data/blocked_shifts.csv",
    "data/slot_catalog.csv", "data/weekday/weekly_slot_templates.csv",
    "data/weekday/wheel_slots.csv", "data/weekday/fixed_machines.csv",
    "data/weekday/preassignments.csv", "data/weekday/unavailability.csv",
    "data/planning_rules.csv", "data/comite/assignments.csv",
    "data/guards/assignments.csv", "data/absences/assignments.csv",
]

WEEKDAYS = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY"]


def template_rows(rows: list[tuple[str, str, str]], weekdays=WEEKDAYS) -> str:
    """Files de weekly_slot_templates: (franja, slot, presencialitat) cada dia."""
    return "".join(
        f"{wd},{fr},{slot},{pres},NORMAL,1,1,0,,1,0\n"
        for wd in weekdays for fr, slot, pres in rows
    )


def make_case(root: Path, files: dict[str, str], years=(2026,)) -> Path:
    """Crea el cas a `root`. `files`: {ruta relativa a data/: files SENSE
    capçalera} per als CSV coneguts, o contingut sencer per a la resta."""
    data = root / "data"
    for rel in _FILES:
        header = CSV_HEADERS.get(rel) or ""
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(header + files.get(rel.removeprefix("data/"), ""), encoding="utf-8")
    for rel, header in _EXTRA_HEADERS.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(header, encoding="utf-8")
    for rel, content in files.items():
        if f"data/{rel}" not in _FILES:
            p = data / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
    for y in years:
        hp = data / "derived" / f"public_holidays_{y}.csv"
        hp.parent.mkdir(parents=True, exist_ok=True)
        if not hp.exists():
            hp.write_text("day,location\n", encoding="utf-8")
        ov = data / f"base_calendar_overrides_{y}.csv"
        if not ov.exists():
            ov.write_text(CSV_HEADERS["data/base_calendar_overrides_{year}.csv"], encoding="utf-8")
    return root


@contextlib.contextmanager
def _cwd(path: Path):
    old = os.getcwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(old)


def _prepare(year: int) -> None:
    from src.tools.generate_module_calendars import generate_module_calendars
    from src.tools.prepare_base_calendar import prepare_base_calendar
    from src.tools.prepare_operational_constraints import prepare_operational_constraints
    prepare_base_calendar(
        f"data/derived/public_holidays_{year}.csv", year,
        f"data/base_calendar_overrides_{year}.csv",
        f"data/base_calendar_{year}.csv", "data/weekday/day_info.csv",
    )
    generate_module_calendars(
        f"data/base_calendar_{year}.csv", year,
        "data/weekday/day_info.csv", "data/weekday/calendar_slots.csv",
    )
    prepare_operational_constraints(
        f"data/base_calendar_{year}.csv",
        "data/guards/assignments.csv", "data/absences/assignments.csv",
        "data/weekday/unavailability.csv", "data/weekday/preassignments.csv",
        "data/derived",
    )


def run_case(case: Path, year: int, start_month: int, end_month: int) -> tuple[pd.DataFrame, str]:
    """Pipeline + generació al directori del cas. Retorna (calendari, sortida)."""
    from src.tools.generate_planning_part import generate_weekday
    buf = io.StringIO()
    with _cwd(case):
        with contextlib.redirect_stdout(buf):
            _prepare(year)
            generate_weekday(year, start_month, end_month)
        sched = pd.read_csv("outputs/schedule_weekday.csv", dtype=str, keep_default_na=False)
    return sched, buf.getvalue()
