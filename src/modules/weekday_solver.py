from pathlib import Path

from src.services.no_pres_weekdays import no_pres_weekday_days
from src.services.non_working_weekdays import (
    WEEKDAY_CODES_SET,
    non_working_weekdays_unavailability,
    reductions_from_non_working_weekdays,
)
from src.services.pres_weekdays import pres_weekday_days
from src.solver import build_and_solve_demo
from src.domain.constants import WEEKDAY_CODES
import pandas as pd

_WEEKDAY_CODE_BY_IDX = {idx: code for idx, code in enumerate(WEEKDAY_CODES)}


def _blocked_for_fixed(unavailability_df, absences_df):
    """Retorna (full_blocked, franja_blocked): conjunts de (prof, dia) i
    (prof, dia, franja) on el facultatiu NO està disponible, perquè les
    màquines fixes s'hi SALTIN (l'absència/indisponibilitat preval).

    - Absències (start_day..end_day): bloquegen el dia sencer.
    - Indisponibilitats: dia sencer si no porten franja; per franja si en porten."""
    full = set()
    franja = set()
    if unavailability_df is not None and not getattr(unavailability_df, "empty", True):
        _cols = set(getattr(unavailability_df, "columns", []))
        for r in unavailability_df.itertuples(index=False):
            pid = str(getattr(r, "professional_id", "") or "").strip().upper()
            day = str(getattr(r, "day", "") or "").strip()
            if not pid or not day:
                continue
            fr = str(getattr(r, "franja", "") or "").strip().upper() if "franja" in _cols else ""
            if fr in ("NAN", "NONE", "*"):  # NaN/buit → bloqueig de dia sencer
                fr = ""
            if fr:
                franja.add((pid, day, fr))
            else:
                full.add((pid, day))
    if absences_df is not None and not getattr(absences_df, "empty", True):
        for r in absences_df.itertuples(index=False):
            pid = str(getattr(r, "professional_id", "") or "").strip().upper()
            sd = str(getattr(r, "start_day", "") or "").strip()
            ed = str(getattr(r, "end_day", "") or "").strip() or sd
            if not pid or not sd:
                continue
            try:
                for d in pd.date_range(sd, ed):
                    full.add((pid, d.strftime("%Y-%m-%d")))
            except Exception:
                full.add((pid, sd))
    return full, franja


def _fixed_assignment_preassignments(
    calendar_slots: pd.DataFrame,
    fixed_assignments: dict[str, str],
    full_blocked=None,
    franja_blocked=None,
) -> pd.DataFrame:
    """Expand catalog-level fixed assignments into per-day preassignments.

    Per cada (slot_id → professional_id), genera una fila per cada fila de
    calendar_slots amb aquell slot_id. Es SALTA els (prof, dia[, franja])
    bloquejats: l'absència/indisponibilitat preval sobre la màquina fixa."""
    cols = ["professional_id", "day", "slot_id", "franja", "presentiality", "work_mode", "fixed"]
    if not fixed_assignments or calendar_slots is None or calendar_slots.empty:
        return pd.DataFrame(columns=cols)
    full_blocked = full_blocked or set()
    franja_blocked = franja_blocked or set()
    slot_col = calendar_slots["slot_id"].fillna("").astype(str).str.strip().str.upper()
    rows = []
    for slot_id, professional_id in fixed_assignments.items():
        pid = str(professional_id or "").strip().upper()
        mask = slot_col == slot_id
        if not pid or not mask.any():
            continue
        for _, cal_row in calendar_slots.loc[mask].iterrows():
            day = str(cal_row.get("day", ""))
            fr = str(cal_row.get("franja", "") or "").upper()
            if (pid, day) in full_blocked or (pid, day, fr) in franja_blocked:
                continue  # absència/indisponibilitat → no es força la fixació
            rows.append({
                "professional_id": professional_id,
                "day": day,
                "slot_id": slot_id,
                "franja": fr,
                "presentiality": str(cal_row.get("presentiality", "") or "").upper(),
                "work_mode": str(cal_row.get("work_mode", "") or "").upper(),
                "fixed": 1,
            })
    return pd.DataFrame(rows, columns=cols)


