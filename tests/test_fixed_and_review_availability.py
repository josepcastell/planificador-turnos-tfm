"""Màquina fixa «Tots els dies / Totes les franges» i revisió amb titular
fix: s'han d'aplicar, i el titular no pot sortir on una regla dura ho
impedeix (postguàrdia, torn bloquejat)."""
import pandas as pd

from src.core.data_loader import load_weekday_data
from src.modules.weekday_solver import _granular_fixed_preassignments
from src.services.fixed_machines import save_fixed_machines
from synthetic_pipeline import make_case, run_case, template_rows


def test_fixed_machine_every_day_saved_by_the_editor_is_applied(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    wd = tmp_path / "data" / "weekday"
    wd.mkdir(parents=True)
    # Tal com ho desa l'editor amb «Tots els dies / Totes les franges».
    save_fixed_machines(wd / "fixed_machines.csv", pd.DataFrame([{
        "professional_id": "FC", "slot_id": "TIPUS_B_1", "weekday_name": "", "franja": "",
    }]))
    cal = pd.DataFrame({
        "day": ["2026-12-01", "2026-12-02"], "franja": ["TARDA", "TARDA"],
        "slot_id": ["TIPUS_B_1", "TIPUS_B_1"], "presentiality": ["PRESENCIAL"] * 2,
        "work_mode": ["NORMAL"] * 2, "position": [1, 1],
    })
    cal.to_csv(wd / "calendar_slots.csv", index=False)
    pd.DataFrame({"day": ["2026-12-01", "2026-12-02"], "is_working_day": [1, 1]}).to_csv(
        wd / "day_info.csv", index=False,
    )
    loaded = load_weekday_data("data/weekday", year=2026)
    pre = _granular_fixed_preassignments(cal, loaded["fixed_machines"])
    assert sorted(pre["day"]) == ["2026-12-01", "2026-12-02"]
    assert set(pre["professional_id"]) == {"FC"}


def test_fixed_review_owner_is_not_put_on_post_guard_or_blocked_shift(tmp_path, monkeypatch):
    monkeypatch.setenv("PAC3_SOLVER_MAX_SECONDS", "10")
    case = make_case(tmp_path, {
        "professionals.csv": "FA,FA,,,,0,\nFB,FB,,,,0,\nFC,FC,,,,0,\nFD,FD,,,,0,\nNONE,Sin refuerzo,,,,0,\n",
        "slot_catalog.csv": (
            "TIPUS_A_1,1,0,,0,0,0,A,,,\n"
            "TIPUS_B_1,1,0,,0,0,0,A,,,\n"
            "TIPUS_A_2,1,0,,0,0,0,A,,,\n"
            "REV_A,1,0,,0,1,0,A,,FA,\n"
        ),
        "weekday/weekly_slot_templates.csv": template_rows([
            ("MATI", "TIPUS_A_1", "PRESENCIAL"),
            ("MATI", "TIPUS_B_1", "NO_PRESENCIAL"),
            ("TARDA", "TIPUS_A_2", "PRESENCIAL"),
        ]),
        # Guàrdia de FA dimarts 01/12 → postguàrdia dimecres 02/12.
        "guards/assignments.csv": "2026-12-01,FA,guardia,\n",
        # FA, cap dijous al matí.
        "blocked_shifts.csv": "FA,THURSDAY,,MATI\n",
    })
    sched, _ = run_case(case, 2026, 12, 12)
    fa = sched[sched["professional"] == "FA"]
    assert fa[fa["day"] == "2026-12-02"].empty, "FA treballa el dia de postguàrdia"
    assert fa[(fa["day"] == "2026-12-03") & (fa["franja"] == "MATI")].empty, "FA al matí bloquejat"
    rev = sched[sched["slot_id"] == "REV_A"].set_index("day")["professional"]
    # Els dies que el titular no hi és, la fa un altre elegible (abans
    # quedava SENSE COBRIR amb FB, FC i FD lliures).
    assert rev["2026-12-02"] in {"FB", "FC", "FD"}
    assert rev["2026-12-03"] in {"FB", "FC", "FD"}
    assert rev["2026-12-04"] == "FA"  # la resta de dies, el titular


def test_fixed_review_is_uncovered_only_when_nobody_else_can(tmp_path, monkeypatch):
    monkeypatch.setenv("PAC3_SOLVER_MAX_SECONDS", "10")
    case = make_case(tmp_path, {
        "professionals.csv": "FA,FA,,,,0,\nFB,FB,,,,0,\nFC,FC,,,,0,\nNONE,Sin refuerzo,,,,0,\n",
        "slot_catalog.csv": (
            "TIPUS_A_1,1,0,,0,0,0,A,,,\n"
            "REV_A,1,0,,0,1,0,A,,FA,\n"
        ),
        "weekday/weekly_slot_templates.csv": template_rows([
            ("MATI", "TIPUS_A_1", "PRESENCIAL"),
        ]),
        # Guàrdia de FA dimarts 01/12 → postguàrdia dimecres 02/12.
        "guards/assignments.csv": "2026-12-01,FA,guardia,\n",
        # Ningú més pot fer la revisió.
        "eligibility.csv": "FB,REV_A,0\nFC,REV_A,0\n",
    })
    sched, _ = run_case(case, 2026, 12, 12)
    rev = sched[sched["slot_id"] == "REV_A"].set_index("day")["professional"]
    assert rev["2026-12-02"] == "SENSE_COBRIR"
    assert rev["2026-12-04"] == "FA"
