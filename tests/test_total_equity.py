"""Equitat del TOTAL de feina (auditoria del 17-12-2026), amb la cadena
completa de generació d'un trimestre i dades sintètiques:

  · Abans les peonades no costaven res i quedar per sota de la part justa
    tampoc: el solver podia deixar sempre el mateix facultatiu (el primer
    del CSV, o el de jornada reduïda) per sota mentre els altres feien la
    seva part com a peonades.
  · Els dies no laborables i el mode de presència comptaven com a
    disponibles: la part impossible se l'emportava el comodí amb companys
    lliures.
  · Les revisions s'igualaven en nombre absolut, sense mirar la jornada."""
import pandas as pd
import pytest

from synthetic_pipeline import make_case, run_case, template_rows


def _rules(mode):
    return "".join(f"{i},0,0,{mode},\n" for i in range(1, 6))


def _profs(rows):
    return "".join(rows) + "NONE,Sin refuerzo,,,,0,\n"


def _run(tmp_path_factory, name, files, months=3):
    case = make_case(tmp_path_factory.mktemp(name), files, years=(2026,))
    mp = pytest.MonkeyPatch()
    mp.setenv("PAC3_SOLVER_MAX_SECONDS", "20")
    try:
        sched, _ = run_case(case, 2026, 1, months)
    finally:
        mp.undo()
    return sched[sched["professional"] != "SENSE_COBRIR"]


def _totals(sched):
    return sched.groupby("professional").size()


NP3 = template_rows([("MATI", f"TIPUS_B_{i}", "NO_PRESENCIAL") for i in (1, 2, 3)])
NP3_CAT = "".join(f"TIPUS_B_{i},1,0,,0,0,0,A,,,\n" for i in (1, 2, 3))


@pytest.mark.parametrize("order", [["FA", "FB", "FC", "FD"], ["FD", "FC", "FB", "FA"]])
def test_equal_professionals_share_the_total_whatever_the_csv_order(tmp_path_factory, order):
    # Mode «none»: és la passada BASE de cada «Generar», el calendari actiu.
    sched = _run(tmp_path_factory, "iguals", {
        "professionals.csv": _profs(f"{p},{p},,,,0,\n" for p in order),
        "slot_catalog.csv": NP3_CAT,
        "weekday/weekly_slot_templates.csv": NP3,
        "planning_rules.csv": _rules("none"),
    })
    tot = _totals(sched)
    assert tot.max() - tot.min() <= 2, tot.to_dict()
    assert not (sched["work_mode"] == "PEONADA").any()


def test_reduced_working_week_gets_its_fair_part_of_the_total(tmp_path_factory):
    # FA no treballa els dijous (80%); una activitat NO presencial de tarda
    # de dilluns a dimecres. Abans FA en feia una quarta part del que li
    # tocava i FB i FC la resta com a peonades.
    sched = _run(tmp_path_factory, "jornada80", {
        "professionals.csv": _profs(["FA,FA,THURSDAY,,,0,\n", "FB,FB,,,,0,\n", "FC,FC,,,,0,\n"]),
        "slot_catalog.csv": "TIPUS_B_1,1,0,,0,0,0,A,,,\n",
        "weekday/weekly_slot_templates.csv": template_rows(
            [("TARDA", "TIPUS_B_1", "NO_PRESENCIAL")],
            weekdays=["MONDAY", "TUESDAY", "WEDNESDAY"],
        ),
        "planning_rules.csv": _rules("total"),
    })
    tot = _totals(sched)
    n = int(tot.sum())
    fair = {"FA": n * 0.8 / 2.8, "FB": n / 2.8, "FC": n / 2.8}
    for p, share in fair.items():
        assert abs(tot.get(p, 0) - share) <= 1.5, (tot.to_dict(), fair)


