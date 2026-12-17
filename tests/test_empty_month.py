"""Un mes sense cap activitat (tot festiu, o franges buides) és un mes buit
vàlid: abans avortava tot el trimestre i no s'escrivia cap mes."""

import pandas as pd

from tests.synthetic_pipeline import make_case, run_case, template_rows


def test_an_all_holiday_month_does_not_abort_the_others(tmp_path, monkeypatch):
    monkeypatch.setenv("PAC3_SOLVER_MAX_SECONDS", "10")
    december = pd.bdate_range("2026-12-01", "2026-12-31").strftime("%Y-%m-%d")
    overrides = "day,is_ics_holiday,is_extra_holiday,force_working_day,day_type,notes\n"
    overrides += "".join(f"{d},0,1,0,,\n" for d in december)
    case = make_case(tmp_path, {
        "professionals.csv": "FA,FA,,,,0,\nFB,FB,,,,0,\nNONE,Sin refuerzo,,,,0,\n",
        "slot_catalog.csv": "TIPUS_A_1,1,0,,0,0,0,A,,,\n",
        "weekday/weekly_slot_templates.csv": template_rows([
            ("MATI", "TIPUS_A_1", "PRESENCIAL"),
        ]),
        "base_calendar_overrides_2026.csv": overrides,
    })
    sched, out = run_case(case, 2026, 11, 12)
    assert set(sched["day"].str[:7]) == {"2026-11"}
    assert "MES_SENSE_ACTIVITATS\t2026-12" in out
