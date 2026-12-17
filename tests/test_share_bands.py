"""Les parts del tram 1 són franges (mínim, màxim): el residu de
l'arrodoniment ja no va sempre al primer per ordre alfabètic."""

import pandas as pd
import pytest

from src.solver.objectives_balance import _share_bands
from tests.synthetic_pipeline import make_case, run_case, template_rows


def test_fractional_shares_become_floor_ceil_bands():
    assert _share_bands(5, {"FA": 100, "FB": 100}) == {"FA": (2, 3), "FB": (2, 3)}
    assert _share_bands(6, {"FA": 100, "FB": 100}) == {"FA": (3, 3), "FB": (3, 3)}
    assert _share_bands(3, {"FA": 100, "FB": 50}) == {"FA": (2, 2), "FB": (1, 1)}


def test_limits_move_the_rest_to_the_others_and_the_excess_to_nobody():
    # FA només en pot fer 1: la resta (4) va a FB i FC (2 cadascú).
    assert _share_bands(5, {"FA": 100, "FB": 100, "FC": 100},
                        {"FA": 1, "FB": 5, "FC": 5}) == {
        "FA": (1, 1), "FB": (2, 2), "FC": (2, 2),
    }
    # Més càrrega del que poden fer entre tots: cadascú al seu límit.
    assert _share_bands(9, {"FA": 100, "FB": 100}, {"FA": 2, "FB": 3}) == {
        "FA": (2, 2), "FB": (3, 3),
    }
    # Qui no pot fer res no hi surt.
    assert _share_bands(2, {"FA": 100, "FB": 100}, {"FA": 0, "FB": 4}) == {"FB": (2, 2)}


@pytest.mark.parametrize("profs", [["FA", "FB"], ["FA", "FB", "FC"]])
def test_nobody_gets_the_extra_every_week(tmp_path, monkeypatch, profs):
    # Una activitat cada dia: abans, amb dos, FA en feia 13 i FB 9 al mes;
    # amb tres, FA 4 i els altres 9.
    monkeypatch.setenv("PAC3_SOLVER_MAX_SECONDS", "10")
    case = make_case(tmp_path, {
        "professionals.csv": "".join(f"{p},{p},,,,0,\n" for p in profs)
                             + "NONE,Sin refuerzo,,,,0,\n",
        "slot_catalog.csv": "TIPUS_A_1,1,0,,0,0,0,A,,,\n",
        "weekday/weekly_slot_templates.csv": template_rows([
            ("MATI", "TIPUS_A_1", "PRESENCIAL"),
        ]),
    })
    sched, _out = run_case(case, 2026, 1, 3)
    by_month = sched.assign(m=sched["day"].str[:7]).groupby(["m", "professional"]).size()
    for _m, counts in by_month.groupby(level=0):
        assert counts.max() - counts.min() <= 1
    quarter = sched["professional"].value_counts()
    assert set(quarter.index) == set(profs)
    assert quarter.max() - quarter.min() <= 1