def test_presential_only_professional_does_a_full_share(tmp_path_factory):
    # FA només pot fer presencials (l'única és la del matí): la fa cada dia
    # i FB i FC es reparteixen les no presencials. Abans FA en feia un terç.
    sched = _run(tmp_path_factory, "nomes_pres", {
        "professionals.csv": _profs([
            "FA,FA,,,,0,PRESENCIAL\n", "FB,FB,,,,0,\n", "FC,FC,,,,0,\n",
            "FZ,FZ,,,,1,\n",
        ]),
        "slot_catalog.csv": "TIPUS_A_1,1,0,,0,0,0,A,,,\nTIPUS_B_1,1,0,,0,0,0,A,,,\n"
                            "TIPUS_B_2,1,0,,0,0,0,A,,,\n",
        "weekday/weekly_slot_templates.csv": template_rows([
            ("MATI", "TIPUS_A_1", "PRESENCIAL"),
            ("MATI", "TIPUS_B_2", "NO_PRESENCIAL"),
            ("TARDA", "TIPUS_B_1", "NO_PRESENCIAL"),
        ]),
        "planning_rules.csv": _rules("none"),
    })
    tot = _totals(sched)
    days = sched["day"].nunique()
    assert tot.get("FA", 0) == days
    assert "FZ" not in tot.index   # el comodí, només com a últim recurs
    assert abs(tot["FB"] - tot["FC"]) <= 1


def test_fallback_does_not_cover_a_weekday_others_are_free(tmp_path_factory):
    # TIPUS_A_1 només els dilluns, que FC no treballa: la fan FA i FB, mai
    # el comodí (abans la part «impossible» de FC li anava al comodí).
    sched = _run(tmp_path_factory, "dia_no_laborable", {
        "professionals.csv": _profs([
            "FA,FA,,,,0,\n", "FB,FB,,,,0,\n", "FC,FC,MONDAY,,,0,\n", "FZ,FZ,,,,1,\n",
        ]),
        "slot_catalog.csv": "TIPUS_A_1,1,0,,0,0,0,A,,,\nTIPUS_B_1,1,0,,0,0,0,A,,,\n",
        "weekday/weekly_slot_templates.csv":
            template_rows([("MATI", "TIPUS_A_1", "PRESENCIAL")], weekdays=["MONDAY"])
            + template_rows([("MATI", "TIPUS_B_1", "NO_PRESENCIAL")],
                            weekdays=["TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY"]),
        "planning_rules.csv": _rules("total"),
    })
    a1 = sched[sched["slot_id"] == "TIPUS_A_1"]
    assert set(a1["professional"]) <= {"FA", "FB"}
    per = a1.groupby("professional").size()
    assert abs(per.get("FA", 0) - per.get("FB", 0)) <= 1


def test_reviews_follow_the_working_week_and_absences(tmp_path_factory):
    # FA treballa 3 dies (60%) i FB és de vacances dues setmanes de febrer:
    # les revisions es reparteixen segons la part de cadascú, no a parts
    # iguals (abans 21/23/20).
    sched = _run(tmp_path_factory, "revisions", {
        "professionals.csv": _profs([
            "FA,FA,MONDAY;TUESDAY,,,0,\n", "FB,FB,,,,0,\n", "FC,FC,,,,0,\n",
        ]),
        "slot_catalog.csv": "TIPUS_A_1,1,0,,0,0,0,A,,,\nTIPUS_R_1,1,0,,0,1,0,A,,,\n",
        "weekday/weekly_slot_templates.csv": template_rows([("MATI", "TIPUS_A_1", "PRESENCIAL")]),
        "absences/assignments.csv": "vacances,FB,2026-02-02,2026-02-13,\n",
        "planning_rules.csv": _rules("total"),
    })
    rev = sched[sched["slot_id"] == "TIPUS_R_1"].groupby("professional").size()
    assert rev["FA"] < rev["FB"] < rev["FC"], rev.to_dict()
    assert rev["FC"] - rev["FA"] >= 6, rev.to_dict()


def _tpl_linked(rows):
    """(franja, activitat, presencialitat[, vinculada amb]) de dilluns a divendres."""
    out = ""
    for wd in ("MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY"):
        for r in rows:
            link = r[3] if len(r) > 3 else ""
            out += f"{wd},{r[0]},{r[1]},{r[2]},NORMAL,1,1,0,{link},1,0\n"
    return out


