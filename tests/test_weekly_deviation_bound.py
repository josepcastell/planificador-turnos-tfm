"""Els totals de desviació setmanal tenien una cota fixa (10 per
facultatiu i setmana). Amb molta feina per a poca gent la desviació real la
superava, el model sortia INFEASIBLE i no hi havia calendari (el missatge
culpava la cobertura). Ara la cota surt de la càrrega real."""

import pandas as pd

from src.domain.planning_rules import PlanningRules
from src.solver.core import build_and_solve_demo

WEEK = ["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11"]


def test_a_heavy_week_still_gets_a_calendar(monkeypatch):
    monkeypatch.setenv("PAC3_SOLVER_MAX_SECONDS", "10")
    slots = [(d, fr, f"TIPUS_{fr}_{i}") for d in WEEK
             for fr in ("MATI", "TARDA") for i in range(1, 6)]
    data = {
        "professionals": pd.DataFrame([
            {"professional_id": "FA", "name": "FA", "fallback": 0, "presence_mode": ""},
            {"professional_id": "FB", "name": "FB", "fallback": 0,
             "presence_mode": "NO_PRESENCIAL"},
        ]),
        "calendar_slots": pd.DataFrame([{
            "day": d, "franja": fr, "slot_id": s, "presentiality": "PRESENCIAL",
            "work_mode": "NORMAL", "position": 1,
        } for d, fr, s in slots]),
        "unavailability": pd.DataFrame(columns=[
            "professional_id", "day", "franja", "presentiality", "reason"]),
        "preassignments": pd.DataFrame(columns=[
            "professional_id", "day", "franja", "slot_id", "presentiality",
            "work_mode", "fixed", "source", "notes"]),
        "eligibility": pd.DataFrame(columns=["professional_id", "slot_id", "allowed"]),
        "day_info": pd.DataFrame({"day": WEEK, "is_working_day": [1] * 5}),
        "planning_rules": PlanningRules(mode="total"),
    }
    text, rows, _m = build_and_solve_demo(data)
    assert "infactible" not in text.lower()
    assert len(rows) == len(slots)
