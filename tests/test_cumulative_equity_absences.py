"""Equitat acumulada entre mesos (p. ex. un trimestre): les vacances d'un
mes no s'han de «recuperar» el mes següent. Dins d'un mes les absències ja
rebaixen la quota; entre mesos s'ha de fer igual."""
from synthetic_pipeline import make_case, run_case, template_rows


def test_january_holidays_are_not_caught_up_in_february(tmp_path, monkeypatch):
    monkeypatch.setenv("PAC3_SOLVER_MAX_SECONDS", "20")
    case = make_case(tmp_path, {
        "professionals.csv": "FA,FA,,,,0,\nFB,FB,,,,0,\nFC,FC,,,,0,\nFD,FD,,,,0,\nNONE,Sin refuerzo,,,,0,\n",
        "slot_catalog.csv": "".join(
            f"{s},1,0,,0,0,0,A,,,\n" for s in ("TIPUS_A_1", "TIPUS_A_2", "TIPUS_B_1", "TIPUS_B_2")
        ),
        "weekday/weekly_slot_templates.csv": template_rows([
            ("MATI", "TIPUS_A_1", "PRESENCIAL"), ("MATI", "TIPUS_A_2", "PRESENCIAL"),
            ("MATI", "TIPUS_B_1", "NO_PRESENCIAL"), ("MATI", "TIPUS_B_2", "NO_PRESENCIAL"),
        ]),
        "planning_rules.csv": "".join(f"{i},0,0,none,\n" for i in range(1, 6)),
        # FA, de vacances gairebé tot el gener.
        "absences/assignments.csv": "vacances,FA,2027-01-04,2027-01-29,\n",
    }, years=(2027,))
    sched, _ = run_case(case, 2027, 1, 2)
    feb = sched[sched["day"].str.startswith("2027-02") & (sched["presentiality"] == "PRESENCIAL")]
    counts = feb["professional"].value_counts().to_dict()
    # Febrer: 20 dies × 2 presencials = 40, entre 4 → uns 10 cadascun.
    # Abans FA en feia 20 (tots els dies) per «compensar» el gener.
    assert max(counts.values()) - min(counts.get(p, 0) for p in ("FA", "FB", "FC", "FD")) <= 2, counts
