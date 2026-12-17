"""Substitut determinista dels Ajustos ràpids (sense solver): cada
casella alliberada per una absència/guàrdia passa al candidat vàlid amb
menys càrrega mensual proporcional a la jornada; la guàrdia cobreix
també la postguàrdia."""

from datetime import date, timedelta

import pandas as pd
import pytest

from src.domain.constants import UNCOVERED_PROFESSIONAL
from src.ui.quick_add_panels import _cover_professional_cells


def _sched(rows):
    return pd.DataFrame(
        rows,
        columns=["day", "franja", "slot_id", "professional",
                 "presentiality", "work_mode"],
    )


def _row(day, franja, slot, prof, pres="PRESENCIAL"):
    return {"day": day, "franja": franja, "slot_id": slot,
            "professional": prof, "presentiality": pres,
            "work_mode": "NORMAL"}


@pytest.fixture
def paths(tmp_path, monkeypatch):
    """Fitxers de dades buits en un directori temporal (chdir-hi perquè
    eligibility/reductions es llegeixen de rutes relatives)."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data" / "reductions").mkdir(parents=True)
    absences = tmp_path / "absences.csv"
    guards = tmp_path / "guards.csv"
    professionals = tmp_path / "professionals.csv"
    pd.DataFrame(
        [{"professional_id": p, "name": "", "non_working_weekdays": "",
          "presence_mode": "", "fallback": 0}
         for p in ("P1", "P2", "P3")]
    ).to_csv(professionals, index=False)
    return absences, guards, professionals


class TestCoverCells:
    def test_least_loaded_candidate_takes_the_cell(self, paths):
        absences, guards, professionals = paths
        # P2 té 2 caselles al mes, P3 només 1 → el substitut ha de ser P3.
        df = _sched([
            _row("2026-01-05", "MATI", "A", "P1"),
            _row("2026-01-06", "MATI", "A", "P2"),
            _row("2026-01-07", "MATI", "A", "P2"),
            _row("2026-01-08", "MATI", "A", "P3"),
        ])
        mask = (df["day"] == "2026-01-05") & (df["professional"] == "P1")
        covered, holes, detail = _cover_professional_cells(
            df, mask, "P1", ["P1", "P2", "P3"],
            absences, guards, professionals,
        )
        assert (covered, holes) == (1, 0)
        assert df.at[0, "professional"] == "P3"
        assert "P3" in detail

    def test_capacity_proportional_choice(self, paths):
        absences, guards, professionals = paths
        # P2 amb 1 casella però jornada del 40% (no treballa dimecres,
        # dijous ni divendres: càrrega 2.5); P3 amb 1 casella a jornada
        # plena (càrrega 1.0) → tria P3. La jornada surt dels dies no
        # laborables, com al solver.
        df_p = pd.read_csv(professionals, keep_default_na=False)
        df_p.loc[df_p["professional_id"] == "P2", "non_working_weekdays"] = "WEDNESDAY;THURSDAY;FRIDAY"
        df_p.to_csv(professionals, index=False)
        df = _sched([
            _row("2026-01-05", "MATI", "A", "P1"),
            _row("2026-01-06", "MATI", "A", "P2"),
            _row("2026-01-07", "MATI", "A", "P3"),
        ])
        mask = (df["day"] == "2026-01-05") & (df["professional"] == "P1")
        _cover_professional_cells(
            df, mask, "P1", ["P1", "P2", "P3"], absences, guards, professionals,
        )
        assert df.at[0, "professional"] == "P3"

    def test_legacy_reductions_file_is_ignored(self, paths):
        absences, guards, professionals = paths
        # Fitxer antic de reduccions que el solver no fa servir: no ha de
        # canviar el substitut (abans P2 hi quedava a mitja jornada).
        pd.DataFrame([{
            "professional_id": "P2", "start_day": "2026-01-01",
            "end_day": "2026-12-31", "reduction_pct": 90, "notes": "",
        }]).to_csv("data/reductions/assignments.csv", index=False)
        df = _sched([
            _row("2026-01-05", "MATI", "A", "P1"),
            _row("2026-01-06", "MATI", "A", "P3"),
            _row("2026-01-07", "MATI", "A", "P3"),
        ])
        mask = (df["day"] == "2026-01-05") & (df["professional"] == "P1")
        _cover_professional_cells(
            df, mask, "P1", ["P1", "P2", "P3"], absences, guards, professionals,
        )
        assert df.at[0, "professional"] == "P2"

    def test_busy_same_franja_is_excluded(self, paths):
        absences, guards, professionals = paths
        # P3 (menys càrrega) ja té màquina aquella franja → ha d'anar a P2.
        df = _sched([
            _row("2026-01-05", "MATI", "A", "P1"),
            _row("2026-01-05", "MATI", "B", "P3"),
            _row("2026-01-06", "MATI", "A", "P2"),
            _row("2026-01-06", "TARDA", "A", "P2"),
        ])
        mask = (df["day"] == "2026-01-05") & (df["professional"] == "P1")
        _cover_professional_cells(
            df, mask, "P1", ["P1", "P2", "P3"], absences, guards, professionals,
        )
        assert df.at[0, "professional"] == "P2"

    def test_guard_frees_and_covers_postguard_day(self, paths):
        absences, guards, professionals = paths
        # Guàrdia de P1 el dilluns 5: tarda/nit del 5 + TOT el dimarts 6
        # (postguàrdia) han de quedar coberts per P2.
        g_day = date(2026, 1, 5)
        pd.DataFrame([{
            "day": g_day.isoformat(), "professional_id": "P1",
            "guard_kind": "guardia", "notes": "",
        }]).to_csv(guards, index=False)
        df = _sched([
            _row("2026-01-05", "MATI", "A", "P1"),
            _row("2026-01-05", "TARDA", "A", "P1"),
            _row("2026-01-06", "MATI", "A", "P1"),
            _row("2026-01-06", "TARDA", "B", "P1"),
        ])
        post = (g_day + timedelta(days=1)).isoformat()
        frU = df["franja"].str.upper()
        mask = (df["professional"] == "P1") & (
            ((df["day"] == g_day.isoformat()) & frU.isin({"TARDA", "NIT"}))
            | (df["day"] == post)
        )
        covered, holes, _ = _cover_professional_cells(
            df, mask, "P1", ["P1", "P2"], absences, guards, professionals,
        )
        # 3 caselles: tarda del 5 + matí i tarda del 6. El matí del 5 queda.
        assert (covered, holes) == (3, 0)
        assert df.at[0, "professional"] == "P1"
        assert set(df.loc[1:, "professional"]) == {"P2"}

    def test_guard_rows_in_schedule_are_never_reassigned(self, paths):
        # La fila GD del calendari NO se substitueix (les dades de guàrdies
        # seguirien dient P1 i la capçalera del PDF divergiria).
        absences, guards, professionals = paths
        df = _sched([
            _row("2026-01-05", "MATI", "A", "P1"),
            _row("2026-01-05", "NIT", "GD", "P1"),
        ])
        mask = df["professional"] == "P1"
        covered, holes, _ = _cover_professional_cells(
            df, mask, "P1", ["P1", "P2"], absences, guards, professionals,
        )
        assert df.at[1, "professional"] == "P1"  # GD intacta
        assert df.at[0, "professional"] == "P2"
        assert (covered, holes) == (1, 0)

    def test_fallback_professional_is_not_a_candidate(self, paths):
        absences, guards, professionals = paths
        pd.DataFrame(
            [{"professional_id": "P1", "fallback": 0, "non_working_weekdays": "",
              "presence_mode": "", "name": ""},
             {"professional_id": "TLD", "fallback": 1, "non_working_weekdays": "",
              "presence_mode": "", "name": ""},
             {"professional_id": "P2", "fallback": 0, "non_working_weekdays": "",
              "presence_mode": "", "name": ""}]
        ).to_csv(professionals, index=False)
        df = _sched([
            _row("2026-01-05", "MATI", "A", "P1"),
            _row("2026-01-06", "MATI", "A", "P2"),
        ])
        mask = (df["day"] == "2026-01-05") & (df["professional"] == "P1")
        _cover_professional_cells(
            df, mask, "P1", ["P1", "P2", "TLD"], absences, guards, professionals,
        )
        assert df.at[0, "professional"] == "P2"

    def test_only_busy_candidate_takes_a_double_shift(self, paths):
        absences, guards, professionals = paths
        # P2 absent el mateix dia; P3 ja té B aquella franja → els llocs
        # s'omplen sí o sí: P3 fa A amb doble feina.
        pd.DataFrame([{
            "absence_type": "vacances", "professional_id": "P2",
            "start_day": "2026-01-05", "end_day": "2026-01-05", "notes": "",
        }]).to_csv(absences, index=False)
        df = _sched([
            _row("2026-01-05", "MATI", "A", "P1"),
            _row("2026-01-05", "MATI", "B", "P3"),
        ])
        mask = (df["day"] == "2026-01-05") & (df["professional"] == "P1")
        covered, holes, detail = _cover_professional_cells(
            df, mask, "P1", ["P1", "P2", "P3"], absences, guards, professionals,
        )
        assert (covered, holes) == (1, 0)
        assert df.at[0, "professional"] == "P3"
        assert "doble feina" in detail

    def test_no_valid_candidate_leaves_hole(self, paths):
        absences, guards, professionals = paths
        # P2 i P3 absents → ningú no la pot fer: SENSE COBRIR (en vermell).
        pd.DataFrame([
            {"absence_type": "vacances", "professional_id": p,
             "start_day": "2026-01-05", "end_day": "2026-01-05", "notes": ""}
            for p in ("P2", "P3")
        ]).to_csv(absences, index=False)
        df = _sched([_row("2026-01-05", "MATI", "A", "P1")])
        mask = (df["day"] == "2026-01-05") & (df["professional"] == "P1")
        covered, holes, _ = _cover_professional_cells(
            df, mask, "P1", ["P1", "P2", "P3"], absences, guards, professionals,
        )
        assert (covered, holes) == (0, 1)
        assert df.at[0, "professional"] == UNCOVERED_PROFESSIONAL

    def test_linked_block_same_substitute(self, paths):
        absences, guards, professionals = paths
        # P1 duia DUES màquines la mateixa franja (bloc vinculat): el
        # substitut ha de ser el MATEIX per a totes dues.
        df = _sched([
            _row("2026-01-05", "MATI", "A", "P1"),
            _row("2026-01-05", "MATI", "B", "P1"),
            _row("2026-01-06", "MATI", "A", "P2"),
        ])
        mask = (df["day"] == "2026-01-05") & (df["professional"] == "P1")
        covered, holes, _ = _cover_professional_cells(
            df, mask, "P1", ["P1", "P2", "P3"], absences, guards, professionals,
        )
        assert (covered, holes) == (2, 0)
        assert df.at[0, "professional"] == df.at[1, "professional"]


class TestWheelMembers:
    """Els dies que una activitat va per roda amb integrants, només en pot
    fer de substitut un integrant (al solver és una restricció dura)."""

    @staticmethod
    def _wheel(members):
        from pathlib import Path
        Path("data/weekday").mkdir(parents=True, exist_ok=True)
        pd.DataFrame([{"slot_id": "A", "weekday_name": "", "professionals": members}]).to_csv(
            "data/weekday/wheel_slots.csv", index=False,
        )

    def test_a_wheel_member_covers_even_if_an_outsider_has_less_load(self, paths):
        absences, guards, professionals = paths
        self._wheel("P1;P2")
        df = _sched([
            _row("2026-01-05", "MATI", "A", "P1"),
            _row("2026-01-06", "MATI", "A", "P2"),
            _row("2026-01-07", "MATI", "B", "P2"),
        ])
        mask = (df["day"] == "2026-01-05") & (df["professional"] == "P1")
        covered, holes, _ = _cover_professional_cells(
            df, mask, "P1", ["P1", "P2", "P3"], absences, guards, professionals,
        )
        assert (covered, holes) == (1, 0)
        assert df.at[0, "professional"] == "P2"  # no P3, que no és de la roda

    def test_without_a_free_member_the_cell_stays_uncovered(self, paths):
        absences, guards, professionals = paths
        self._wheel("P1;P2")
        pd.DataFrame([{
            "absence_type": "vacances", "professional_id": "P2",
            "start_day": "2026-01-05", "end_day": "2026-01-05", "notes": "",
        }]).to_csv(absences, index=False)
        df = _sched([_row("2026-01-05", "MATI", "A", "P1")])
        mask = (df["day"] == "2026-01-05") & (df["professional"] == "P1")
        covered, holes, _ = _cover_professional_cells(
            df, mask, "P1", ["P1", "P2", "P3"], absences, guards, professionals,
        )
        assert (covered, holes) == (0, 1)
        assert df.at[0, "professional"] == UNCOVERED_PROFESSIONAL


class TestSameRulesAsTheSolver:
    """El substitut ràpid aplica les mateixes regles dures que el solver."""

    def test_no_second_daytime_presential_while_someone_is_free(self, paths):
        absences, guards, professionals = paths
        # P2 (menys càrrega) ja fa una presencial a la tarda; P3 lliure.
        df = _sched([
            _row("2026-01-05", "MATI", "A", "P1"),
            _row("2026-01-05", "TARDA", "B", "P2"),
            _row("2026-01-06", "MATI", "A", "P3"),
            _row("2026-01-07", "MATI", "A", "P3"),
        ])
        mask = (df["day"] == "2026-01-05") & (df["professional"] == "P1")
        _cover_professional_cells(
            df, mask, "P1", ["P1", "P2", "P3"], absences, guards, professionals,
        )
        assert df.at[0, "professional"] == "P3"

    def test_day_unavailability_is_respected(self, paths):
        absences, guards, professionals = paths
        (paths[0].parent / "data" / "weekday").mkdir(parents=True, exist_ok=True)
        pd.DataFrame([{"professional_id": "P2", "day": "2026-01-12", "reason": ""}]).to_csv(
            "data/weekday/unavailability.csv", index=False)
        # P2 no hi és el 12 (Per dies concrets): ha d'anar a P3, amb doble feina.
        df = _sched([
            _row("2026-01-12", "MATI", "A", "P1"),
            _row("2026-01-12", "MATI", "B", "P3", "NO_PRESENCIAL"),
        ])
        mask = (df["day"] == "2026-01-12") & (df["professional"] == "P1")
        _cover_professional_cells(
            df, mask, "P1", ["P1", "P2", "P3"], absences, guards, professionals,
        )
        assert df.at[0, "professional"] == "P3"

    def test_a_doubled_activity_never_gets_the_same_person_twice(self, paths):
        absences, guards, professionals = paths
        pd.DataFrame([{
            "absence_type": "baixa", "professional_id": "P3",
            "start_day": "2026-01-13", "end_day": "2026-01-13", "notes": "",
        }]).to_csv(absences, index=False)
        # Doblada amb P1 i P2; P3 de baixa: la plaça de P1 queda sense cobrir.
        df = _sched([
            _row("2026-01-13", "MATI", "B", "P1"),
            _row("2026-01-13", "MATI", "B", "P2"),
        ])
        mask = (df["day"] == "2026-01-13") & (df["professional"] == "P1")
        covered, holes, _ = _cover_professional_cells(
            df, mask, "P1", ["P1", "P2", "P3"], absences, guards, professionals,
        )
        assert (covered, holes) == (0, 1)
        assert df.at[0, "professional"] == UNCOVERED_PROFESSIONAL

    def test_a_reinforcement_only_blocks_that_afternoon(self, paths):
        absences, guards, professionals = paths
        pd.DataFrame([{
            "day": "2026-01-06", "professional_id": "P3",
            "guard_kind": "refuerzo", "notes": "",
        }]).to_csv(guards, index=False)
        # Reforç de P3 el 6: l'endemà (sense postguàrdia) pot cobrir.
        df = _sched([
            _row("2026-01-07", "MATI", "A", "P1"),
            _row("2026-01-08", "MATI", "A", "P2"),
            _row("2026-01-09", "MATI", "A", "P2"),
        ])
        mask = (df["day"] == "2026-01-07") & (df["professional"] == "P1")
        _cover_professional_cells(
            df, mask, "P1", ["P1", "P2", "P3"], absences, guards, professionals,
        )
        assert df.at[0, "professional"] == "P3"
