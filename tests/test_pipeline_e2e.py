"""Cadena COMPLETA de generació d'un trimestre amb dades sintètiques:
calendari base amb festiu → calendari de mòduls → guàrdies i absències →
solver mes a mes. Comprova les regles dures al calendari final, que és el
que veu l'usuari (abans cap test no passava per tota la cadena)."""
import pandas as pd
import pytest
from ortools.sat.python import cp_model

from synthetic_pipeline import make_case, run_case, template_rows

PROFS = ["FA", "FB", "FC", "FD", "FE", "FF"]


@pytest.fixture(scope="module")
def quarter(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    mp.setenv("PAC3_SOLVER_MAX_SECONDS", "20")

    # El solver no pot llegir model.Proto(): deixa marcat un hint buit i, només
    # amb això, CP-SAT pot no trobar cap solució dins del temps del tram 1.
    def _no_proto(self):
        raise AssertionError("el solver no ha de llegir model.Proto()")

    mp.setattr(cp_model.CpModel, "Proto", _no_proto)
    case = make_case(tmp_path_factory.mktemp("trimestre"), {
        "professionals.csv": "".join(f"{p},{p},,,,0,\n" for p in PROFS)
        + "NONE,Sin refuerzo,,,,0,\n",
        "slot_catalog.csv": (
            "TIPUS_A_1,1,0,,0,0,0,A,,,\n"
            "TIPUS_A_2,1,0,,0,0,0,A,,,\n"
            "TIPUS_B_1,1,0,,0,0,0,A,,,\n"
            "TIPUS_C_1,1,0,,0,0,0,A,,,\n"
            "REV_A,1,0,,0,1,0,A,,FA,\n"          # revisió amb titular fix
        ),
        "weekday/weekly_slot_templates.csv": template_rows([
            ("MATI", "TIPUS_A_1", "PRESENCIAL"),
            ("MATI", "TIPUS_A_2", "PRESENCIAL"),
            ("MATI", "TIPUS_B_1", "NO_PRESENCIAL"),
            ("MATI", "REV_A", "NO_PRESENCIAL"),
            ("TARDA", "TIPUS_C_1", "PRESENCIAL"),
        ]),
        "derived/public_holidays_2027.csv": "day,location\n2027-01-01,\n2027-01-06,\n",
        # Guàrdies: FB dimarts 09/02 (postguàrdia 10/02), FA dimarts 02/03.
        "guards/assignments.csv": "2027-02-09,FB,guardia,\n2027-03-02,FA,guardia,\n",
        "absences/assignments.csv": "vacances,FC,2027-01-11,2027-01-22,\n",
        # Desada com l'editor amb «Tots els dies / Totes les franges».
        "weekday/fixed_machines.csv": "FD,TIPUS_B_1,,\n",
        "blocked_shifts.csv": "FE,THURSDAY,,MATI\n",
        "weekday/wheel_slots.csv": "TIPUS_C_1,,FA;FB;FF\n",
        "planning_rules.csv": "".join(f"{i},0,0,none,\n" for i in range(1, 6)),
    }, years=(2027,))
    sched, out = run_case(case, 2027, 1, 3)
    mp.undo()
    sched["date"] = pd.to_datetime(sched["day"])
    return sched, out


def _on(sched, prof, day=None, franja=None):
    rows = sched[sched["professional"] == prof]
    if day is not None:
        rows = rows[rows["day"] == day]
    if franja is not None:
        rows = rows[rows["franja"] == franja]
    return rows


def test_every_working_day_is_planned_and_covered(quarter):
    sched, _ = quarter
    working = pd.bdate_range("2027-01-01", "2027-03-31")
    working = {d.strftime("%Y-%m-%d") for d in working} - {"2027-01-01", "2027-01-06"}
    assert set(sched["day"]) == working  # els festius, sense feina
    assert len(sched) == len(working) * 5
    # Només queda sense cobrir la revisió fixa el dia que el titular és de
    # postguàrdia (en vermell, perquè l'usuari ho vegi): la resta, coberta.
    uncovered = sched[sched["professional"] == "SENSE_COBRIR"]
    assert list(zip(uncovered["day"], uncovered["slot_id"])) == [("2027-03-03", "REV_A")]


def test_absence_post_guard_and_blocked_shift_are_respected(quarter):
    sched, _ = quarter
    fc = _on(sched, "FC")
    assert fc[(fc["day"] >= "2027-01-11") & (fc["day"] <= "2027-01-22")].empty
    assert _on(sched, "FB", "2027-02-10").empty                 # postguàrdia
    assert _on(sched, "FB", "2027-02-09", "TARDA").empty        # tarda de guàrdia
    assert _on(sched, "FA", "2027-03-03").empty
    fe_mornings = _on(sched, "FE", franja="MATI")
    assert not (fe_mornings["date"].dt.weekday == 3).any()       # dijous al matí


def test_fixed_machine_every_day_and_fixed_review(quarter):
    sched, _ = quarter
    b1 = sched[sched["slot_id"] == "TIPUS_B_1"]
    assert set(b1["professional"]) == {"FD"}
    rev = sched[sched["slot_id"] == "REV_A"].set_index("day")["professional"]
    assert rev["2027-03-03"] == "SENSE_COBRIR"                   # postguàrdia del titular
    assert (rev.drop("2027-03-03") == "FA").all()


def test_wheel_members_only(quarter):
    sched, _ = quarter
    assert set(sched.loc[sched["slot_id"] == "TIPUS_C_1", "professional"]) <= {"FA", "FB", "FF"}


def test_nobody_does_two_things_at_once(quarter):
    sched, _ = quarter
    work = sched[sched["slot_id"] != "REV_A"]
    assert not work.duplicated(["day", "franja", "professional"]).any()
    pres = work[work["presentiality"] == "PRESENCIAL"]
    assert not pres.duplicated(["day", "professional"]).any()   # 1 presencial/dia


def test_quarter_equity_does_not_punish_the_january_absence(quarter):
    sched, _ = quarter
    later = sched[(sched["day"] >= "2027-02-01") & (sched["presentiality"] == "PRESENCIAL")]
    counts = later["professional"].value_counts()
    # FC (vacances al gener) no ha de fer molt més que la resta al febrer-març.
    others = counts.drop("FC", errors="ignore")
    assert counts.get("FC", 0) <= others.max() + 2, counts.to_dict()