def _blank_or_upper(value) -> str:
    """Cel·la de text normalitzada: NaN/None/«nan»/«none» → ""."""
    if value is None or (isinstance(value, float) and value != value):
        return ""
    s = str(value).strip().upper()
    return "" if s in ("NAN", "NONE") else s


def _granular_fixed_preassignments(
    calendar_slots: pd.DataFrame,
    fixed_machines_df: pd.DataFrame,
    full_blocked=None,
    franja_blocked=None,
) -> pd.DataFrame:
    """Expandeix màquines fixes GRANULARS (professional, slot, weekday_name,
    franja) a preassignacions per dia. `weekday_name`/`franja` buit o "*" =
    qualsevol. Es SALTA els (prof, dia[, franja]) bloquejats: l'absència preval."""
    cols = ["professional_id", "day", "slot_id", "franja", "presentiality", "work_mode", "fixed"]
    if (fixed_machines_df is None or fixed_machines_df.empty
            or calendar_slots is None or calendar_slots.empty):
        return pd.DataFrame(columns=cols)
    full_blocked = full_blocked or set()
    franja_blocked = franja_blocked or set()
    cal = calendar_slots.copy()
    cal["_slot"] = cal["slot_id"].fillna("").astype(str).str.strip().str.upper()
    cal["_franja"] = cal["franja"].fillna("").astype(str).str.strip().str.upper()
    cal["_wd"] = (
        pd.to_datetime(cal["day"], errors="coerce").dt.weekday
        .map(_WEEKDAY_CODE_BY_IDX).fillna("")
    )
    rows = []
    for r in fixed_machines_df.itertuples(index=False):
        prof = _blank_or_upper(getattr(r, "professional_id", ""))
        slot = _blank_or_upper(getattr(r, "slot_id", ""))
        # Buit = «Tots els dies» / «Totes les franges» (l'editor ho desa
        # buit i pd.read_csv ho llegeix com a NaN).
        wd = _blank_or_upper(getattr(r, "weekday_name", ""))
        fr = _blank_or_upper(getattr(r, "franja", ""))
        if not prof or not slot:
            continue
        mask = cal["_slot"] == slot
        if wd and wd != "*":
            mask = mask & (cal["_wd"] == wd)
        if fr and fr != "*":
            mask = mask & (cal["_franja"] == fr)
        for _, cr in cal.loc[mask].iterrows():
            day = str(cr.get("day", ""))
            cfr = str(cr.get("franja", "") or "").upper()
            if (prof, day) in full_blocked or (prof, day, cfr) in franja_blocked:
                continue  # absència/indisponibilitat → no es força la fixació
            rows.append({
                "professional_id": prof,
                "day": day,
                "slot_id": slot,
                "franja": cfr,
                "presentiality": str(cr.get("presentiality", "") or "").upper(),
                "work_mode": str(cr.get("work_mode", "") or "").upper(),
                "fixed": 1,
            })
    return pd.DataFrame(rows, columns=cols)


def _split_review_fixed(
    fixed_assignments: dict[str, str], review_slots
) -> tuple[dict[str, str], dict[str, str]]:
    """Separa assignacions fixes de catàleg en (revisió, no-revisió).

    Les revisions amb assignee fix s'apliquen post-procés (fora del solver):
    així el solver no les veu i no esbiaixen els equilibris (presential_spread,
    quotes setmanals…). S'afegeixen directament al schedule final amb el
    facultatiu del catàleg. Els dies que el titular no hi és, la revisió sí
    que va al solver, que la dona a un altre elegible."""
    review_upper = {str(s).strip().upper() for s in (review_slots or ())}
    review_fixed = {
        sk.upper(): pid.upper()
        for sk, pid in (fixed_assignments or {}).items()
        if str(sk).strip().upper() in review_upper
    }
    machine_fixed = {
        sk: pid for sk, pid in (fixed_assignments or {}).items()
        if str(sk).strip().upper() not in review_fixed
    }
    return review_fixed, machine_fixed


