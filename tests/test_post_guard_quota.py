"""La postguàrdia és un dia buit: compta com a absència a la quota
setmanal i a la capacitat d'equitat. La capa d'indisponibilitats l'escriu
com a tres files (MATI, TARDA, NIT) i abans només comptaven les files sense
franja, així que qui feia guàrdia rebia la mateixa part que els altres."""

import pandas as pd

from src.domain.planning_rules import PlanningRules
from src.solver.core import _classify_unavailable_days, build_and_solve_demo

WEEK = ["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11"]
UNAV_COLS = ["professional_id", "day", "franja", "presentiality", "reason"]


def _guard_unavailability():
    # Guàrdia de FA dimarts 08 (tarda i nit) i postguàrdia dimecres 09.
    rows = [("FA", "2026-12-08", fr, "", "guardia_day_tarda") for fr in ("TARDA", "NIT")]
    rows += [("FA", "2026-12-09", fr, "", "post_guard_free") for fr in ("MATI", "TARDA", "NIT")]
    return pd.DataFrame(rows, columns=UNAV_COLS)


def test_post_guard_is_a_whole_day_absence():
    absent, guard_days = _classify_unavailable_days(_guard_unavailability(), ["FA", "FB"])
    assert absent == {"FA": {"2026-12-09"}, "FB": set()}
    assert guard_days == {("FA", "2026-12-08")}


def test_a_single_blocked_franja_is_not_an_absence():
    unav = pd.DataFrame([("FA", "2026-12-09", "TARDA", "", "refuerzo_afternoon")],
                        columns=UNAV_COLS)
    absent, _ = _classify_unavailable_days(unav, ["FA"])
    assert absent == {"FA": set()}


def test_whoever_is_on_post_guard_gets_a_smaller_weekly_share(monkeypatch):
    monkeypatch.setenv("PAC3_SOLVER_MAX_SECONDS", "10")
    slots = [(d, fr, f"TIPUS_A_{i}") for d in WEEK for i, fr in ((1, "MATI"), (2, "TARDA"))]
    data = {
        "professionals": pd.DataFrame([{
            "professional_id": p, "name": p, "fallback": 0, "presence_mode": "",
            "non_working_weekdays": "", "no_pres_weekdays": "", "pres_weekdays": "",
        } for p in ("FA", "FB")]),
        "calendar_slots": pd.DataFrame([{
            "day": d, "franja": fr, "slot_id": s, "presentiality": "NO_PRESENCIAL",
            "work_mode": "NORMAL", "position": 1,
        } for d, fr, s in slots]),
        "unavailability": _guard_unavailability(),
        "preassignments": pd.DataFrame(columns=[
            "professional_id", "day", "franja", "slot_id", "presentiality",
            "work_mode", "fixed", "source", "notes"]),
        "eligibility": pd.DataFrame(columns=["professional_id", "slot_id", "allowed"]),
        "day_info": pd.DataFrame({"day": WEEK, "is_working_day": [1] * 5}),
        "planning_rules": PlanningRules(mode="total"),
    }
    _text, rows, _m = build_and_solve_demo(data)
    counts = pd.Series([r[3] for r in rows]).value_counts().to_dict()
    # FA té 4 dies (el de postguàrdia no hi és): 10 × 4/9 → 4; FB, 6.
    assert counts == {"FA": 4, "FB": 6}
