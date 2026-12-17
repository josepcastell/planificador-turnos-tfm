"""Ajustos ràpids que travessen el cap d'any: una absència del 28/12 al
08/01 introduïda des del 2026 també s'ha d'aplicar al calendari desat del
2027. Abans només es tocava el calendari obert i, en canviar d'any, el
facultatiu continuava assignat dins l'absència."""

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest


@pytest.fixture
def base(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    pd.DataFrame(
        [{"professional_id": p, "name": "", "non_working_weekdays": "",
          "presence_mode": "", "fallback": 0} for p in ("P1", "P2", "P3")]
    ).to_csv(tmp_path / "professionals.csv", index=False)
    pd.DataFrame([{
        "absence_type": "vacances", "professional_id": "P1",
        "start_day": "2026-12-28", "end_day": "2027-01-08", "notes": "",
    }]).to_csv(tmp_path / "absences.csv", index=False)
    stored = tmp_path / "sessio" / "outputs" / "schedule_weekday_2027.csv"
    stored.parent.mkdir(parents=True)
    pd.DataFrame([
        {"day": d, "franja": "MATI", "slot_id": "A", "professional": p,
         "presentiality": "PRESENCIAL", "work_mode": "NORMAL"}
        for d, p in (("2027-01-04", "P1"), ("2027-01-11", "P1"), ("2027-01-05", "P2"))
    ]).to_csv(stored, index=False)
    return tmp_path


def _script(base: str) -> None:
    from datetime import date
    from pathlib import Path

    import streamlit as st

    from src.ui.quick_add_panels import (
        _absence_mask, _apply_to_other_years, _cover_professional_cells,
    )
    b = Path(base)
    st.session_state["loaded_session_dir"] = str(b / "sessio")
    d_ini, d_fi = date(2026, 12, 28), date(2027, 1, 8)
    msg = _apply_to_other_years(
        d_ini, d_fi, 2026,
        lambda d: _cover_professional_cells(
            d, _absence_mask(d, "P1", d_ini, d_fi), "P1", ["P1", "P2", "P3"],
            b / "absences.csv", b / "guards.csv", b / "professionals.csv",
        ),
    )
    st.write(msg)


def test_absence_reaches_the_saved_calendar_of_the_next_year(base):
    at = AppTest.from_function(_script, args=(str(base),), default_timeout=30).run()
    assert not at.exception
    assert "Calendari del 2027: 1 caselles cobertes" in at.markdown[0].value
    df = pd.read_csv(base / "sessio" / "outputs" / "schedule_weekday_2027.csv", dtype=str)
    who = dict(zip(df["day"], df["professional"]))
    assert who["2027-01-04"] == "P3"   # dins l'absència: el cobreix un altre
    assert who["2027-01-11"] == "P1"   # fora de l'absència: no es toca