def _slot_linked_ids_for_solver(common: dict) -> set:
    """Slot_ids que formen part d'alguna vinculació (primari o secundari).
    UNIÓ de les dues fonts: els derivats dels TEMPLATES (secundària NP del
    doblat, per (weekday, franja, slot)) i els del CATÀLEG (blocs globals de
    màquines vinculades, camp `linked_to`)."""
    from src.core.utils import normalize_slot as _norm_slot
    from src.services.slot_catalog import slot_linked_ids_from_templates
    ids: set = set(common.get("slot_secondary_ids", set()) or set())
    templates_path = Path("data/weekday/weekly_slot_templates.csv")
    if templates_path.exists() and templates_path.stat().st_size > 0:
        try:
            templates_df = pd.read_csv(templates_path)
            ids |= slot_linked_ids_from_templates(templates_df)
        except (OSError, pd.errors.EmptyDataError, pd.errors.ParserError):
            pass
    # normalize_slot: alinea amb les claus del solver (espais/guions → '_').
    return {_norm_slot(s) for s in ids}


def _links_by_wf_for_solver(weekday: dict, common: dict) -> dict:
    """Vinculacions PER (dia-setmana, franja) per al solver: dels TEMPLATES
    (`linked_to` per (weekday_name, franja, slot)) + les del CATÀLEG (legacy,
    globals → clau ('', '')). Permet que un grup estigui vinculat un dia/franja
    i no un altre. L'acoblament transitiu fa que la mateixa persona cobreixi
    tot el grup, sigui de la mida que sigui."""
    from src.core.utils import normalize_slot as _norm_slot
    from src.services.slot_catalog import slot_link_pairs_by_weekday_franja
    out: dict = {}
    templates_path = Path("data/weekday/weekly_slot_templates.csv")
    if templates_path.exists() and templates_path.stat().st_size > 0:
        try:
            templates_df = pd.read_csv(templates_path)
            out = {
                k: [(_norm_slot(a), _norm_slot(b)) for a, b in v]
                for k, v in slot_link_pairs_by_weekday_franja(templates_df).items()
            }
        except (OSError, pd.errors.EmptyDataError, pd.errors.ParserError):
            pass
    catalog_pairs = [
        (_norm_slot(p[0]), _norm_slot(p[1]))
        for p in (common.get("slot_links") or [])
    ]
    if catalog_pairs:
        out.setdefault(("", ""), []).extend(catalog_pairs)
    return out


def _review_assignee_blocks(
    unavailability: pd.DataFrame, absences: pd.DataFrame | None,
) -> tuple[set, list]:
    """Bloquejos del titular fix d'una revisió (post-procés), amb la MATEIXA
    semàntica que el solver aplica a la resta (`_add_unavailability_constraints`):
    una indisponibilitat bloqueja el dia sencer si no té franja, o només la
    seva franja (postguàrdia, torn bloquejat...) i, si en porta, només la seva
    presencialitat. Les absències bloquegen el dia sencer.

    Retorna (dies_sencers, [(pid, dia, franja, presencialitat)])."""
    full, _ = _blocked_for_fixed(None, absences)
    partial: list = []
    if unavailability is not None and not unavailability.empty:
        for r in unavailability.itertuples(index=False):
            pid = _blank_or_upper(getattr(r, "professional_id", ""))
            day = str(getattr(r, "day", "") or "").strip()
            if not pid or not day:
                continue
            fr = _blank_or_upper(getattr(r, "franja", ""))
            pres = _blank_or_upper(getattr(r, "presentiality", ""))
            if fr in ("", "*") and not pres:
                full.add((pid, day))
            else:
                partial.append((pid, day, "" if fr == "*" else fr, pres))
    return full, partial


def _review_assignee_blocked(blocks, pid: str, day: str, franja: str, pres: str) -> bool:
    full, partial = blocks
    if (pid, day) in full:
        return True
    franja, pres = _blank_or_upper(franja), _blank_or_upper(pres)
    return any(
        p == pid and d == day and (not f or f == franja) and (not pr or pr == pres)
        for p, d, f, pr in partial
    )


