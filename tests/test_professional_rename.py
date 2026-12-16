"""Canviar l'identificador d'un facultatiu ha de seguir a totes les dades."""
from pathlib import Path

from src.services.professional_rename import rename_professional_everywhere


def _w(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def test_rename_keeps_exclusions_absences_guards_and_wheels(tmp_path):
    _w(tmp_path / "data/eligibility.csv", "professional_id,slot_id,allowed\nFA,TIPUS_A_1,0\nFB,TIPUS_A_1,1\n")
    _w(tmp_path / "data/absences/assignments.csv", "absence_type,professional_id,start_day,end_day,notes\nvacances,FA,2026-02-02,2026-02-13,\n")
    _w(tmp_path / "data/guards/assignments.csv", "day,professional_id,guard_kind,notes\n2026-02-17,FA,guardia,\n")
    _w(tmp_path / "data/weekday/wheel_slots.csv", "slot_id,weekday_name,professionals\nTIPUS_A_1,MONDAY,FB;FA\n")
    n = rename_professional_everywhere("FA", "FX", base=tmp_path)
    assert n == 4
    assert "FX,TIPUS_A_1,0" in (tmp_path / "data/eligibility.csv").read_text(encoding="utf-8")
    assert ",FX," in (tmp_path / "data/absences/assignments.csv").read_text(encoding="utf-8")
    assert ",FX," in (tmp_path / "data/guards/assignments.csv").read_text(encoding="utf-8")
    assert "FB;FX" in (tmp_path / "data/weekday/wheel_slots.csv").read_text(encoding="utf-8")
