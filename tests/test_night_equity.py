"""Equitat de NITS: abans no n'hi havia. L'equitat del total i la de
presencials no miren la franja i les nits podien anar sempre als mateixos
(amb la v1.13.0, en aquest trimestre: 20/16/17/11, i al març 11 contra 2; el
facultatiu del 60 % en feia més que un de jornada sencera)."""
import pytest

from synthetic_pipeline import make_case, run_case, template_rows

SLOTS = ("TIPUS_A_1", "TIPUS_A_2", "TIPUS_B_1", "TIPUS_C_1", "TIPUS_N_1")
TEMPLATE = template_rows([
    ("MATI", "TIPUS_A_1", "PRESENCIAL"), ("MATI", "TIPUS_A_2", "PRESENCIAL"),
    ("MATI", "TIPUS_B_1", "NO_PRESENCIAL"), ("TARDA", "TIPUS_C_1", "PRESENCIAL"),
    ("NIT", "TIPUS_N_1", "NO_PRESENCIAL"),
])


def _nights(tmp_path_factory, name, profs):
    case = make_case(tmp_path_factory.mktemp(name), {
        "professionals.csv": "".join(profs) + "FZ,Comodi,,,,1,\nNONE,Sin refuerzo,,,,0,\n",
        "slot_catalog.csv": "".join(f"{s},1,0,,0,0,0,A,,,\n" for s in SLOTS),
        "weekday/weekly_slot_templates.csv": TEMPLATE,
        "planning_rules.csv": "".join(f"{i},0,0,none,\n" for i in range(1, 6)),
    }, years=(2026,))
    mp = pytest.MonkeyPatch()
    mp.setenv("PAC3_SOLVER_MAX_SECONDS", "20")
    try:
        sched, _ = run_case(case, 2026, 1, 3)
    finally:
        mp.undo()
    nights = sched[(sched["franja"] == "NIT") & (sched["professional"] != "SENSE_COBRIR")]
    return nights.assign(month=nights["day"].str[5:7])


def test_equal_professionals_share_the_nights(tmp_path_factory):
    nights = _nights(tmp_path_factory, "nits_iguals",
                     [f"{p},{p},,,,0,\n" for p in ("FA", "FB", "FC", "FD")])
    total = nights.groupby("professional").size()
    assert total.max() - total.min() <= 1, total.to_dict()
    by_month = nights.groupby(["month", "professional"]).size().unstack(fill_value=0)
    assert (by_month.max(axis=1) - by_month.min(axis=1)).max() <= 2, by_month.to_dict()


def test_nights_follow_the_working_week(tmp_path_factory):
    # FA no treballa ni dijous ni divendres (60 %).
    nights = _nights(tmp_path_factory, "nits_jornada", [
        "FA,FA,THURSDAY;FRIDAY,,,0,\n", "FB,FB,,,,0,\n", "FC,FC,,,,0,\n", "FD,FD,,,,0,\n",
    ])
    total = nights.groupby("professional").size()
    n = int(total.sum())
    fair = {"FA": n * 0.6 / 3.6, "FB": n / 3.6, "FC": n / 3.6, "FD": n / 3.6}
    for p, share in fair.items():
        assert abs(total.get(p, 0) - share) <= 1.5, (p, total.to_dict(), fair)
