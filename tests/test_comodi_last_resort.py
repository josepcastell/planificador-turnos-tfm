"""El comodí (fallback) és l'últim recurs: només fa la feina que cap
facultatiu habitual pot fer sense doble feina, o la que sobra quan tots ja
han fet la seva part. Dos forats que hi havia:

1) Els targets automàtics repartien la càrrega sense mirar qui pot fer
   cada activitat. La part d'un exclòs (allowed=0) passava a ser «excés»
   dels altres i se l'emportava el comodí, encara que un company tingués
   la franja lliure.
2) El comodí entrava a l'equitat de revisions i les revisions no li
   costaven res: en rebia amb els habituals lliures."""

import pandas as pd

from src.domain.planning_rules import PlanningRules
from src.solver.core import build_and_solve_demo
from src.solver.objectives_balance import _apportion_capped
from src.solver.objectives_targets import _day_unit_limit, make_can_do

WEEK = ["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11"]
COLS = ["day", "franja", "slot_id", "professional", "presentiality",
        "work_mode", "is_flipped"]


def _data(profs, slots, elig=(), **extra):
    days = sorted({s[0] for s in slots})
    d = {
        "professionals": pd.DataFrame([{
            "professional_id": p, "name": p, "fallback": int(p == "FZ"),
            "presence_mode": "", "non_working_weekdays": "",
            "no_pres_weekdays": "", "pres_weekdays": "",
        } for p in profs]),
        "calendar_slots": pd.DataFrame([{
            "day": day, "franja": fr, "slot_id": sid, "presentiality": pres,
            "work_mode": "NORMAL", "position": 1,
        } for day, fr, sid, pres in slots]),
        "unavailability": pd.DataFrame(columns=[
            "professional_id", "day", "franja", "presentiality", "reason"]),
        "preassignments": pd.DataFrame(columns=[
            "professional_id", "day", "franja", "slot_id", "presentiality",
            "work_mode", "fixed", "source", "notes"]),
        "eligibility": pd.DataFrame(
            list(elig), columns=["professional_id", "slot_id", "allowed"]),
        "day_info": pd.DataFrame({"day": days, "is_working_day": [1] * len(days)}),
    }
    d.update(extra)
    return d


def _solve(data):
    _text, rows, _m = build_and_solve_demo(data)
    return pd.DataFrame(rows, columns=COLS)


def test_an_excluded_colleagues_share_goes_to_the_free_regular(monkeypatch):
    monkeypatch.setenv("PAC3_SOLVER_MAX_SECONDS", "10")
    slots = []
    for d in WEEK:
        slots += [(d, "MATI", "TIPUS_B_1", "NO_PRESENCIAL"),
                  (d, "TARDA", "TIPUS_B_2", "NO_PRESENCIAL")]
    elig = [("FB", s, 0) for s in ("TIPUS_B_1", "TIPUS_B_2")]
    sched = _solve(_data(["FA", "FB", "FZ"], slots, elig,
                         planning_rules=PlanningRules(mode="total")))
    # FA pot fer matí i tarda sense doble feina: el comodí no hi entra.
    assert sched["professional"].value_counts().to_dict() == {"FA": 10}


def test_the_comodi_gets_no_reviews_while_regulars_are_free(monkeypatch):
    monkeypatch.setenv("PAC3_SOLVER_MAX_SECONDS", "10")
    slots = []
    for d in WEEK:
        slots += [(d, "MATI", "TIPUS_A_1", "PRESENCIAL"),
                  (d, "MATI", "REV_A", "NO_PRESENCIAL")]
    sched = _solve(_data(["FA", "FB", "FC", "FZ"], slots,
                         review_slots={"REV_A"},
                         planning_rules=PlanningRules(mode="total")))
    reviews = sched[sched["slot_id"] == "REV_A"]
    assert len(reviews) == len(WEEK)
    assert "FZ" not in set(reviews["professional"])


