"""Ajustos ràpids sota el render del calendari (pestanya Calendari).

TOTS s'apliquen SENSE el solver (el botó és «Introduir», no «Reajustar»):

  • Introduir absència / guàrdia → es registra a les dades (data/absences,
    data/guards; la guàrdia porta la POSTGUÀRDIA de l'endemà) I s'aplica
    DIRECTAMENT al calendari generat: cada casella alliberada passa al
    SUBSTITUT vàlid amb menys càrrega mensual proporcional a la jornada
    (vegeu _cover_professional_cells) — res més no es mou. Sense candidat,
    la casella queda buida. El solver només ho tindrà en compte quan es
    torni a «Generar».

  • Canvi puntual / Ordinària↔peonada / Canvi de presencialitat →
    EDICIÓ DIRECTA del calendari generat (`outputs/schedule_weekday.csv`)
    + re-render a l'instant. NO sobreviuen a una nova «Generació».
"""
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st


from src.domain.constants import ABSENCE_TYPES, UNCOVERED_PROFESSIONAL
from src.domain.schedule_format import is_review_slot

_SCHEDULE_PATH = Path("outputs/schedule_weekday.csv")


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────
def _profs(all_professional_options) -> list[str]:
    return sorted(
        p for p in (all_professional_options or [])
        if str(p).strip().upper() not in ("", "NONE", "NAN")
    )


def _default_day(year: int, month: int) -> date:
    try:
        return date(year, month, 1)
    except ValueError:
        return date.today()


def _refresh_operational_layer(days, absences_path: Path, guards_path: Path) -> None:
    """Refà data/derived (guàrdies, postguàrdies, indisponibilitats) dels
    anys dels dies tocats. El PDF i l'Excel en llegeixen la guàrdia, la PG
    i les absències: sense això, una guàrdia o absència afegida aquí no hi
    sortia fins al Generar següent (i el PDF i l'Excel no coincidien)."""
    import contextlib
    import io
    from src.tools.prepare_operational_constraints import prepare_operational_constraints
    for year in sorted({d.year for d in days}):
        base = Path(f"data/base_calendar_{year}.csv")
        if not base.exists() or base.stat().st_size == 0:
            continue
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                prepare_operational_constraints(
                    str(base), str(guards_path), str(absences_path),
                    str(_DAY_UNAVAILABILITY_PATH),
                    "data/weekday/preassignments.csv", "data/derived",
                )
        except Exception as exc:
            st.warning(
                f"S'ha desat, però el PDF i l'Excel del {year} no ho mostraran "
                f"fins que torneu a generar ({exc})."
            )


def _apply_to_other_years(first: date, last: date, year: int, apply) -> str:
    """Aplica l'ajust als calendaris DESATS dels altres anys que toca (una
    absència del 28/12 al 08/01, la postguàrdia del 31/12) i en retorna el
    resum per al missatge. `apply(df)` cobreix les caselles i retorna
    (cobertes, forats, detall). Abans només es tocava el calendari obert i,
    en canviar d'any, el facultatiu continuava assignat dins l'absència.
    El PDF d'aquell any es torna a dibuixar en obrir-lo (el calendari és
    més nou que el PDF)."""
    loaded = st.session_state.get("loaded_session_dir")
    if not loaded:
        return ""
    from src.services.session_store import stored_schedule_path
    parts = []
    for y in range(first.year, last.year + 1):
        if y == int(year):
            continue
        path = stored_schedule_path(Path(loaded), y)
        if not path.exists() or path.stat().st_size == 0:
            continue
        try:
            df_y = pd.read_csv(path, dtype=str).fillna("")
        except (OSError, pd.errors.EmptyDataError, pd.errors.ParserError):
            continue
        if not {"day", "franja", "slot_id", "professional"}.issubset(df_y.columns):
            continue
        covered, holes, _detail = apply(df_y)
        if covered or holes:
            df_y.to_csv(path, index=False)
            parts.append(
                f" Calendari del {y}: {covered} caselles cobertes"
                + (f", {holes} SENSE COBRIR" if holes else "") + "."
            )
    return "".join(parts)


def _absence_mask(df: pd.DataFrame, prof: str, d_ini: date, d_fi: date) -> pd.Series:
    dd = pd.to_datetime(df["day"], errors="coerce")
    return (
        (df["professional"].str.strip().str.upper() == str(prof).strip().upper())
        & (dd >= pd.Timestamp(d_ini))
        & (dd <= pd.Timestamp(d_fi))
    )