def test_fixed_machine_on_a_linked_activity_keeps_the_owner_share(tmp_path_factory):
    # Màquina fixa de FA «tots els dies» sobre TIPUS_A_1, vinculada amb
    # TIPUS_A_2. Abans FA no podia fer cap altra cosa al matí segons els
    # objectius, en feia 22 de 29 i el comodí cobria la resta.
    sched = _run(tmp_path_factory, "fixa_vinculada", {
        "professionals.csv": _profs([
            "FA,FA,,,,0,\n", "FB,FB,,,,0,\n", "FC,FC,,,,0,\n", "FZ,FZ,,,,1,\n",
        ]),
        "slot_catalog.csv": "".join(
            f"{s},1,0,,0,0,0,A,,,\n"
            for s in ("TIPUS_A_1", "TIPUS_A_2", "TIPUS_B_1", "TIPUS_B_2", "TIPUS_B_3")
        ),
        "weekday/weekly_slot_templates.csv": _tpl_linked([
            ("MATI", "TIPUS_A_1", "NO_PRESENCIAL", "TIPUS_A_2"),
            ("MATI", "TIPUS_A_2", "NO_PRESENCIAL"),
            ("MATI", "TIPUS_B_1", "NO_PRESENCIAL"),
            ("TARDA", "TIPUS_B_2", "NO_PRESENCIAL"),
            ("TARDA", "TIPUS_B_3", "PRESENCIAL"),
        ]),
        "weekday/fixed_machines.csv": "FA,TIPUS_A_1,,\n",
        "planning_rules.csv": _rules("total"),
    }, months=1)
    assert set(sched.loc[sched["slot_id"] == "TIPUS_A_1", "professional"]) == {"FA"}
    units = _totals(sched[sched["slot_id"] != "TIPUS_A_2"])   # el bloc compta 1
    assert "FZ" not in units.index, units.to_dict()
    assert units.max() - units.min() <= 3, units.to_dict()


def test_fixed_review_does_not_take_the_rest_of_the_morning(tmp_path_factory):
    # Màquina fixa de FA sobre la revisió del matí: les revisions no ocupen
    # la franja, així que FA pot fer-hi la seva part. Abans 22 contra 44.
    sched = _run(tmp_path_factory, "revisio_fixa", {
        "professionals.csv": _profs(["FA,FA,,,,0,\n", "FB,FB,,,,0,\n", "FZ,FZ,,,,1,\n"]),
        "slot_catalog.csv": "TIPUS_A_1,1,0,,0,0,0,A,,,\nTIPUS_B_1,1,0,,0,0,0,A,,,\n"
                            "TIPUS_B_2,1,0,,0,0,0,A,,,\nREV_A,1,0,,0,1,0,A,,,\n",
        "weekday/weekly_slot_templates.csv": template_rows([
            ("MATI", "REV_A", "NO_PRESENCIAL"),
            ("TARDA", "TIPUS_A_1", "PRESENCIAL"),
            ("MATI", "TIPUS_B_1", "NO_PRESENCIAL"),
            ("TARDA", "TIPUS_B_2", "NO_PRESENCIAL"),
        ]),
        "weekday/fixed_machines.csv": "FA,REV_A,,\n",
        "planning_rules.csv": _rules("total"),
    }, months=1)
    assert set(sched.loc[sched["slot_id"] == "REV_A", "professional"]) == {"FA"}
    work = _totals(sched[sched["slot_id"] != "REV_A"])
    assert abs(work.get("FA", 0) - work.get("FB", 0)) <= 4, work.to_dict()


def test_custom_table_moves_the_part_a_professional_cannot_do(tmp_path_factory):
    # Mode personalitzat: la taula diu 5 activitats per setmana, 2 de
    # presencials. FA només fa presencial i FB només no presencial: abans
    # FA en feia 2 per setmana i FB 3, i la resta anava a peonades.
    four = template_rows([
        ("MATI", "TIPUS_A_1", "PRESENCIAL"), ("MATI", "TIPUS_B_1", "NO_PRESENCIAL"),
        ("TARDA", "TIPUS_C_1", "PRESENCIAL"), ("TARDA", "TIPUS_D_1", "NO_PRESENCIAL"),
    ])
    sched = _run(tmp_path_factory, "personalitzat", {
        "professionals.csv": _profs([
            "FA,FA,,,,0,PRESENCIAL\n", "FB,FB,,,,0,NO_PRESENCIAL\n",
            "FC,FC,,,,0,\n", "FD,FD,,,,0,\n",
        ]),
        "slot_catalog.csv": "".join(
            f"{s},1,0,,0,0,0,A,,,\n" for s in ("TIPUS_A_1", "TIPUS_B_1", "TIPUS_C_1", "TIPUS_D_1")
        ),
        "weekday/weekly_slot_templates.csv": four,
        "planning_rules.csv": "".join(
            f"{d},{d},{min(d, 2)},personalitzat,\n" for d in range(1, 6)
        ),
    })
    tot = _totals(sched)
    assert tot.max() - tot.min() <= 3, tot.to_dict()
    assert not (sched["work_mode"] == "PEONADA").any()
