"""La roda continua d'un any a l'altre: el primer torn de l'any és del
següent de qui va fer l'última ocurrència de l'any anterior (abans cada
1 de gener tornava a començar pel primer i algú repetia)."""

import shutil

import pandas as pd

from src.services.wheel_assignments import expand_wheel_preassignments, save_wheel
from tests.synthetic_pipeline import _cwd, _prepare, make_case, template_rows

JAN_MONDAYS = ["2026-01-05", "2026-01-12", "2026-01-19", "2026-01-26"]
PROFS = pd.DataFrame({"professional_id": ["P1", "P2", "P3"], "fallback": [0, 0, 0]})


def _cal(days, slot="RODA_X"):
    return pd.DataFrame([
        {"day": d, "franja": "MATI", "slot_id": slot,
         "presentiality": "PRESENCIAL", "work_mode": "NORMAL"}
        for d in days
    ])


def _previous(rows):
    return pd.DataFrame(rows, columns=["day", "slot_id", "professional"])


def _turns(tmp_path, monkeypatch, cal, previous, wheel_rows):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data" / "weekday").mkdir(parents=True)
    save_wheel(pd.DataFrame(wheel_rows))
    cal.to_csv("data/weekday/calendar_slots.csv", index=False)
    rows = expand_wheel_preassignments(cal, PROFS, previous_schedule=previous)
    return {r["day"]: r["professional_id"] for _, r in rows.iterrows()}


def test_the_wheel_continues_after_whoever_did_the_last_one(tmp_path, monkeypatch):
    previous = _previous([
        ("2025-12-22", "RODA_X", "P3"),
        ("2025-12-29", "RODA_X", "P1"),
    ])
    got = _turns(tmp_path, monkeypatch, _cal(JAN_MONDAYS), previous,
                 [{"slot_id": "RODA_X", "professionals": "P1;P2;P3"}])
    assert [got[d] for d in JAN_MONDAYS] == ["P2", "P3", "P1", "P2"]


def test_without_the_previous_year_it_starts_with_the_first(tmp_path, monkeypatch):
    got = _turns(tmp_path, monkeypatch, _cal(JAN_MONDAYS), None,
                 [{"slot_id": "RODA_X", "professionals": "P1;P2;P3"}])
    assert [got[d] for d in JAN_MONDAYS] == ["P1", "P2", "P3", "P1"]


def test_a_last_day_done_by_someone_outside_looks_further_back(tmp_path, monkeypatch):
    # El 29/12 la va fer algú de fora (canvi a mà) o va quedar sense cobrir:
    # mana l'última feta per un integrant (P2 el 22/12).
    previous = _previous([
        ("2025-12-22", "RODA_X", "P2"),
        ("2025-12-29", "RODA_X", "SENSE_COBRIR"),
        ("2025-12-29", "ALTRA", "P1"),
    ])
    got = _turns(tmp_path, monkeypatch, _cal(JAN_MONDAYS), previous,
                 [{"slot_id": "RODA_X", "professionals": "P1;P2;P3"}])
    assert got[JAN_MONDAYS[0]] == "P3"


def test_a_weekday_wheel_continues_from_its_own_weekday(tmp_path, monkeypatch):
    # Dimecres: roda genèrica P1;P2. Dijous: roda pròpia P1;P2;P3.
    previous = _previous([
        ("2025-12-24", "MX", "P1"),   # dimecres
        ("2025-12-25", "MX", "P2"),   # dijous
        ("2025-12-31", "MX", "P2"),   # dimecres
    ])
    days = ["2026-01-07", "2026-01-08", "2026-01-14", "2026-01-15"]
    got = _turns(tmp_path, monkeypatch, _cal(days, "MX"), previous, [
        {"slot_id": "MX", "weekday_name": "", "professionals": "P1;P2"},
        {"slot_id": "MX", "weekday_name": "THURSDAY", "professionals": "P1;P2;P3"},
    ])
    assert got["2026-01-07"] == "P1" and got["2026-01-14"] == "P2"
    assert got["2026-01-08"] == "P3" and got["2026-01-15"] == "P1"


def test_generating_january_continues_from_december(tmp_path, monkeypatch):
    monkeypatch.setenv("PAC3_SOLVER_MAX_SECONDS", "10")
    from src.tools.generate_planning_part import generate_weekday
    case = make_case(tmp_path / "cas", {
        "professionals.csv": "FA,FA,,,,0,\nFB,FB,,,,0,\nNONE,Sin refuerzo,,,,0,\n",
        "slot_catalog.csv": "TIPUS_A_1,1,0,,0,0,0,A,,,\n",
        "weekday/weekly_slot_templates.csv": template_rows([
            ("MATI", "TIPUS_A_1", "PRESENCIAL"),
        ]),
        "weekday/wheel_slots.csv": "TIPUS_A_1,,FA;FB\n",
    }, years=(2026, 2027))
    previous = tmp_path / "schedule_weekday_2026.csv"
    with _cwd(case):
        _prepare(2026)
        generate_weekday(2026, 12, 12)
        shutil.copyfile("outputs/schedule_weekday.csv", previous)
        _prepare(2027)
        generate_weekday(2027, 1, 1, previous_year_schedule=str(previous))
        sched = pd.read_csv("outputs/schedule_weekday.csv", dtype=str)
    by_day = dict(zip(sched["day"], sched["professional"]))
    last_dec = by_day["2026-12-31"]
    other = {"FA": "FB", "FB": "FA"}[last_dec]
    # Divendres 1, dilluns 4, dimarts 5: continua l'alternança.
    assert [by_day[d] for d in ("2027-01-01", "2027-01-04", "2027-01-05")] == [
        other, last_dec, other,
    ]