def solve_weekday(common: dict, weekday: dict, guard_preassignments=None,
                  stability_assignments=None,
                  prior_presential_counts: dict[str, int] | None = None,
                  warm_start_assignments=None) -> dict:
    # Preassignacions de l'USUARI (introduïdes manualment a la pestanya
    # de restriccions). El solver ha de preservar la seva presencialitat
    # tal com l'usuari l'ha definit — el flip presencial NO pot tocar-les.
    user_preassignments = weekday["preassignments"].copy()
    preassignments = user_preassignments.copy()

    if guard_preassignments is not None and not guard_preassignments.empty:
        preassignments = pd.concat(
            [preassignments, guard_preassignments],
            ignore_index=True
        )

    review_set = common.get("review_slots") or set()
    review_fixed, machine_fixed = _split_review_fixed(
        common.get("slot_fixed_assignments") or {}, review_set,
    )

    # Indisponibilitats (incloses non_working_weekdays). Es calculen ABANS de
    # les màquines fixes perquè aquestes s'hi puguin saltar: l'absència preval.
    unavailability = weekday["unavailability"].copy()
    extra_unav = non_working_weekdays_unavailability(
        common["professionals"], weekday["calendar_slots"],
    )
    if not extra_unav.empty:
        unavailability = pd.concat([unavailability, extra_unav], ignore_index=True)
    # Elegibilitat per torn (dilluns tarda, dijous matí…): indisponibilitat
    # de franja, DURA, i les màquines fixes i la roda se la salten.
    from src.services.non_working_weekdays import blocked_shifts_unavailability
    shift_unav = blocked_shifts_unavailability(
        common.get("blocked_shifts"), weekday["calendar_slots"],
    )
    if not shift_unav.empty:
        unavailability = pd.concat([unavailability, shift_unav], ignore_index=True)

    # Calendari per al solver: SENSE les files de revisió amb titular fix
    # (s'afegeixen post-procés al schedule final), LLEVAT dels dies que el
    # titular no hi és (absència, postguàrdia, torn bloquejat): aquelles les
    # cobreix el solver amb un altre elegible i només queden SENSE COBRIR si
    # ningú no la pot fer.
    review_blocks = _review_assignee_blocks(unavailability, common.get("absences"))
    calendar_for_solver = weekday["calendar_slots"]
    owner_rows = pd.Series(False, index=getattr(calendar_for_solver, "index", None))
    if review_fixed and calendar_for_solver is not None and not calendar_for_solver.empty:
        owner_rows = pd.Series([
            r.slot_id in review_fixed and not _review_assignee_blocked(
                review_blocks, review_fixed[r.slot_id], str(r.day), r.franja, r.presentiality,
            )
            for r in calendar_for_solver.assign(
                slot_id=calendar_for_solver["slot_id"].fillna("").astype(str).str.strip().str.upper(),
                franja=calendar_for_solver.get("franja", ""),
                presentiality=calendar_for_solver.get("presentiality", ""),
            ).itertuples(index=False)
        ], index=calendar_for_solver.index)
        calendar_for_solver = calendar_for_solver.loc[~owner_rows].copy()

    # Dies/franges bloquejats (absències + indisponibilitats): les màquines
    # fixes NO es forcen aquells dies/franges — l'absència/indisponibilitat preval.
    _full_blocked, _franja_blocked = _blocked_for_fixed(
        unavailability, common.get("absences"),
    )

    fixed = _fixed_assignment_preassignments(
        calendar_for_solver, machine_fixed, _full_blocked, _franja_blocked,
    )
    if not fixed.empty:
        preassignments = pd.concat([preassignments, fixed], ignore_index=True)

    # Màquines fixes GRANULARS (per dia de la setmana + franja), respectant
    # també absències/indisponibilitats.
    granular_fixed = _granular_fixed_preassignments(
        calendar_for_solver, weekday.get("fixed_machines"),
        _full_blocked, _franja_blocked,
    )
    if not granular_fixed.empty:
        preassignments = pd.concat([preassignments, granular_fixed], ignore_index=True)

    # Roda d'assignació (restricció TOVA): torns rotatoris per activitat.
    # NO es fixa res: el solver segueix el torn amb una penalització alta
    # si el trenca (mai fa el model infactible). Les preassignacions
    # existents (usuari / màquines fixes) prevalen: si ja hi ha una fila
    # per (dia, slot), la roda no hi opina.
    from src.services.wheel_assignments import (
        expand_wheel_preassignments,
        wheel_members_by_day_slot,
    )
    # A més d'absències, el torn SALTA qui ja està ocupat per una màquina
    # FIXA aquell dia/franja (si no, la preferència naixeria impossible i
    # el torn es perdria aleatòriament en lloc de passar al següent).
    _wheel_blocked = set(_franja_blocked or set())
    if not preassignments.empty:
        for _pr in preassignments.itertuples(index=False):
            _pfr = str(getattr(_pr, "franja", "") or "").strip().upper()
            _pid = str(_pr.professional_id).strip().upper()
            _pday = str(_pr.day)
            if _pfr:
                _wheel_blocked.add((_pid, _pday, _pfr))
            else:
                _wheel_blocked.add((_pid, _pday, "MATI"))
                _wheel_blocked.add((_pid, _pday, "TARDA"))
    wheel_rows = expand_wheel_preassignments(
        calendar_for_solver, common["professionals"],
        _full_blocked, _wheel_blocked,
        previous_schedule=common.get("previous_year_schedule"),
    )
    # Integrants de cada roda (DUR al solver): aquells dies, ningú de fora
    # de la roda pot fer l'activitat. Clau amb l'slot normalitzat (sk[2]).
    from src.domain.slot_norm import normalize_slot
    wheel_members = {
        (day, normalize_slot(slot)): members
        for (day, slot), members in wheel_members_by_day_slot(
            calendar_for_solver, common["professionals"],
        ).items()
    }
    if not preassignments.empty:
        _taken = {
            (str(r.day), str(r.slot_id).strip().upper())
            for r in preassignments.itertuples(index=False)
        }
        if not wheel_rows.empty:
            wheel_rows = wheel_rows[
                ~wheel_rows.apply(
                    lambda r: (str(r["day"]), str(r["slot_id"]).strip().upper()) in _taken,
                    axis=1,
                )
            ]
        _taken_norm = {(day, normalize_slot(slot)) for day, slot in _taken}
        wheel_members = {k: v for k, v in wheel_members.items() if k not in _taken_norm}

    # NOTA: l'antiga restriccio `allowed_areas` (llocs on treballa
    # cada facultatiu) s'ha eliminat: era redundant amb l'ELEGIBILITAT
    # — de fet es traduia a files allowed=0 d'aquesta mateixa taula.
    effective_eligibility = (
        common["eligibility"].copy()
        if common.get("eligibility") is not None
        else pd.DataFrame(columns=["professional_id", "slot_id", "allowed"])
    )

    # Reduccions: derivades de non_working_weekdays (MON-FRI).
    # Cada dia setmanal no laborable = 20% reducció sobre la setmana laboral.
    reductions = reductions_from_non_working_weekdays(
        common["professionals"], WEEKDAY_CODES_SET, days_in_week=5,
    )

    # Totes les revisions, també les fixes: els dies que el titular no hi és
    # en surten files al solver i s'han de tractar com a revisió.
    review_for_solver = set(review_set)
    # Activitats obligatòriament presencials, normalitzades igual que les
    # claus del solver (espais/guions → '_').
    from src.core.utils import normalize_slot as _norm_ap
    always_pres_for_solver = {
        _norm_ap(s) for s in (common.get("always_presential_slots") or set())
    }

    # Mapa de dies NP-only per facultatiu (per al penal tou
    # `_add_no_pres_weekday_soft`): expandeix els codis MON..SUN als
    # dies concrets del calendari.
    no_pres_weekday_map = no_pres_weekday_days(
        common["professionals"], weekday["calendar_slots"],
    )
    pres_weekday_map = pres_weekday_days(
        common["professionals"], weekday["calendar_slots"],
    )

    data = {
        "professionals": common["professionals"],
        "eligibility": effective_eligibility,
        "reductions": reductions,
        "calendar_slots": calendar_for_solver,
        "unavailability": unavailability,
        "preassignments": preassignments,
        "day_info": weekday["day_info"],
        "absences": common.get("absences", pd.DataFrame()),
        "comite": common.get("comite", pd.DataFrame()),
        "planning_rules": common.get("planning_rules"),
        # Vinculacions PER (dia-setmana, franja) del TEMPLATE + catàleg legacy
        # (global, clau ('', '')). Un grup pot estar vinculat un dia i no un
        # altre.
        "links_by_wf": _links_by_wf_for_solver(weekday, common),
        # Slots a excloure de peonades (vinculats: tant primari com
        # secundari) — unió del catàleg (legacy) i del template (font
        # actual). El filtre s'aplica a `_add_peonada_monthly_cap`.
        "slot_secondary_ids": _slot_linked_ids_for_solver(common),
        # Warm-start opcional: calendari anterior per sembrar el solver
        # (hints, sense penalització) i millorar-lo en lloc de recomençar.
        "warm_start_assignments": warm_start_assignments,
        "review_slots": review_for_solver,
        "slot_area": {
            _norm_ap(k): v for k, v in (common.get("slot_area") or {}).items()
        },
        "slot_activity": {
            _norm_ap(k): v for k, v in (common.get("slot_activity") or {}).items()
        },
        # Activitats obligatòriament presencials (catàleg): el solver no
        # les pot passar a no-presencials per quadrar l'equilibri.
        "always_presential_slots": always_pres_for_solver,
        "presential_tolerance": common.get("presential_tolerance", 0),
        "peonada_cap": common.get("peonada_cap", 3),
        "prior_presential_counts": prior_presential_counts or {},
        "prior_no_presential_counts": common.get("prior_no_presential_counts") or {},
        # Acumulat del TOTAL (peonades incloses) dels mesos anteriors de la
        # tanda (per a l'equitat acumulada del total a core.py).
        "prior_total_machine_counts": common.get("prior_total_machine_counts") or {},
        # Quotes justes dels mesos anteriors (target acumulat sense fer
        # recuperar les absències d'aquells mesos).
        "prior_presential_targets": common.get("prior_presential_targets"),
        "prior_total_machine_targets": common.get("prior_total_machine_targets"),
        "prior_peonada_counts": common.get("prior_peonada_counts") or {},
        "prior_review_counts": common.get("prior_review_counts") or {},
        "prior_review_targets": common.get("prior_review_targets"),
        "prior_night_counts": common.get("prior_night_counts") or {},
        "prior_night_targets": common.get("prior_night_targets"),
        # Subset 'manual' (només les introduïdes per l'usuari) per al filtre
        # del flip al solver. Les autogenerades (guards, fix-catàleg) sí que
        # poden flipar.
        "user_preassignments": user_preassignments,
        "slot_fixed_assignments": machine_fixed,
        "no_pres_weekday_map": no_pres_weekday_map,
        "pres_weekday_map": pres_weekday_map,
        # Roda d'assignació: preferències TOVES (dia, slot, franja → prof).
        "wheel_preferences": wheel_rows,
        "wheel_members": wheel_members,
    }

    result_text, schedule_rows, metrics_rows = build_and_solve_demo(
        data,
        stability_assignments=stability_assignments,
    )

    # Post-procés: afegir al schedule les revisions amb assignee fix els dies
    # que el titular hi és (la resta ja les ha cobert el solver).
    if owner_rows.any():
        cal_full = weekday["calendar_slots"]
        for _, cal_row in cal_full.loc[owner_rows].iterrows():
            slot_id = str(cal_row.get("slot_id", "") or "").strip().upper()
            schedule_rows.append([
                str(cal_row.get("day", "")),
                str(cal_row.get("franja", "") or ""),
                slot_id,
                review_fixed[slot_id],
                str(cal_row.get("presentiality", "") or ""),
                str(cal_row.get("work_mode", "") or ""),
                0,  # is_flipped: revisions fixes mai són flipades
            ])

    return {
        "ok": bool(schedule_rows),
        "text": result_text,
        "schedule": schedule_rows,
        "metrics": metrics_rows,
    }