def _append_row(path: Path, header_cols: list[str], row: dict) -> None:
    """Afegeix una fila a un CSV de dades, creant-lo amb capçalera si cal."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.stat().st_size > 0:
        df = pd.read_csv(path)
    else:
        df = pd.DataFrame(columns=header_cols)
    df = pd.concat([df, pd.DataFrame([row])], ignore_index=True)
    for c in header_cols:
        if c not in df.columns:
            df[c] = ""
    df = df[header_cols + [c for c in df.columns if c not in header_cols]]
    df.to_csv(path, index=False)


def _row_label(row) -> str:
    return f"{row['day']} · {row['franja']} · {row['slot_id']}  ({row.get('professional', '')})"


_ELIGIBILITY_PATH = Path("data/eligibility.csv")
_BLOCKED_SHIFTS_PATH = Path("data/blocked_shifts.csv")
# Restriccions › Absències › Per dies concrets (el solver les tracta com a
# absència de dia sencer).
_DAY_UNAVAILABILITY_PATH = Path("data/weekday/unavailability.csv")
_WD_CODES = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY",
             "SATURDAY", "SUNDAY"]


def _read_csv_or_empty(path: Path) -> pd.DataFrame:
    if not path.exists() or path.stat().st_size == 0:
        return pd.DataFrame()
    try:
        return pd.read_csv(path)
    except (OSError, pd.errors.EmptyDataError, pd.errors.ParserError):
        return pd.DataFrame()


class _Rules:
    """Què pot fer cada facultatiu un dia concret (les regles del substitut
    ràpid): no està absent (també «per dies concrets»), de guàrdia
    (tarda/nit), de reforç (tarda) ni de postguàrdia,
    treballa aquell dia de la setmana, no té el torn bloquejat, és elegible
    per a les activitats (allowed=0 l'exclou), el seu mode de presència ho
    permet i, els dies que una activitat va per roda amb integrants, n'és
    integrant (com al solver, on és dur). També porta la jornada (per
    repartir la càrrega) i qui és comodí."""

    def __init__(
        self, absences_path: Path, guards_path: Path, professionals_path: Path,
    ) -> None:
        self.presence_mode: dict = {}
        self.nonw: dict = {}
        self.fallback_ids: set = set()
        # {(dia, activitat): integrants} de les rodes; es carrega amb
        # `load_wheel_members` (cal el calendari).
        self.wheel_members: dict = {}
        profd = _read_csv_or_empty(professionals_path)
        self._professionals = profd
        if not profd.empty and "professional_id" in profd.columns:
            for r in profd.itertuples(index=False):
                pid = str(getattr(r, "professional_id", "") or "").strip().upper()
                if not pid:
                    continue
                try:
                    if int(float(getattr(r, "fallback", 0) or 0)) == 1:
                        self.fallback_ids.add(pid)
                except (TypeError, ValueError):
                    pass
                self.presence_mode[pid] = str(
                    getattr(r, "presence_mode", "") or ""
                ).strip().upper()
                self.nonw[pid] = {
                    c.strip().upper()
                    for c in str(getattr(r, "non_working_weekdays", "") or "").split(";")
                    if c.strip()
                }

        elig = _read_csv_or_empty(_ELIGIBILITY_PATH)
        self.elig_block: set = set()
        if not elig.empty and {"professional_id", "slot_id", "allowed"}.issubset(elig.columns):
            blk = elig[pd.to_numeric(elig["allowed"], errors="coerce").fillna(1) == 0]
            self.elig_block = {
                (str(r.professional_id).strip().upper(), str(r.slot_id).strip().upper())
                for r in blk.itertuples(index=False)
            }
        # Torns (franja, cada setmana o un dia concret) que no ha de fer.
        from src.services.input_tables import blocked_shift_checker, load_blocked_shifts
        self.shift_blocked = blocked_shift_checker(load_blocked_shifts(_BLOCKED_SHIFTS_PATH))

        absd = _read_csv_or_empty(absences_path)
        self.abs_ranges: list = []
        if not absd.empty and {"professional_id", "start_day", "end_day"}.issubset(absd.columns):
            for r in absd.itertuples(index=False):
                try:
                    self.abs_ranges.append((
                        str(r.professional_id).strip().upper(),
                        date.fromisoformat(str(r.start_day)[:10]),
                        date.fromisoformat(str(r.end_day)[:10]),
                    ))
                except ValueError:
                    continue

        self.unav_days: set = set()
        unavd = _read_csv_or_empty(_DAY_UNAVAILABILITY_PATH)
        if not unavd.empty and {"professional_id", "day"}.issubset(unavd.columns):
            self.unav_days = {
                (str(r.professional_id).strip().upper(), str(r.day).strip()[:10])
                for r in unavd.itertuples(index=False)
            }

        # Com al solver: la guàrdia bloqueja la tarda i la nit i l'endemà
        # (postguàrdia); el reforç només bloqueja la tarda d'aquell dia.
        from src.tools.apply_guards_to_calendar import normalize_guard_kind
        guardd = _read_csv_or_empty(guards_path)
        self.guard_days: set = set()
        self.refuerzo_days: set = set()
        self.post_days: set = set()
        if not guardd.empty and {"day", "professional_id"}.issubset(guardd.columns):
            for r in guardd.itertuples(index=False):
                pid = str(r.professional_id).strip().upper()
                try:
                    gd = date.fromisoformat(str(r.day)[:10])
                except ValueError:
                    continue
                try:
                    kind = normalize_guard_kind(getattr(r, "guard_kind", "guardia"))
                except ValueError:
                    kind = "guardia"
                if kind == "refuerzo":
                    self.refuerzo_days.add((pid, gd.isoformat()))
                    continue
                self.guard_days.add((pid, gd.isoformat()))
                self.post_days.add((pid, (gd + timedelta(days=1)).isoformat()))


    def load_wheel_members(self, schedule: pd.DataFrame) -> None:
        """Integrants de les rodes per als dies de `schedule`, amb la mateixa
        funció que fa servir el solver."""
        from src.services.wheel_assignments import wheel_members_by_day_slot
        try:
            self.wheel_members = wheel_members_by_day_slot(schedule, self._professionals)
        except (OSError, KeyError, ValueError):
            self.wheel_members = {}

    def cap_pct(self, p: str, ym: str) -> float:
        """Jornada com la del solver: un 20% menys per cada dia laborable
        de la setmana que no treballa. (Abans també llegia
        data/reductions/assignments.csv, que no escriu cap pantalla ni fa
        servir el solver: un fitxer antic hi podia canviar el substitut.)"""
        c = 100.0
        c -= 20.0 * len(self.nonw.get(p, set()) & set(_WD_CODES[:5]))
        return max(c, 10.0)

    def blocked(self, p: str, day_iso: str, franja: str) -> bool:
        try:
            d = date.fromisoformat(day_iso)
        except ValueError:
            return True
        if _WD_CODES[d.weekday()] in self.nonw.get(p, set()):
            return True
        for (pid, s, e) in self.abs_ranges:
            if pid == p and s <= d <= e:
                return True
        if (p, day_iso) in self.unav_days or (p, day_iso) in self.post_days:
            return True
        if (p, day_iso) in self.guard_days and franja in ("TARDA", "NIT"):
            return True
        if (p, day_iso) in self.refuerzo_days and franja == "TARDA":
            return True
        if self.shift_blocked(p, day_iso, franja):
            return True
        return False

    def can_do(self, p: str, day, franja: str, slots, pres_set) -> bool:
        """`p` (en majúscules) pot fer aquestes activitats aquell dia i franja."""
        if self.blocked(p, str(day), str(franja).strip().upper()):
            return False
        if any((p, s) in self.elig_block for s in slots):
            return False
        for s in slots:
            members = self.wheel_members.get((str(day), s))
            if members and p not in members:
                return False  # roda: només els seus integrants
        pm = self.presence_mode.get(p, "")
        if pm == "NO_PRESENCIAL" and "PRESENCIAL" in pres_set:
            return False
        if pm == "PRESENCIAL" and "NO_PRESENCIAL" in pres_set:
            return False
        return True


def _cover_professional_cells(
    df: pd.DataFrame,
    mask: pd.Series,
    removed: str,
    candidates: list[str],
    absences_path: Path,
    guards_path: Path,
    professionals_path: Path,
    rules: "_Rules | None" = None,
) -> tuple[int, int, str]:
    """Cobreix les caselles del facultatiu absent amb un SUBSTITUT
    determinista (SENSE solver): per a cada (dia, franja) afectat, tria
    el candidat vàlid amb MENYS càrrega aquell mes, proporcional a la
    jornada. Vàlid = no és l'absent, no té res aquella franja, no està
    absent/de guàrdia/postguàrdia aquell dia, treballa aquell dia de la
    setmana, és elegible per a les màquines (allowed=0 exclou) i el seu
    mode de presència ho permet. Totes les màquines que l'absent duia en
    una mateixa franja van al MATEIX substitut (preserva blocs vinculats).
    Els llocs de feina s'omplen sí o sí: si ningú vàlid no està lliure
    aquella franja, el que té menys càrrega en fa DOBLE FEINA. Només si
    no n'hi ha cap de vàlid (absents, no elegibles…), la casella queda
    SENSE COBRIR (en vermell al calendari, al PDF i a l'Excel). No toca res
    més.
    Retorna (cobertes, forats, detall_substituts)."""
    from src.domain.constants import GUARDS_RESERVED_SLOT_IDS
    removed_u = str(removed).strip().upper()
    # Les files de GUÀRDIA del calendari (GD/POST_GUARDIA/REFUERZO) NO se
    # substitueixen: es gestionen des de l'editor de guàrdies (les dades
    # seguirien dient l'altre nom i la capçalera del PDF divergiria).
    if "slot_id" in df.columns:
        mask = mask & ~df["slot_id"].str.strip().str.upper().isin(
            GUARDS_RESERVED_SLOT_IDS
        )

    rules = rules or _Rules(absences_path, guards_path, professionals_path)
    if not rules.wheel_members:
        rules.load_wheel_members(df.loc[mask])

    # Càrrega mensual actual (files amb facultatiu real) per (prof, mes).
    loads: dict = {}
    prof_u = df["professional"].str.strip().str.upper()
    ym_col = df["day"].str.slice(0, 7)
    for pu, ym in zip(prof_u, ym_col):
        if pu and pu not in ("NONE", "NAN", UNCOVERED_PROFESSIONAL):
            loads[(pu, ym)] = loads.get((pu, ym), 0) + 1

    covered = holes = 0
    by_sub: dict = {}
    doubles: dict = {}
    # Lloc i activitat de cada slot (catàleg): si cal doble feina, s'hi posa
    # primer qui ja fa una activitat del mateix lloc i després de la mateixa
    # activitat (la mateixa preferència que el solver).
    try:
        from src.services.slot_catalog import (
            load_slot_catalog,
            slot_activity_map,
            slot_area_map,
        )
        _cat = load_slot_catalog(Path("data/slot_catalog.csv"))
        area_of, activity_of = slot_area_map(_cat), slot_activity_map(_cat)
    except Exception:  # noqa: BLE001 — sense catàleg, sense preferència
        area_of, activity_of = {}, {}
    aff = df.loc[mask]
    for (day, franja), idxs in aff.groupby(["day", "franja"]).groups.items():
        idx_list = list(idxs)
        rows = df.loc[idx_list]
        slots = [str(s).strip().upper() for s in rows["slot_id"]]
        pres_set = {
            str(v).strip().upper() for v in rows.get("presentiality", pd.Series())
        }
        ym = str(day)[:7]
        others = df.drop(index=idx_list)
        others_prof = others["professional"].str.strip().str.upper()
        busy = set(
            others_prof[(others["day"] == day) & (others["franja"] == franja)]
        ) - {"", removed_u, UNCOVERED_PROFESSIONAL}
        # Una presencial diürna: qui ja en té una aquell dia també està
        # ocupat (com al solver, màx. una presencial per dia fora de la nit);
        # només la pot fer com a doble feina, si ningú més està lliure.
        if "PRESENCIAL" in pres_set and str(franja).strip().upper() != "NIT":
            pres_col = others.get("presentiality", pd.Series("", index=others.index))
            busy |= set(others_prof[
                (others["day"] == day)
                & (pres_col.fillna("").astype(str).str.strip().str.upper() == "PRESENCIAL")
                & (others["franja"].fillna("").astype(str).str.strip().str.upper() != "NIT")
            ]) - {"", removed_u, UNCOVERED_PROFESSIONAL}
        # Qui ja ocupa una altra plaça d'aquesta activitat (doblada) no pot
        # fer també aquesta, ni amb doble feina: són dues persones.
        same_slot = set(others_prof[
            (others["day"] == day) & (others["franja"] == franja)
            & others["slot_id"].fillna("").astype(str).str.strip().str.upper().isin(slots)
        ])
        def _best(allow_busy: bool):
            best = None
            for p in candidates:
                pu = str(p).strip().upper()
                if pu in ("", removed_u) or pu in same_slot:
                    continue
                if pu in busy and not allow_busy:
                    continue
                if pu in rules.fallback_ids:
                    # El comodí és l'últim recurs del SOLVER. Al substitut
                    # ràpid no s'hi posa mai: si cap habitual no pot fer la
                    # casella, queda SENSE COBRIR (en vermell) i l'usuari
                    # decideix (amb poca càrrega, sortiria sempre el primer).
                    continue
                if not rules.can_do(pu, day, franja, slots, pres_set):
                    continue
                load = loads.get((pu, ym), 0)
                key = (load / (rules.cap_pct(pu, ym) / 100.0), load, pu)
                if allow_busy:
                    current = [
                        str(s).strip().upper() for s in df.loc[
                            (df["day"] == day) & (df["franja"] == franja)
                            & (df["professional"].str.strip().str.upper() == pu),
                            "slot_id",
                        ]
                    ]
                    def _mixes(label_of) -> int:
                        labels = {label_of.get(s, "") for s in slots}
                        return int(any(label_of.get(c, "") not in labels for c in current))
                    key = (_mixes(area_of), _mixes(activity_of), *key)
                if best is None or key < best[0]:
                    best = (key, p)
            return best[1] if best is not None else None

        # Els llocs de feina s'omplen sí o sí: si ningú no està lliure
        # aquella franja, el company vàlid amb menys càrrega fa DOBLE FEINA.
        sub = _best(allow_busy=False)
        doubled = sub is None
        if doubled:
            sub = _best(allow_busy=True)
        if sub is not None:
            df.loc[idx_list, "professional"] = sub
            su = str(sub).strip().upper()
            loads[(su, ym)] = loads.get((su, ym), 0) + len(idx_list)
            covered += len(idx_list)
            by_sub[sub] = by_sub.get(sub, 0) + len(idx_list)
            if doubled:
                doubles[sub] = doubles.get(sub, 0) + len(idx_list)
        else:
            df.loc[idx_list, "professional"] = UNCOVERED_PROFESSIONAL
            holes += len(idx_list)
    detail = ", ".join(
        f"{s}: {n}" + (f" ({doubles[s]} amb doble feina)" if s in doubles else "")
        for s, n in sorted(by_sub.items())
    )
    return covered, holes, detail


def _apply_guard(
    df: pd.DataFrame,
    prof: str,
    g_day: date,
    candidates: list[str],
    absences_path: Path,
    guards_path: Path,
    professionals_path: Path,
) -> tuple[int, int, str]:
    """Aplica al calendari generat una guàrdia ja desada a les dades. El
    matí del dia de guàrdia es queda tal com està. La tarda i la nit d'aquell
    dia (qui fa guàrdia no les pot fer) i tot l'endemà (postguàrdia) es
    cobreixen com en una absència (_cover_professional_cells).
    Retorna (cobertes, forats, detall_substituts)."""
    day = g_day.isoformat()
    post_day = (g_day + timedelta(days=1)).isoformat()
    profU = df["professional"].fillna("").str.strip().str.upper()
    frU = df["franja"].fillna("").str.strip().str.upper()
    mask = (profU == str(prof).strip().upper()) & (
        ((df["day"] == day) & frU.isin({"TARDA", "NIT"}))
        | (df["day"] == post_day)
    )
    if not mask.any():
        return 0, 0, ""
    return _cover_professional_cells(
        df, mask, prof, candidates,
        absences_path, guards_path, professionals_path,
    )


def _load_schedule() -> pd.DataFrame | None:
    if not _SCHEDULE_PATH.exists() or _SCHEDULE_PATH.stat().st_size == 0:
        return None
    try:
        return pd.read_csv(_SCHEDULE_PATH, dtype=str).fillna("")
    except (OSError, pd.errors.EmptyDataError, pd.errors.ParserError):
        return None


def _save_and_rerender(
    df: pd.DataFrame, professionals_path: Path, pdf_output_dir: Path,
    year: int, selected_months: list[int], toast_msg: str,
) -> None:
    """Desa el calendari editat DIRECTAMENT, re-renderitza el PDF (dels
    mesos de l'àmbit i dels que han canviat) i refresca."""
    before = _load_schedule()
    df.to_csv(_SCHEDULE_PATH, index=False)
    from src.ui.planning_calendar_tabs import rerender_pdf_after_edit
    rerender_pdf_after_edit(
        before, professionals_path, pdf_output_dir, year, selected_months,
    )
    st.session_state.pop("weekday_live_schedule", None)
    st.toast(toast_msg, icon="✅")
    st.rerun()


# ─────────────────────────────────────────────────────────────────────────────
# 1) Introduir absència  → dades + buidat DIRECTE de les caselles (sense solver)
# ─────────────────────────────────────────────────────────────────────────────
def _quick_add_absence(
    absences_path: Path, guards_path: Path, profs, year, month,
    professionals_path, pdf_output_dir, selected_months,
) -> None:
    with st.expander("➕ Introduir absència", expanded=False):
        st.caption(
            "Es registra a les dades i s'aplica DIRECTAMENT al calendari: "
            "cada casella del facultatiu absent passa al company vàlid amb "
            "**menys càrrega aquell mes (proporcional a la jornada)** — res "
            "més no es mou i el solver NO intervé. Si ningú no està lliure, "
            "qui menys càrrega té en fa doble feina; només si ningú no pot, "
            "queda SENSE COBRIR (en vermell)."
        )
        with st.form("qa_absence_form", clear_on_submit=True):
            c1, c2 = st.columns(2)
            prof = c1.selectbox("Facultatiu", profs, key="qa_abs_prof")
            atype = c2.selectbox("Tipus", ABSENCE_TYPES, key="qa_abs_type")
            c3, c4 = st.columns(2)
            d_ini = c3.date_input("Data inici", value=_default_day(year, month), key="qa_abs_ini")
            d_fi = c4.date_input("Data fi", value=_default_day(year, month), key="qa_abs_fi")
            notes = st.text_input("Notes (opcional)", key="qa_abs_notes")
            submitted = st.form_submit_button("Introduir absència", width="stretch")
        if submitted:
            if d_fi < d_ini:
                st.error("La data fi no pot ser anterior a la d'inici.")
                return
            _append_row(
                absences_path,
                ["absence_type", "professional_id", "start_day", "end_day", "notes"],
                {
                    "absence_type": atype, "professional_id": prof,
                    "start_day": d_ini.isoformat(), "end_day": d_fi.isoformat(),
                    "notes": notes,
                },
            )
            _refresh_operational_layer((d_ini, d_fi), absences_path, guards_path)
            df = _load_schedule()
            affected = 0
            covered = holes = 0
            detail = ""
            if df is not None and not df.empty and {
                "day", "franja", "slot_id", "professional",
            }.issubset(df.columns):
                mask = _absence_mask(df, prof, d_ini, d_fi)
                affected = int(mask.sum())
                if affected:
                    covered, holes, detail = _cover_professional_cells(
                        df, mask, prof, profs,
                        absences_path, guards_path, professionals_path,
                    )
            other = _apply_to_other_years(
                d_ini, d_fi, year,
                lambda d: _cover_professional_cells(
                    d, _absence_mask(d, prof, d_ini, d_fi), prof, profs,
                    absences_path, guards_path, professionals_path,
                ),
            )
            if affected:
                msg = (
                    f"Absència introduïda: {prof} ({atype}) {d_ini}→{d_fi}. "
                    f"{covered} caselles cobertes"
                    + (f" ({detail})" if detail else "")
                    + (f"; {holes} SENSE COBRIR, en vermell (cap candidat)" if holes else "")
                    + "." + other
                )
                _save_and_rerender(
                    df, professionals_path, pdf_output_dir, year, selected_months, msg,
                )
            else:
                st.toast(
                    f"Absència registrada: {prof} ({atype}) {d_ini}→{d_fi} "
                    "(cap assignació afectada al calendari actual)." + other,
                    icon="✅",
                )
                st.rerun()


# ─────────────────────────────────────────────────────────────────────────────
# 2) Introduir guàrdia  → dades + buidat DIRECTE (tarda/nit + postguàrdia)
# ─────────────────────────────────────────────────────────────────────────────
def _quick_add_guard(
    absences_path: Path, guards_path: Path, profs, year, month,
    professionals_path, pdf_output_dir, selected_months,
) -> None:
    with st.expander("➕ Introduir guàrdia", expanded=False):
        st.caption(
            "Es registra a les dades (amb la **postguàrdia** de l'endemà) i "
            "s'aplica DIRECTAMENT al calendari, sense solver: la **tarda** i "
            "la **nit** del dia de guàrdia (no les pot fer) i tot l'**endemà** "
            "(postguàrdia) passen al company vàlid amb **menys càrrega del "
            "mes** (proporcional a la jornada). El matí del dia de guàrdia es "
            "queda tal com està."
        )
        with st.form("qa_guard_form", clear_on_submit=True):
            c1, c2 = st.columns(2)
            g_day = c1.date_input("Dia de la guàrdia", value=_default_day(year, month), key="qa_guard_day")
            prof = c2.selectbox("Facultatiu", profs, key="qa_guard_prof")
            notes = st.text_input("Notes (opcional)", key="qa_guard_notes")
            submitted = st.form_submit_button("Introduir guàrdia", width="stretch")
        if submitted:
            _append_row(
                guards_path,
                ["day", "professional_id", "guard_kind", "notes"],
                {
                    "day": g_day.isoformat(), "professional_id": prof,
                    "guard_kind": "guardia", "notes": notes,
                },
            )
            _refresh_operational_layer(
                (g_day, g_day + timedelta(days=1)), absences_path, guards_path,
            )
            df = _load_schedule()
            covered = holes = 0
            detail = ""
            if df is not None and not df.empty and {
                "day", "franja", "slot_id", "professional",
            }.issubset(df.columns):
                covered, holes, detail = _apply_guard(
                    df, prof, g_day, profs,
                    absences_path, guards_path, professionals_path,
                )
            # La postguàrdia del 31/12 és l'1/1 de l'any següent.
            other = _apply_to_other_years(
                g_day, g_day + timedelta(days=1), year,
                lambda d: _apply_guard(
                    d, prof, g_day, profs,
                    absences_path, guards_path, professionals_path,
                ),
            )
            if covered or holes:
                msg = (
                    f"Guàrdia introduïda: {prof} el {g_day} (postguàrdia "
                    f"{(g_day + timedelta(days=1)).isoformat()}). "
                    f"{covered} caselles cobertes"
                    + (f" ({detail})" if detail else "")
                    + (f"; {holes} SENSE COBRIR, en vermell (cap candidat)" if holes else "")
                    + "." + other
                )
                _save_and_rerender(
                    df, professionals_path, pdf_output_dir, year, selected_months, msg,
                )
            else:
                st.toast(
                    f"Guàrdia registrada: {prof} el {g_day} (cap assignació "
                    "afectada al calendari actual)." + other,
                    icon="✅",
                )
                st.rerun()


# ─────────────────────────────────────────────────────────────────────────────
# 3) Introduir canvi puntual d'assignació  → edició directa
# ─────────────────────────────────────────────────────────────────────────────
def _quick_add_assignment_change(profs, year, professionals_path, pdf_output_dir, selected_months) -> None:
    with st.expander("➕ Introduir canvi puntual d'assignació", expanded=False):
        st.caption(
            "Canvi manual immediat (sense solver): tries tu el facultatiu i "
            "només canvia aquesta casella, sense reequilibrar res més."
        )
        df = _load_schedule()
        if df is None or df.empty:
            st.info("Genera primer el calendari per canviar assignacions.")
            return
        if not {"day", "franja", "slot_id", "professional"}.issubset(df.columns):
            st.info("El calendari generat no té el format esperat.")
            return
        labels = {f"{i}: " + _row_label(r): i for i, r in df.iterrows()}
        with st.form("qa_change_form", clear_on_submit=True):
            label = st.selectbox("Assignació a canviar", list(labels.keys()), key="qa_chg_slot")
            new_prof = st.selectbox("Nou facultatiu", [""] + profs, key="qa_chg_prof")
            submitted = st.form_submit_button("Introduir canvi", width="stretch")
        if submitted:
            idx = labels[label]
            old = df.at[idx, "professional"]
            df.at[idx, "professional"] = new_prof
            _save_and_rerender(
                df, professionals_path, pdf_output_dir, year, selected_months,
                f"Canvi aplicat: {df.at[idx, 'slot_id']} el {df.at[idx, 'day']} "
                f"({old or '—'} → {new_prof or '—'}).",
            )


# ─────────────────────────────────────────────────────────────────────────────
# 4) Ordinària ↔ peonada  → edició directa (bidireccional)
# ─────────────────────────────────────────────────────────────────────────────
def _quick_toggle_peonada(year, professionals_path, pdf_output_dir, selected_months) -> None:
    with st.expander("🔄 Canviar ordinària ↔ peonada", expanded=False):
        st.caption(
            "Marca manual immediata (sense solver): converteix una no presencial "
            "ordinària en peonada (extra) o torna una peonada a ordinària. "
            "No canvia res més."
        )
        df = _load_schedule()
        if df is None or df.empty:
            st.info("Genera primer el calendari per marcar peonades.")
            return
        needed = {"day", "franja", "slot_id", "professional", "presentiality", "work_mode"}
        if not needed.issubset(set(df.columns)):
            st.info("El calendari generat no té el format esperat.")
            return
        slotU = df["slot_id"].str.strip().str.upper()
        wmU = df["work_mode"].str.strip().str.upper()
        presU = df["presentiality"].str.strip().str.upper()
        has_prof = df["professional"].str.strip() != ""
        occ = df.groupby(["day", "franja", "slot_id"])["professional"].transform("size")
        is_peonada = wmU == "PEONADA"
        # Ordinària → peonada: NP, no peonada, un sol facultatiu, no revisió.
        # is_review_slot: la revisió es determina pel CATÀLEG (review=1), mai
        # pel nom de l'activitat (falsos positius/negatius).
        ord_to_peo = (
            (presU == "NO_PRESENCIAL")
            & ~is_peonada
            & has_prof
            & (~slotU.map(is_review_slot))
            & (occ == 1)
        )
        # Peonada → ordinària: qualsevol fila ja marcada com a peonada.
        peo_to_ord = is_peonada & has_prof
        elig = df[ord_to_peo | peo_to_ord]
        if elig.empty:
            st.info(
                "No hi ha assignacions elegibles (no presencial ordinària d'un sol "
                "facultatiu i no revisió, o peonades existents)."
            )
            return

        def _lab(i, r):
            direction = (
                "peonada→ordinària"
                if str(r["work_mode"]).strip().upper() == "PEONADA"
                else "ordinària→peonada"
            )
            return (f"{i}: {r['day']} · {r['franja']} · {r['slot_id']} "
                    f"({r['professional']})  [{direction}]")

        labels = {_lab(i, r): i for i, r in elig.iterrows()}
        with st.form("qa_peonada_form", clear_on_submit=True):
            label = st.selectbox(
                "Assignació a convertir", list(labels.keys()), key="qa_peo_slot",
            )
            submitted = st.form_submit_button("Convertir", width="stretch")
        if submitted:
            idx = labels[label]
            to_peonada = str(df.at[idx, "work_mode"]).strip().upper() != "PEONADA"
            df.at[idx, "work_mode"] = "PEONADA" if to_peonada else "NORMAL"
            verb = "Ordinària → peonada" if to_peonada else "Peonada → ordinària"
            _save_and_rerender(
                df, professionals_path, pdf_output_dir, year, selected_months,
                f"{verb}: {df.at[idx, 'professional']} a "
                f"{df.at[idx, 'slot_id']} ({df.at[idx, 'franja']}) el {df.at[idx, 'day']}.",
            )


# ─────────────────────────────────────────────────────────────────────────────
# 5) Canviar presencialitat (PRES ↔ NP)  → edició directa
# ─────────────────────────────────────────────────────────────────────────────
def _quick_toggle_presentiality(year, professionals_path, pdf_output_dir, selected_months) -> None:
    with st.expander("🔁 Canviar presencialitat (presencial ↔ no presencial)", expanded=False):
        st.caption(
            "Canvi manual immediat (sense solver): gira una activitat de "
            "presencial a no presencial o al revés. No canvia res més."
        )
        df = _load_schedule()
        if df is None or df.empty:
            st.info("Genera primer el calendari.")
            return
        needed = {"day", "franja", "slot_id", "professional", "presentiality", "work_mode"}
        if not needed.issubset(set(df.columns)):
            st.info("El calendari generat no té el format esperat.")
            return
        slotU = df["slot_id"].str.strip().str.upper()
        elig = df[
            (df["professional"].str.strip() != "")
            & (~slotU.map(is_review_slot))
            & (df["work_mode"].str.strip().str.upper() != "PEONADA")
        ]
        if elig.empty:
            st.info("No hi ha activitats per canviar (ni revisions ni peonades).")
            return

        def _lab(i, r):
            cur = "PRES" if str(r["presentiality"]).strip().upper() == "PRESENCIAL" else "NP"
            new = "NP" if cur == "PRES" else "PRES"
            return (f"{i}: {r['day']} · {r['franja']} · {r['slot_id']} "
                    f"({r['professional']})  [{cur}→{new}]")

        labels = {_lab(i, r): i for i, r in elig.iterrows()}
        with st.form("qa_presflip_form", clear_on_submit=True):
            label = st.selectbox("Assignació a girar", list(labels.keys()), key="qa_presflip_slot")
            submitted = st.form_submit_button("Girar presencialitat", width="stretch")
        if submitted:
            idx = labels[label]
            cur = str(df.at[idx, "presentiality"]).strip().upper()
            new = "NO_PRESENCIAL" if cur == "PRESENCIAL" else "PRESENCIAL"
            df.at[idx, "presentiality"] = new
            if "is_flipped" in df.columns:
                df.at[idx, "is_flipped"] = "0"
            _save_and_rerender(
                df, professionals_path, pdf_output_dir, year, selected_months,
                f"Presencialitat canviada: {df.at[idx, 'slot_id']} "
                f"({df.at[idx, 'franja']}) el {df.at[idx, 'day']} → "
                f"{'NO PRESENCIAL' if new == 'NO_PRESENCIAL' else 'PRESENCIAL'}.",
            )


def render_quick_add_panels(
    year: int,
    month: int,
    selected_months: list[int],
    professional_options: list[str],
    all_professional_options: list[str] | None,
    professionals_path: Path,
    pdf_output_dir: Path,
    absences_path: Path,
    guards_path: Path,
) -> None:
    """Renderitza els 5 desplegables d'ajust ràpid sota el render.
    TOTS actuen SENSE el solver: absència i guàrdia es registren a les
    dades i les seves caselles passen al substitut amb menys càrrega
    mensual proporcional; canvi puntual, peonada i presencialitat editen
    el calendari directament."""
    profs = _profs(all_professional_options or professional_options)
    st.markdown("##### Ajustos ràpids (sense solver)")
    st.caption(
        "Tot s'aplica a l'instant, sense recalcular res: **absència** i "
        "**guàrdia** (amb postguàrdia) cobreixen els llocs que queden buits "
        "amb el company vàlid amb **menys càrrega del mes** (proporcional a "
        "la jornada) — de la guàrdia, la tarda, la nit i l'endemà; **canvi "
        "puntual**, **peonada** i **presencialitat** "
        "només editen la casella que triïs. El solver només ho tindrà en "
        "compte si tornes a **Generar**."
    )
    _quick_add_absence(
        absences_path, guards_path, profs, year, month,
        professionals_path, pdf_output_dir, selected_months,
    )
    _quick_add_guard(
        absences_path, guards_path, profs, year, month,
        professionals_path, pdf_output_dir, selected_months,
    )
    _quick_add_assignment_change(profs, year, professionals_path, pdf_output_dir, selected_months)
    _quick_toggle_peonada(year, professionals_path, pdf_output_dir, selected_months)
    _quick_toggle_presentiality(year, professionals_path, pdf_output_dir, selected_months)