def test_the_comodi_still_takes_what_nobody_else_can_do(monkeypatch):
    monkeypatch.setenv("PAC3_SOLVER_MAX_SECONDS", "10")
    slots = [(d, "MATI", "TIPUS_B_1", "NO_PRESENCIAL") for d in WEEK]
    elig = [(p, "TIPUS_B_1", 0) for p in ("FA", "FB")]
    sched = _solve(_data(["FA", "FB", "FZ"], slots, elig,
                         planning_rules=PlanningRules(mode="total")))
    assert sched["professional"].value_counts().to_dict() == {"FZ": 5}


class TestCappedShares:
    def test_a_share_nobody_can_take_goes_to_the_others(self):
        out = _apportion_capped(10, {"FA": 100, "FB": 100}, {"FA": 10, "FB": 0})
        assert out == {"FA": 10}

    def test_shares_stay_proportional_below_the_limits(self):
        out = _apportion_capped(6, {"FA": 100, "FB": 50}, {"FA": 9, "FB": 9})
        assert out == {"FA": 4, "FB": 2}

    def test_what_exceeds_every_limit_is_left_for_the_comodi(self):
        out = _apportion_capped(10, {"FA": 100, "FB": 100}, {"FA": 3, "FB": 2})
        assert out == {"FA": 3, "FB": 2}

    def test_day_limit_counts_franjas_and_one_daytime_presential(self):
        def sk(fr, sid, pres):
            return ("2026-12-07", fr, sid, pres, "NORMAL", 1)
        mati_p, tarda_p = sk("MATI", "A", "PRESENCIAL"), sk("TARDA", "B", "PRESENCIAL")
        mati_np, nit = sk("MATI", "C", "NO_PRESENCIAL"), sk("NIT", "D", "NO_PRESENCIAL")
        spec = ([], [mati_p, tarda_p, mati_np, nit], [mati_p, tarda_p], [])
        # Matí NP + tarda PRES + nit = 3.
        assert _day_unit_limit("total", spec, "FA") == 3
        # Exclòs de C (l'única NP del matí): només una presencial diürna + nit.
        can_do = make_can_do(pd.DataFrame(
            [("FA", "C", 0)], columns=["professional_id", "slot_id", "allowed"]))
        assert _day_unit_limit("total", spec, "FA", can_do) == 2
        assert _day_unit_limit("presencial", spec, "FA") == 1

    def test_wheel_members_and_fixed_machines_limit_what_one_can_do(self):
        def sk(fr, sid, pres):
            return ("2026-12-07", fr, sid, pres, "NORMAL", 1)
        fixed = pd.DataFrame([{
            "professional_id": "FD", "day": "2026-12-07", "franja": "MATI",
            "slot_id": "TIPUS_B_1", "fixed": 1,
        }])
        can_do = make_can_do(
            wheel_members={("2026-12-07", "TIPUS_C_1"): {"FA", "FB"}},
            fixed_preassignments=fixed,
        )
        # FD té la màquina fixa al matí: només pot fer aquella.
        assert can_do("FD", sk("MATI", "TIPUS_B_1", "NO_PRESENCIAL"))
        assert not can_do("FD", sk("MATI", "TIPUS_A_1", "PRESENCIAL"))
        # La tarda és d'una roda on FD no hi és.
        assert not can_do("FD", sk("TARDA", "TIPUS_C_1", "PRESENCIAL"))
        assert can_do("FA", sk("TARDA", "TIPUS_C_1", "PRESENCIAL"))
        spec = ([], [sk("MATI", "TIPUS_A_1", "PRESENCIAL"),
                     sk("TARDA", "TIPUS_C_1", "PRESENCIAL")],
                [sk("MATI", "TIPUS_A_1", "PRESENCIAL"),
                 sk("TARDA", "TIPUS_C_1", "PRESENCIAL")], [])
        assert _day_unit_limit("presencial", spec, "FD", can_do) == 0
        assert _day_unit_limit("presencial", spec, "FA", can_do) == 1
