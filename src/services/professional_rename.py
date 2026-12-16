"""Canvi d'identificador d'un facultatiu a TOTES les dades que el
referencien, com fa `slot_rename` amb les activitats.

Sense això, canviar «FA» per «FX» a Facultatius només tocava
professionals.csv: l'elegibilitat de l'id antic es perdia (les exclusions
dures desapareixien) i absències, guàrdies, indisponibilitats, comitès,
activitats fixes, rodes i torns bloquejats es quedaven amb l'id antic, sense
aplicar-se, fins que un autodesat els esborrava.

Els fitxers de data/derived es regeneren en «Generar»: no cal tocar-los.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

# (fitxer, columna) amb un id de facultatiu per fila.
_ID_COLUMNS: list[tuple[str, str]] = [
    ("data/eligibility.csv", "professional_id"),
    ("data/absences/assignments.csv", "professional_id"),
    ("data/guards/assignments.csv", "professional_id"),
    ("data/weekday/unavailability.csv", "professional_id"),
    ("data/comite/assignments.csv", "professional_id"),
    ("data/weekday/fixed_machines.csv", "professional_id"),
    ("data/weekday/preassignments.csv", "professional_id"),
    ("data/blocked_shifts.csv", "professional_id"),
    ("data/reductions/assignments.csv", "professional_id"),
    ("data/metrics/facultatiu_targets.csv", "professional_id"),
    ("data/slot_catalog.csv", "assignee"),
    ("outputs/schedule_weekday.csv", "professional"),
]
# (fitxer, columna) amb una llista d'ids separats per «;».
_LIST_COLUMNS: list[tuple[str, str]] = [
    ("data/weekday/wheel_slots.csv", "professionals"),
]


def _norm(value) -> str:
    return str(value or "").strip().upper()


def _read(path: Path) -> pd.DataFrame | None:
    if not path.exists() or path.stat().st_size == 0:
        return None
    try:
        return pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    except (pd.errors.EmptyDataError, pd.errors.ParserError, UnicodeDecodeError):
        return None


def rename_professional_everywhere(old_id: str, new_id: str, base: Path = Path(".")) -> int:
    """Canvia `old_id` per `new_id` a tots els fitxers que el referencien.
    Retorna el nombre de files canviades. No fa res si els ids coincideixen."""
    old, new = _norm(old_id), _norm(new_id)
    if not old or not new or old == new:
        return 0
    changed = 0
    for rel, col in _ID_COLUMNS + _LIST_COLUMNS:
        path = Path(base) / rel
        df = _read(path)
        if df is None or col not in df.columns:
            continue
        if (rel, col) in _LIST_COLUMNS:
            def swap(cell: str) -> str:
                parts = [p.strip() for p in str(cell).split(";")]
                return ";".join(new if _norm(p) == old else p for p in parts)
            mask = df[col].map(lambda c: old in {_norm(p) for p in str(c).split(";")})
            if mask.any():
                df.loc[mask, col] = df.loc[mask, col].map(swap)
        else:
            mask = df[col].map(_norm) == old
            if mask.any():
                df.loc[mask, col] = new
        if mask.any():
            df.to_csv(path, index=False, encoding="utf-8")
            changed += int(mask.sum())
    return changed
