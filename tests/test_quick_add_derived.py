"""Una guàrdia o absència afegida amb l'ajust ràpid ha d'arribar a
data/derived, d'on en llegeixen el PDF i l'Excel la guàrdia, la PG i les
absències (abans no hi sortien fins al Generar següent)."""

from datetime import date
from pathlib import Path

from tests.synthetic_pipeline import _cwd, make_case, run_case, template_rows


def test_quick_guard_and_absence_reach_the_pdf_data(tmp_path, monkeypatch):
    monkeypatch.setenv("PAC3_SOLVER_MAX_SECONDS", "10")
    case = make_case(tmp_path, {
        "professionals.csv": "FA,FA,,,,0,\nFB,FB,,,,0,\nFC,FC,,,,0,\nNONE,Sin refuerzo,,,,0,\n",
        "slot_catalog.csv": "TIPUS_A_1,1,0,,0,0,0,A,,,\n",
        "weekday/weekly_slot_templates.csv": template_rows([
            ("MATI", "TIPUS_A_1", "PRESENCIAL"),
        ]),
    })
    run_case(case, 2026, 3, 3)

    from src.services.calendar_inputs import load_guard_schedule_by_day
    from src.tools.export_monthly_pdfs import load_unavailability_by_day
    from src.ui.quick_add_panels import _append_row, _refresh_operational_layer

    with _cwd(case):
        guards = Path("data/guards/assignments.csv")
        absences = Path("data/absences/assignments.csv")
        _append_row(guards, ["day", "professional_id", "guard_kind", "notes"],
                    {"day": "2026-03-03", "professional_id": "FB",
                     "guard_kind": "guardia", "notes": ""})
        _refresh_operational_layer((date(2026, 3, 3), date(2026, 3, 4)), absences, guards)
        by_day = load_guard_schedule_by_day(2026)
        assert ("FB", "guardia") in [tuple(g) for g in by_day["2026-03-03"]["guards"]]
        assert "FB" in by_day["2026-03-04"]["post"]

        _append_row(absences, ["absence_type", "professional_id", "start_day", "end_day", "notes"],
                    {"absence_type": "vacances", "professional_id": "FC",
                     "start_day": "2026-03-10", "end_day": "2026-03-11", "notes": ""})
        _refresh_operational_layer((date(2026, 3, 10), date(2026, 3, 11)), absences, guards)
        unav = load_unavailability_by_day(2026, 3)
        assert "FC" in unav[date(2026, 3, 10)] and "FC" in unav[date(2026, 3, 11)]
