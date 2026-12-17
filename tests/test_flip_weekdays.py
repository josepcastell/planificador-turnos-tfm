"""Un flip (NP comptada com a presencial, o al revés) no pot esquivar els
dies que el facultatiu té marcats: els només no presencials, els només
presencials i el matí de guàrdia (teletreball). Abans la penalització
mirava la presencialitat del calendari i no la final, i el flip sortia
gratis."""

import pandas as pd

from src.domain.planning_rules import PlanningRules
from src.solver.core import build_and_solve_demo

WEEK = ["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11"]
COLS = ["day", "franja", "slot_id", "professional", "presentiality",
        "work_mode", "is_flipped"]


def _solve(slots, target_pres, **extra):
    data = {
        "professionals": pd.DataFrame([{
            "professional_id": p, "name": p, "fallback": 0, "presence_mode": "",
            "non_working_weekdays": "", "no_pres_weekdays": "", "pres_weekdays": "",
        } for p in ("FA", "FB")]),
        "calendar_slots": pd.DataFrame([{
            "day": d, "franja": "MATI", "slot_id": s, "presentiality": pres,
            "work_mode": "NORMAL", "position": 1,
        } for d, s, pres in slots]),
        "unavailability": pd.DataFrame(columns=[
            "professional_id", "day", "franja", "presentiality", "reason"]),
        "preassignments": pd.DataFrame(columns=[
            "professional_id", "day", "franja", "slot_id", "presentiality",
            "work_mode", "fixed", "source", "notes"]),
        "eligibility": pd.DataFrame(columns=["professional_id", "slot_id", "allowed"]),
        "day_info": pd.DataFrame({"day": WEEK, "is_working_day": [1] * 5}),
        "planning_rules": PlanningRules(
            target_machines={n: n for n in range(1, 6)},
            target_presential={n: target_pres * n // 5 for n in range(1, 6)},
            mode="personalitzat",
        ),
    }
    data.update(extra)
    _text, rows, _m = build_and_solve_demo(data)
    return pd.DataFrame(rows, columns=COLS)


def test_no_np_counted_as_presential_on_a_telework_day(monkeypatch):
    monkeypatch.setenv("PAC3_SOLVER_MAX_SECONDS", "10")
    slots = [(d, s, p) for d in WEEK
             for s, p in (("TIPUS_A_1", "PRESENCIAL"), ("TIPUS_B_1", "NO_PRESENCIAL"))]
    sched = _solve(slots, 5, no_pres_weekday_map={"FA": {"2026-12-07"}})
    fa_monday = sched[(sched["professional"] == "FA") & (sched["day"] == "2026-12-07")]
    assert (fa_monday["presentiality"] == "NO_PRESENCIAL").all()


def test_no_presential_counted_as_remote_on_a_presential_only_day(monkeypatch):
    monkeypatch.setenv("PAC3_SOLVER_MAX_SECONDS", "10")
    slots = [(d, s, "PRESENCIAL") for d in WEEK for s in ("TIPUS_A_1", "TIPUS_A_2")]
    sched = _solve(slots, 0, pres_weekday_map={"FA": {"2026-12-08"}})
    fa_tuesday = sched[(sched["professional"] == "FA") & (sched["day"] == "2026-12-08")]
    assert not fa_tuesday.empty
    assert (fa_tuesday["presentiality"] == "PRESENCIAL").all()
