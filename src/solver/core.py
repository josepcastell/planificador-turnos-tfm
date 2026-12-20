"""CP-SAT model orchestrator: glues preprocessing, constraints, objectives, extract."""

import datetime as _dt
import os

from ortools.sat.python import cp_model
import pandas as pd


def _solver_int_env(name: str, default: int) -> int:
    """Llegeix un enter d'una variable d'entorn; fallback al per defecte si
    no hi és o no és vàlida (>0)."""
    try:
        value = int(os.environ.get(name, ""))
        return value if value > 0 else default
    except (TypeError, ValueError):
        return default

from src.core.utils import normalize_slot
from src.domain.constants import (
    GUARDS_RESERVED_SLOT_IDS,
    QUOTA_EXEMPT_PROFESSIONALS,
    SOLVER_WEIGHTS,
    WEEKDAY_CODES,
    WEEKDAY_LABELS,
)
from src.solver.constraints import (
    _add_coverage_constraints,
    _add_daily_compat_constraints,
    _add_double_shift_grouping,
    _add_eligibility_hard,
    _add_fallback_eligibility_hard,
    _add_flip_target_cap,
    _add_presence_mode_constraints,
    _add_preassignment_constraints,
    _add_review_continuity,
    _add_structural_coupling,
    _add_unavailability_constraints,
    _add_wheel_membership_constraints,
    _build_decision_variables,
    _build_machine_term_specs,
    _links_for_daykey,
    _slot_groups_from_pairs,
)
from src.solver.extract import _extract_solution
from src.solver.normalize import _make_slot_key, _normalize_slots_df, _norm_set
from src.solver.objectives import (
    _add_comite_preferred_machine_terms,
    _add_fallback_usage_penalty,
    _add_guard_morning_telework_terms,
    _add_facultatiu_targets,
    _add_no_pres_weekday_soft,
    _add_peonada_monthly_cap,
    _add_pres_weekday_soft,
    _add_presentiality_balance,
    _add_night_balance,
    _add_review_balance,
    _add_stability_terms,
    _add_tc_rm_balance,
    _add_ordinary_machine_balance,
    _add_weekly_soft_terms,
)
from src.solver.preprocessing import (
    _add_missing_slots_from_preassignments,
    _prepare_reductions_df,
    _stability_by_slot,
    _usable_preassignments,
    expand_comite_to_days,
)


def _compute_capacity_pct(reductions_df, professionals, unique_days):
    """Percentatge de jornada per (facultatiu, dia) i la mitjana per
    facultatiu, derivats de les reduccions de jornada. Sense reduccions,
    tothom queda al 100%."""
    capacity_pct_by: dict[tuple[str, str], int] = {}
    if not reductions_df.empty:
        day_timestamps = {d: pd.Timestamp(d) for d in unique_days}
        reductions_by_prof: dict[str, list] = {}
        for r in reductions_df.itertuples(index=False):
            reductions_by_prof.setdefault(r.professional_id, []).append(r)
        for p in professionals:
            prof_reds = reductions_by_prof.get(p, [])
            for d in unique_days:
                if not prof_reds:
                    capacity_pct_by[(p, d)] = 100
                    continue
                day_dt = day_timestamps[d]
                reduction = 0
                for r in prof_reds:
                    if r.start_day <= day_dt <= r.end_day:
                        rp = int(r.reduction_pct)
                        if rp > reduction:
                            reduction = rp
                capacity_pct_by[(p, d)] = max(0, 100 - reduction)
    else:
        for p in professionals:
            for d in unique_days:
                capacity_pct_by[(p, d)] = 100
    average_capacity_pct = {
        p: (sum(capacity_pct_by[(p, d)] for d in unique_days) // len(unique_days)
            if unique_days else 100)
        for p in professionals
    }
    return capacity_pct_by, average_capacity_pct


# Reasons d'indisponibilitat que NO redueixen la quota SETMANAL ni la
# capacitat d'equitat (es coordinen amb la jornada o, en el cas del dia de
# GUÀRDIA, al matí hi ha l'objectiu tou de teletreball que pot no complir-se,
# així que no es descompta). La POSTGUÀRDIA NO hi és: és un dia buit del tot
# (ni PRES ni NP) i per tant compta com a absència real.
_QUOTA_NEUTRAL_REASONS = {
    "non_working_weekday", "guardia_day_tarda",
}


def _classify_unavailable_days(unavailability_df, professionals):
    """Classifica les indisponibilitats per facultatiu:

    - `absent_days_by_prof`: dies NO disponibles (cap activitat) que rebaixen
      tant la QUOTA SETMANAL com la CAPACITAT EFECTIVA d'equitat. Inclou
      absències reals, reforços I POSTGUÀRDIES (la postguàrdia és un dia buit:
      ni PRES ni NP). EXCLOU els quota-neutral (`non_working_weekday`,
      coordinat amb la jornada; `guardia_day_tarda`, el dia de guàrdia, que al
      matí té l'objectiu tou de teletreball que pot no complir-se).
    - `guard_prof_days`: (prof, dia) amb guàrdia, per a l'objectiu tou de
      teletreball al matí."""
    absent: dict[str, set] = {p: set() for p in professionals}
    guard_prof_days: set[tuple[str, str]] = set()
    if unavailability_df is None or unavailability_df.empty:
        return absent, guard_prof_days
    has_reason = "reason" in unavailability_df.columns
    # Franges bloquejades (per a totes les presencialitats) de cada dia: si
    # les tres hi són, el dia és buit del tot. Així entra la postguàrdia,
    # que la capa d'indisponibilitats escriu com a MATI + TARDA + NIT.
    franges_blocked: dict = {}
    for row in unavailability_df.itertuples(index=False):
        pid = row.professional_id
        if pid not in absent:
            continue
        day = str(row.day)
        reason = str(getattr(row, "reason", "") or "") if has_reason else ""
        if reason == "guardia_day_tarda":
            guard_prof_days.add((pid, day))
        if reason in _QUOTA_NEUTRAL_REASONS:
            continue
        # Bloqueig PARCIAL (només una franja): l'altra franja del dia segueix
        # sent assignable i ha de seguir comptant a quota/capacitat. Només
        # els bloquejos de DIA SENCER (franja buida) són absències reals.
        franja_val = str(getattr(row, "franja", "") or "").strip().upper()
        if franja_val not in {"", "NAN", "NONE"}:
            pres_val = str(getattr(row, "presentiality", "") or "").strip().upper()
            if pres_val in {"", "NAN", "NONE"}:
                fr_set = franges_blocked.setdefault((pid, day), set())
                fr_set.add(franja_val)
                if {"MATI", "TARDA", "NIT"} <= fr_set:
                    absent[pid].add(day)
            continue
        absent[pid].add(day)  # absència → dia sencer no disponible
    return absent, guard_prof_days


def _compute_effective_capacity_pct(professionals, unique_days, working_map,
                                    capacity_pct_by, absent_days_by_prof):
    """% de capacitat EFECTIVA per facultatiu per a l'equitat: mitjana de la
    jornada (`capacity_pct`) sobre TOTS els dies laborables del mes, comptant
    0 els dies no disponibles (absències + reforços + postguàrdies). El
    denominador és el nombre total de dies laborables, perquè un facultatiu
    absent/de postguàrdia surti amb capacitat proporcionalment menor i, per
    tant, un target d'equitat més baix."""
    n_working = sum(1 for d in unique_days if working_map.get(d, 1) == 1) or 1
    return {
        p: sum(
            capacity_pct_by[(p, d)]
            for d in unique_days
            if working_map.get(d, 1) == 1 and d not in absent_days_by_prof[p]
        ) // n_working
        for p in professionals
    }


def _hint_all(model, values) -> None:
    """Hint COMPLET: el valor de totes les variables del model."""
    model.ClearHints()
    for idx, val in enumerate(values):
        model.AddHint(model.get_int_var_from_proto_index(idx), val)


def _check_fragile_hard(model, solver, fragile, total_budget, log):
    """Comprova les dures «fràgils» (H5/H7) ABANS dels trams i les deixa
    fixades. `fragile` és {literal: nom}: cada literal activa la seva dura.

    Abans s'hi feien servir «assumptions» de CP-SAT perquè, si el model era
    infactible, digués quina dura en tenia la culpa. Però amb assumptions
    CP-SAT cerca amb UN SOL fil (ignora PAC3_SOLVER_WORKERS): els trams no
    arribaven a l'òptim i, p. ex., una màquina fixa «tots els dies» la
    feien altres alguns dies. Ara es minimitza quantes n'hi ha de
    relaxades: si l'òptim és 0, es fixen i els trams cerquen en paral·lel;
    si no, aquelles són les culpables.

    Retorna (culpables, possibles, status): `culpables` no buida vol dir
    model infactible per aquelles dures; `possibles`, les que la cerca no ha
    pogut complir sense arribar a provar-ho (per al missatge si després el
    tram 1 és infactible)."""
    if not fragile:
        return [], [], cp_model.OPTIMAL
    model.Minimize(sum(1 - lit for lit in fragile))
    solver.parameters.max_time_in_seconds = max(5.0, 0.05 * total_budget)
    status = solver.Solve(model)
    log(f"\n[Dures fràgils H5/H7]  status={solver.StatusName(status)}")
    broken = []
    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        broken = [name for lit, name in fragile.items() if not solver.Value(lit)]
    if broken and status == cp_model.OPTIMAL:
        log("  · no es poden complir: " + "; ".join(broken))
        return broken, broken, cp_model.INFEASIBLE
    if status == cp_model.INFEASIBLE:
        return [], [], status
    for lit in fragile:
        model.Add(lit == 1)
    return [], broken, status


def _restore_solution(model, solver, values) -> int:
    """Torna a posar al solver una solució desada (valors de TOTES les
    variables del model): les fixa amb hints i resol, cosa que és immediata.
    És factible perquè compleix totes les restriccions, inclosos els
    bloquejos dels trams anteriors."""
    _hint_all(model, values)
    solver.parameters.fix_variables_to_their_hinted_value = True
    solver.parameters.max_time_in_seconds = 60.0
    try:
        return solver.Solve(model)
    finally:
        solver.parameters.fix_variables_to_their_hinted_value = False


def _solve_tiers(model, solver, tier_terms, x, total_budget,
                 tier_budget_frac, tier_slack, log):
    """Resol el model de forma LEXICOGRÀFICA, tram a tram: minimitza cada
    tram, registra els seus termes, bloqueja el seu valor (≤ millor +
    slack) i passa al següent amb warm-start de la solució anterior.

    Si un tram posterior no troba cap solució dins del temps (UNKNOWN), es
    torna a provar partint de la solució COMPLETA del tram anterior (que ja
    és factible) i, si tampoc, es recupera aquesta: abans es llençava i no
    sortia cap calendari, tot i tenir-ne un de vàlid.
    Retorna l'status del darrer Solve (o None si no hi ha cap tram)."""
    status = None
    best = None  # (tram, valors de totes les variables)
    full_hint = False  # passa a True si un tram ha necessitat el hint complet
    n_tiers = len(tier_terms)
    log("\n" + "=" * 60)
    log("SOLVER tier-by-tier breakdown")
    log("=" * 60)
    # El temps que un tram no gasta (acaba OPTIMAL abans d'hora) passa al
    # SEGÜENT: l'equitat del total (tram 3) aprofita el que deixen els dos
    # primers, i el darrer el que deixa el tram 3. Abans es perdia.
    unused = 0.0
    for i, (tier_name, terms) in enumerate(tier_terms):
        expr = sum(var * w for var, w in terms)
        model.Minimize(expr)
        limit = max(5.0, total_budget * tier_budget_frac[i]) + unused
        solver.parameters.max_time_in_seconds = limit
        status = solver.Solve(model)
        unused = max(0.0, limit - solver.WallTime())
        if status == cp_model.UNKNOWN and best is not None:
            # Només amb les x de hint, CP-SAT ha de reconstruir la resta de
            # variables i pot esgotar el temps sense cap solució. Amb el hint
            # complet en té una des del primer instant. (No es fa sempre: en
            # els casos normals canviaria els desempats.)
            log(f"\n[Tram {i+1}: {tier_name}]  sense solució en {limit:.0f} s; "
                "es torna a provar partint de la solució anterior")
            _hint_all(model, best[1])
            solver.parameters.max_time_in_seconds = limit
            status = solver.Solve(model)
            # El model és dels grossos: els trams següents ja comencen amb
            # el hint complet (si no, cadascun perdria el seu temps abans).
            full_hint = True
        log(f"\n[Tram {i+1}: {tier_name}]  status={solver.StatusName(status)}  "
            f"obj={solver.ObjectiveValue() if status in (cp_model.OPTIMAL, cp_model.FEASIBLE) else 'N/A'}")
        if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            for _v, _w in terms:
                try:
                    _name = _v.Name() if hasattr(_v, "Name") else str(_v)
                    log(f"  · {_name} = {solver.Value(_v)}  (pes {_w:,})")
                except Exception:
                    pass
        if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            if best is not None and status != cp_model.INFEASIBLE:
                restored = _restore_solution(model, solver, best[1])
                if restored in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                    status = restored
                    log(f"\nAVÍS: el tram {i+1} ({tier_name}) no ha trobat cap "
                        f"solució en {limit:.0f} s; es fa servir la del tram "
                        f"{best[0]+1}. Amb més temps per mes, l'equilibri "
                        "sortirà més afinat.")
            break
        best = (i, list(solver.ResponseProto().solution))
        if i < n_tiers - 1 and status == cp_model.FEASIBLE:
            log(f"  (tram {i+1} sense provar l'òptim dins del temps: el seu "
                "valor queda com a sostre per als trams següents)")
        if i < n_tiers - 1:
            tier_value = sum(w * solver.Value(var) for var, w in terms)
            model.Add(expr <= tier_value + tier_slack)
            if full_hint:
                _hint_all(model, best[1])
            else:
                model.ClearHints()
                for _key, _var in x.items():
                    model.AddHint(_var, solver.Value(_var))
    return status


def _log_per_professional_summary(log, solver, real_professionals,
                                  presential_counts, peonada_vars, x,
                                  slot_keys, review_slots):
    """Escriu al log el resum PRES / NORMAL / Peonades / Ordinàries / Total
    per facultatiu, al final del darrer tram resolt."""
    log("\n" + "=" * 60)
    log("RESUM per facultatiu (al final del darrer tram)")
    log("=" * 60)
    log(f"{'Facultatiu':<12}{'PRES':>6}{'NORMAL':>8}{'Peo':>6}"
        f"{'ORD':>6}{'Total':>7}")
    review_norm = _norm_set(review_slots)
    for p in real_professionals:
        pres = solver.Value(presential_counts[p]) if p in presential_counts else 0
        peo = sum(solver.Value(pn) for (pp, _sk), pn in peonada_vars.items() if pp == p)
        total = sum(solver.Value(x[p, sk]) for sk in slot_keys)
        # ORD = total assignacions − peonades − revisions − guàrdies
        rev = sum(
            solver.Value(x[p, sk]) for sk in slot_keys
            if str(sk[2]).strip().upper() in review_norm
        )
        guard = sum(
            solver.Value(x[p, sk]) for sk in slot_keys
            if str(sk[2]).strip().upper() in GUARDS_RESERVED_SLOT_IDS
        )
        ordin = total - peo - rev - guard
        normal = ordin - pres  # NO_PRES NORMAL (excloent peonades)
        log(f"{p:<12}{pres:>6}{normal:>8}{peo:>6}{ordin:>6}{total:>7}")


_REPORT_MAX_DAYS = 12


def _group_into_units(keys, blocks) -> list:
    """Agrupa les slot_keys en ACTIVITATS que necessiten persones diferents:
    cada bloc vinculat és una sola activitat (una persona el pot cobrir
    sencer, com a `_add_daily_compat_constraints`); la resta, cada posició."""
    block_of = {s: i for i, block in enumerate(blocks) for s in block}
    units: dict = {}
    for sk in keys:
        sid = str(sk[2])
        uid = ("bloc", block_of[sid]) if sid in block_of else ("slot", sk)
        units.setdefault(uid, []).append(sk)
    return list(units.values())


def _unit_label(unit) -> str:
    return " + ".join(dict.fromkeys(str(sk[2]) for sk in unit))


def _is_presential_unit(unit) -> bool:
    return any(str(sk[3]).strip().upper() == "PRESENCIAL" for sk in unit)


def _availability_deficits(
    keys_by_day, professionals, unavailability_df,
    review_slots=None, links_by_wf=None, unlimited_professionals=None,
    presence_mode_by_prof=None, optional_slot_keys=None,
) -> dict:
    """Dies on les activitats demanen més facultatius dels que queden un
    cop aplicades les absències, guàrdies i indisponibilitats: és el motiu
    habitual de les activitats SENSE COBRIR. Compara una demanda MÍNIMA amb
    una oferta OPTIMISTA, amb les mateixes regles que
    `_add_daily_compat_constraints`:

      · per franja (matí/tarda/nit): 1 activitat per persona;
      · per dia: 1 activitat PRESENCIAL per persona (la nit no hi compta);
      · un bloc vinculat compta com una activitat; les revisions i les
        posicions opcionals del doblatge condicional no compten.

    Com que la demanda és un mínim i l'oferta un màxim, cada dia que surt
    té el dèficit segur. Abans es comptava cada slot per separat: sortien
    dies que en realitat quadraven i, amb el límit de línies, amagaven els
    que fallaven de debò.

    Un comodí (facultatiu 'unlimited') que pot fer presencial absorbeix
    qualsevol dèficit: llavors no hi ha res segur a dir. Si només fa no
    presencial, absorbeix les NP de cada franja però no les presencials.

    Retorna {dia: "(Dimecres, presencials): calen almenys 4 facultatius
    (…) i només 3 de disponibles (no disponibles: …)"}."""
    comodins = {str(p).strip().upper() for p in (unlimited_professionals or ())}
    modes = {
        str(p).strip().upper(): str(m).strip().upper()
        for p, m in (presence_mode_by_prof or {}).items()
    }
    if any(modes.get(c) != "NO_PRESENCIAL" for c in comodins):
        return {}
    review_set = _norm_set(review_slots)
    optional = set(optional_slot_keys or ())
    # Bloquejos per (professional, dia): {"ALL"} = dia sencer; o franges.
    blocked: dict = {}
    if unavailability_df is not None and not unavailability_df.empty:
        has_franja = "franja" in unavailability_df.columns
        has_pres = "presentiality" in unavailability_df.columns
        for row in unavailability_df.itertuples(index=False):
            pres = str(getattr(row, "presentiality", "") or "").strip().upper() if has_pres else ""
            if pres and pres not in ("", "NAN", "NONE"):
                continue  # bloqueig parcial per presencialitat: oferta optimista
            pid = str(getattr(row, "professional_id", "") or "").strip().upper()
            day = str(getattr(row, "day", "") or "").strip()
            fr = str(getattr(row, "franja", "") or "").strip().upper() if has_franja else ""
            if fr in ("NAN", "NONE"):
                fr = ""
            blocked.setdefault((pid, day), set()).add(fr or "ALL")

    reals = [
        str(p).strip().upper() for p in professionals
        if str(p).strip().upper() not in {"NONE", ""} | comodins
    ]
    deficits = {}
    for day in sorted(keys_by_day):
        try:
            wd_idx = _dt.date.fromisoformat(str(day)).weekday()
        except ValueError:
            continue
        keys = [
            sk for sk in keys_by_day[day]
            if sk not in optional and str(sk[2]).strip().upper() not in review_set
        ]
        # Candidats (dèficit, etiqueta, activitats, no disponibles); el
        # primer és el límit diari de presencials.
        # Fora del dia: dia sencer o matí i tarda bloquejats (postguàrdia):
        # no poden fer cap presencial diürna.
        fora_dia = [
            p for p in reals
            if blocked.get((p, day), set()) & {"ALL"}
            or {"MATI", "TARDA"} <= blocked.get((p, day), set())
        ]
        candidates = [[0, "presencials", [], fora_dia]]
        for fr in ("MATI", "TARDA", "NIT"):
            blocks = _slot_groups_from_pairs(
                _links_for_daykey(links_by_wf, WEEKDAY_CODES[wd_idx], fr)
            )
            units = _group_into_units(
                [sk for sk in keys if str(sk[1]).strip().upper() == fr], blocks,
            )
            pres_units = [u for u in units if _is_presential_unit(u)]
            if fr != "NIT":  # la nit no compta al límit diari de presencials
                candidates[0][2].extend(pres_units)
            fora = [p for p in reals if blocked.get((p, day), set()) & {"ALL", fr}]
            # Un comodí NP-only absorbeix les NP de la franja.
            candidates.append([0, fr.title(), pres_units if comodins else units, fora])
        for cand in candidates:
            cand[0] = len(cand[2]) - (len(reals) - len(cand[3]))
        deficit, label, units, fora = max(candidates, key=lambda c: c[0])
        if deficit <= 0:
            continue
        deficits[day] = (
            f"({WEEKDAY_LABELS[wd_idx]}, {label}): calen almenys "
            f"{len(units)} facultatius ({', '.join(_unit_label(u) for u in units)}) "
            f"i només {len(reals) - len(fora)} de disponibles"
            + (f" (no disponibles: {', '.join(sorted(fora))})" if fora else "")
        )
    return deficits


def _availability_problem_report(keys_by_day, professionals, unavailability_df,
                                 **kwargs) -> str:
    """Informe per al log dels dies amb dèficit segur de facultatius
    (vegeu `_availability_deficits`, que rep els mateixos arguments)."""
    deficits = _availability_deficits(
        keys_by_day, professionals, unavailability_df, **kwargs,
    )
    lines = [f"  · {day} {why}" for day, why in deficits.items()]
    if not lines:
        return ""
    if len(lines) > _REPORT_MAX_DAYS:
        lines = lines[:_REPORT_MAX_DAYS] + [
            f"  · … i {len(lines) - _REPORT_MAX_DAYS} dies més amb el mateix problema"
        ]
    return (
        "PROBLEMA LOCALITZAT — dies on les activitats demanen més "
        "facultatius dels que hi ha (absències/guàrdies/indisponibilitats). "
        "Normalment cada facultatiu fa 1 activitat per franja i 1 de "
        "presencial al dia (les vinculades compten com una i les revisions "
        "no compten); aquests dies algú n'ha d'assumir més d'una:\n"
        + "\n".join(lines)
        + "\nSolucions, per a cada dia: treure-hi una activitat (franja o "
        "puntual), vincular-ne dues perquè les faci la mateixa persona, "
        "revisar les absències/guàrdies del dia, o afegir-hi facultatius."
    )


def _infeasibility_message(culpables) -> str:
    """Missatge explicatiu quan el model és infactible: assenyala les
    restriccions dures fràgils (H5/H7) implicades (`culpables`, noms). La
    manca de facultatius ja no hi arriba: aquelles activitats queden SENSE
    COBRIR."""
    parts = []
    culpables = [c for c in (culpables or []) if c]
    if culpables:
        parts.append(
            "Model infactible. Restricció(ns) dura(es) implicada(es): "
            + "; ".join(culpables)
            + ". Reviseu si hi ha parells vinculats o revisions que "
            "xoquen amb indisponibilitats."
        )
    else:
        # La falta de gent, les absències, el mode de presència i les
        # exclusions ja no poden fer-lo infactible (l'activitat queda SENSE
        # COBRIR): el que queda són límits durs com el de peonades.
        parts.append(
            "Model infactible per un límit dur (p. ex. el màxim de peonades "
            "del mes) que xoca amb les preassignacions o els canvis "
            "manuals. No és per falta de facultatius: aquelles activitats "
            "sortirien SENSE COBRIR."
        )
    return "\n".join(parts)


def build_and_solve_demo(data: dict, stability_assignments=None):
    # ── Prepare inputs ────────────────────────────────────────────────────────
    professionals_df = data["professionals"].copy()
    slots_df = _normalize_slots_df(data["calendar_slots"].copy())
    unavailability_df = data["unavailability"].copy()
    preassignments_df = data["preassignments"].copy()
    eligibility_df = data["eligibility"].copy()
    day_info_df = data["day_info"].copy()
    reductions_df = data.get("reductions", pd.DataFrame()).copy()

    eligibility_df["slot_id"] = eligibility_df["slot_id"].apply(normalize_slot)
    if not preassignments_df.empty and "slot_id" in preassignments_df.columns:
        preassignments_df["slot_id"] = preassignments_df["slot_id"].apply(normalize_slot)
    slots_df = _add_missing_slots_from_preassignments(slots_df, preassignments_df)

    professionals = professionals_df["professional_id"].astype(str).tolist()
    real_professionals = [p for p in professionals if p != "NONE"]
    fallback_professionals = set()
    presence_mode_by_prof = {}
    if "fallback" in professionals_df.columns:
        for row in professionals_df.itertuples(index=False):
            try:
                if int(getattr(row, "fallback", 0) or 0) == 1:
                    fallback_professionals.add(str(row.professional_id))
            except (TypeError, ValueError):
                pass
    if "presence_mode" in professionals_df.columns:
        for row in professionals_df.itertuples(index=False):
            mode = str(getattr(row, "presence_mode", "") or "").strip().upper()
            if mode in {"PRESENCIAL", "NO_PRESENCIAL"}:
                presence_mode_by_prof[str(row.professional_id)] = mode
    # NOTA: la restricció «el comodí (fallback/TLD) només fa
    # NO_PRESENCIAL» NO s'imposa automàticament. Si l'usuari la vol,
    # cal posar explicitament `presence_mode=NO_PRESENCIAL` a la fila
    # del comodí a la pestanya Facultatius. Així el solver l'aplica via
    # _add_presence_mode_constraints (linia mes avall). Sense aquesta
    # marca explícita, el TLD pot cobrir slots PRES si cal — el penal
    # de TLD_USAGE i la prioritat tier-1 ja fan que els regulars
    # l'agafin abans excepte com a últim recurs.
    reductions_df = _prepare_reductions_df(reductions_df, professionals)
    unique_days = sorted(slots_df["day"].astype(str).unique())

    capacity_pct_by, average_capacity_pct = _compute_capacity_pct(
        reductions_df, professionals, unique_days
    )

    slot_rows = list(slots_df.itertuples(index=False))
    slot_keys = [_make_slot_key(row) for row in slot_rows]
    keys_by_day: dict[str, list] = {}
    for sk in slot_keys:
        keys_by_day.setdefault(sk[0], []).append(sk)
    preassignments_df, _pre_warnings = _usable_preassignments(
        preassignments_df, professionals, slot_keys,
        unavailability_df=unavailability_df,
    )
    for _w in _pre_warnings:
        print(f"AVÍS: preassignació fixa descartada — {_w}")
    stable_assignment_by_slot = _stability_by_slot(stability_assignments, professionals, slot_keys)

    working_map = {str(row.day): int(row.is_working_day) for row in day_info_df.itertuples(index=False)}

    # `absent_days_by_prof` (vegeu `_classify_unavailable_days`) recull els
    # dies NO disponibles que rebaixen la quota setmanal I la capacitat
    # efectiva d'equitat: absències reals, reforços i POSTGUÀRDIES (dia buit
    # del tot). El bloqueig dur dels slots es fa a part via
    # _add_unavailability_constraints. Queden QUOTA-NEUTRAL (hard-blocked però
    # SENSE rebaixar quota):
    #   - "non_working_weekday": off-day recurrent (es coordina amb la
    #     reducció de jornada en lloc d'acumular-s'hi).
    #   - "guardia_day_tarda": el dia de guàrdia (bloqueja TARDA i NIT)
    #     compta com a dia laborable; al MATÍ el facultatiu hi fa teletreball
    #     (NP) preferentment (objectiu tou que pot no complir-se).
    # A més, recollim els (prof, dia) de guàrdia per a l'objectiu tou de
    # teletreball al matí.
    absent_days_by_prof, guard_prof_days = _classify_unavailable_days(
        unavailability_df, professionals
    )

    active_professionals = (
        [p for p in real_professionals
         if len(absent_days_by_prof[p]) < len(unique_days) and average_capacity_pct.get(p, 100) > 0]
        or [p for p in real_professionals if average_capacity_pct.get(p, 100) > 0]
        or real_professionals[:]
    )

    # Capacitat EFECTIVA per a l'equitat: proporcional als dies REALMENT
    # disponibles = jornada × dies laborables PRESENTS, descomptant absències,
    # reforços I POSTGUÀRDIES. Així qui fa guàrdies (→ més postguàrdies) rep un
    # target de màquines/presencials proporcionalment menor. El dia de guàrdia
    # en si NO es descompta (objectiu tou de teletreball al matí).
    # `average_capacity_pct` (només jornada) no ho captava.
    effective_capacity_pct = _compute_effective_capacity_pct(
        professionals, unique_days, working_map, capacity_pct_by,
        absent_days_by_prof,
    )

    # Slots de revisió: ÚNICAMENT del catàleg (data["review_slots"], marcats
    # com a `review=1` a l'editor d'activitats). NO s'identifiquen pel nom
    # ni per cap prefix; el catàleg és l'única font de veritat. Si el catàleg
    # no té cap revisió marcada, `review_slots` queda buit i el solver no
    # tracta cap slot com a revisió.
    # IMPORTANT: comparem amb `normalize_slot` (espais/guions → '_'). El
    # catàleg pot tenir slot_ids amb espais (p.ex. "REVISIO RM") però el
    # solver normalitza sk[2] a "REVISIO_RM" via _normalize_slots_df. Sense
    # aquesta normalització al lookup, la restricció dura d'equitat de
    # revisions no l'aplicava i el repartiment quedava desbalancejat.
    from src.core.utils import normalize_slot as _norm_slot_for_cfg
    _review_cfg = {_norm_slot_for_cfg(s) for s in (data.get("review_slots") or set())}
    review_slots = {sk[2] for sk in slot_keys if _norm_slot_for_cfg(sk[2]) in _review_cfg}

    week_map = {}
    for day in unique_days:
        y, w, _ = _dt.date.fromisoformat(day).isocalendar()
        week_map[day] = (y, w)
    unique_weeks = sorted(set(week_map.values()))
    # Els facultatius "fallback" (TLD/telediagnòstic) absorbeixen l'excedent
    # sense quota ni penalització: no entren al càlcul de targets/overage.
    quota_hard_professionals = [
        p for p in professionals
        if p not in QUOTA_EXEMPT_PROFESSIONALS and p not in fallback_professionals
    ]

    # ── Build model ───────────────────────────────────────────────────────────
    model = cp_model.CpModel()
    x = _build_decision_variables(model, professionals, slot_keys)

    # "NONE" és un facultatiu virtual (placeholder), mai assignable a cap slot.
    if "NONE" in professionals:
        for sk in slot_keys:
            model.Add(x["NONE", sk] == 0)
    for p in real_professionals:
        if average_capacity_pct.get(p, 100) <= 0:
            for sk in slot_keys:
                model.Add(x[p, sk] == 0)

    # Vinculacions PER (dia-setmana, franja) — l'acoblament dur i el terme
    # setmanal les apliquen només on toca (un dia sí, un altre no).
    links_by_wf = data.get("links_by_wf") or {}
    # Unió global de parelles (per a les equitats MENSUALS 477/608/627, on el
    # col·lapse de vinculats es manté global — imprecisió menor acceptada).
    slot_links = sorted({pair for pairs in links_by_wf.values() for pair in pairs})
    # secondary_slot_ids NOMÉS s'usa per a l'exclusió de peonades: al
    # recompte setmanal els slots vinculats es gestionen PER (dia, franja)
    # dins _build_machine_term_specs (un filtre global els faria invisibles
    # els dies que el vincle NO aplica → sobrecàrrega no comptada).
    secondary_slot_ids = set(data.get("slot_secondary_ids") or set())
    machine_specs = _build_machine_term_specs(
        keys_by_day, review_slots, links_by_wf=links_by_wf,
    )

    # Flip presencial: el solver pot convertir un slot NO_PRESENCIAL ordinari
    # (NORMAL) en PRESENCIAL al schedule final per acostar-se al target
    # presencial del facultatiu. No el poden flipar els de presence_mode=
    # NO_PRESENCIAL (p. ex. el comodí TLD). Tampoc els slots **fixats
    # manualment per l'usuari** a la pestanya de restriccions (preassignments
    # introduïdes per l'usuari amb fixed=1) — aquests són decisions explícites
    # i s'han de preservar tal com s'han introduït. Les preassignacions
    # AUTOGENERADES (guàrdies, slots fix del catàleg) SÍ que poden flipar:
    # el solver pot decidir-ho per ajustar el target.
    from src.solver.preprocessing import _matching_preassignment_keys
    user_preassignments_df = data.get("user_preassignments")
    if user_preassignments_df is None:
        user_preassignments_df = preassignments_df  # compatibilitat enrere
    fixed_slot_keys: set = set()
    if (user_preassignments_df is not None
            and not user_preassignments_df.empty
            and "fixed" in user_preassignments_df.columns):
        for r in user_preassignments_df.itertuples(index=False):
            try:
                is_fixed = int(getattr(r, "fixed", 0) or 0) == 1
            except (TypeError, ValueError):
                is_fixed = False
            if not is_fixed:
                continue
            for sk in _matching_preassignment_keys(r, slot_keys):
                fixed_slot_keys.add(sk)
    # sorted: l'ordre d'iteració del set depèn del hash del procés i faria
    # el model no reproduïble entre execucions.
    flippable_keys = sorted(
        sk for sk in {sk for sp in machine_specs.values() for sk in sp[3]}
        if sk not in fixed_slot_keys
    )
    # Cap flip NP→PRES on el facultatiu ha de fer NP: els seus dies només
    # no presencials i el matí de guàrdia (teletreball). Si no, una NP
    # comptada com a presencial esquivava aquestes preferències sense cost.
    _np_only_days = data.get("no_pres_weekday_map") or {}
    pres_flip: dict = {}
    for p in professionals:
        if p == "NONE" or presence_mode_by_prof.get(p) == "NO_PRESENCIAL":
            continue
        for sk in flippable_keys:
            if str(sk[0]) in _np_only_days.get(p, ()):
                continue
            if (p, str(sk[0])) in guard_prof_days and str(sk[1]).upper() == "MATI":
                continue
            if (p, sk) in x:
                day, franja, slot_id, presentiality, work_mode, position = sk
                name = (
                    f"flip_{p}_{day}_{franja}_{slot_id}_{presentiality}_{work_mode}_{position}"
                    .replace("-", "_").replace(" ", "_")
                )
                fv = model.NewBoolVar(name)
                model.Add(fv <= x[p, sk])
                pres_flip[(p, sk)] = fv

    # ── Hard constraints ──────────────────────────────────────────────────────
    # INVENTARI CANÒNIC (dur vs tou) — si toques una restricció, actualitza'l:
    #
    # DURES (mai es violen; si xoquen entre elles → INFEASIBLE amb avís):
    #   1. Cobertura: cada màquina/franja té exactament el personal requerit
    #      — o queda SENSE COBRIR (1G, tram 1), l'últim recurs quan no hi
    #      ha prou facultatius; abans aquell dia feia el model INFEASIBLE.
    #   2. Indisponibilitats = ABSÈNCIES + GUÀRDIES (tarda/nit/postguàrdia)
    #      + indisponibilitats manuals (x==0).
    #   3. FESTIUS: estructural — els dies no laborables no entren al model.
    #   4. Compatibilitat diària (1 persona ≤ 1 màquina per franja i 1
    #      presencial per dia, tret de vinculades/doblades) — amb excés
    #      (DOBLE FEINA, 200M, tram 1) quan no hi ha prou gent — + doblatge
    #      condicional.
    #   5. Acoblament de blocs vinculats (H5, amb assumption de diagnòstic).
    #   6. Continuïtat de revisions en festius (H7, amb assumption).
    #   7. Mode de presència del facultatiu (NP-only / PRES-only) i
    #      integrants de les rodes d'assignació (els dies de la roda).
    #   8. Exclusions (allowed=0 a l'elegibilitat), del comodí inclòs; també
    #      «no va a aquell lloc»: allowed=0 a les activitats del lloc.
    #   9. Caps durs comptables (mai infactibilitzen): flips NP→PRES i
    #      peonades/mes.
    #
    # TOVES (per pes, de més a menys — vegeu SOLVER_WEIGHTS):
    #   1G sense cobrir · 200M doble feina · 40M màquines fixes + canvis
    #   manuals · 8M dies NP/PRES per facultatiu · 6M targets de les REGLES
    #   D'EQUILIBRI · 5M estabilitat · 5M roda d'assignació · 500k target
    #   NP (tram 2) · trams 3-4 equitat (PRES i ordinàries) · 100k TLD ·
    #   50k comitè-màquina mateixa àrea · 40k teletreball matí de guàrdia ·
    #   20k repartiment de revisions · 10k balanç TC/RM.
    uncovered = {
        sk: model.NewBoolVar(f"uncovered_{i}")
        for i, sk in enumerate(slot_keys)
    }
    total_uncovered = model.NewIntVar(0, max(1, len(uncovered)), "total_uncovered")
    model.Add(total_uncovered == sum(uncovered.values()))
    _add_coverage_constraints(
        model, x, professionals, slot_keys,
        unlimited_professionals=fallback_professionals,
        uncovered=uncovered,
    )
    # DOBLE FEINA (tram 1, per sota de «sense cobrir»): els límits d'1
    # activitat per franja i 1 presencial per dia cedeixen si no hi ha prou
    # gent — els llocs de feina s'omplen sí o sí.
    overload: dict = {}
    _add_daily_compat_constraints(model, x, professionals, slot_rows, unique_days, review_slots,
                                  links_by_wf=links_by_wf,
                                  unlimited_professionals=fallback_professionals,
                                  pres_flip=pres_flip, overload=overload)
    # Cota: cada excés és com a molt el nombre d'activitats del dia.
    total_overload = model.NewIntVar(
        0, max(1, len(overload) * len(slot_keys)), "total_overload",
    )
    model.Add(total_overload == sum(overload.values()))
    # Quan cal doble feina: agrupar mateix lloc i, si no, mateixa activitat.
    total_double_other_place, total_double_other_activity = _add_double_shift_grouping(
        model, x, keys_by_day, overload,
        data.get("slot_area") or {}, data.get("slot_activity") or {},
        review_slots=review_slots, links_by_wf=links_by_wf,
    )
    _add_unavailability_constraints(model, x, slot_keys, unavailability_df, keys_by_day=keys_by_day)
    wheel_members = data.get("wheel_members") or {}
    _add_wheel_membership_constraints(model, x, professionals, slot_keys, wheel_members)
    # NOTA: la restricció «llocs on treballa cada facultatiu»
    # (allowed_areas) s'ha eliminat — era redundant amb l'ELEGIBILITAT
    # (de fet es traduïa a files allowed=0 de la mateixa taula). Qui
    # vulgui limitar algú a un lloc concret, ho fa des d'Elegibilitat.
    # Exclusions (allowed=0): DURES — un exclòs no fa mai l'activitat.
    _add_eligibility_hard(
        model, x, professionals, slot_keys, eligibility_df,
        fallback_professionals=fallback_professionals,
    )
    # I les excepcions d'un dia concret (Elegibilitat › Excepcions per dia).
    # Soft: dies de la setmana exclusivament NO_PRES per facultatiu.
    # `no_pres_weekday_map` ja ve resolt en {prof: {day_str, ...}} (els
    # codis MON..FRI ja s'han expandit a dies concrets del calendari).
    # Penalitza els PRES en aquells dies; revisions excloses.
    no_pres_weekday_map = data.get("no_pres_weekday_map") or {}
    total_no_pres_weekday_violation = _add_no_pres_weekday_soft(
        model, x, slot_keys, no_pres_weekday_map, review_slots=review_slots,
    )
    # Soft simètric: dies de la setmana exclusivament PRES per facultatiu.
    # Penalitza NP en aquells dies; revisions excloses.
    pres_weekday_map = data.get("pres_weekday_map") or {}
    total_pres_weekday_violation = _add_pres_weekday_soft(
        model, x, slot_keys, pres_weekday_map, review_slots=review_slots,
    )
    # Restricció DURA: TLD respecta `allowed=0` del mapa d'elegibilitat.
    # Per defecte el comodí està exempt (universal); aquí l'usuari pot
    # marcar slots concrets on TLD NO ha d'anar (p.ex. un slot concret). Risc:
    # pot infactibilitzar si cap regular és elegible per a aquell slot.
    _add_fallback_eligibility_hard(
        model, x, fallback_professionals, slot_keys, eligibility_df,
    )
    # NOTA: el bloqueig DUR de TLD a revisions s'ha eliminat. Si l'usuari
    # vol que el comodí NO faci una revisió concreta, ha de posar
    # `allowed=0` a l'editor d'Elegibilitat (Restriccions). El comportament
    # per defecte d'aquesta restricció ja era equivalent a `allowed=0`
    # en tots els slots de revisió.
    _add_presence_mode_constraints(
        model, x, slot_keys, presence_mode_by_prof,
        review_slots=review_slots,
    )
    # Diagnòstic d'infeasibility: les dures "fràgils" (poden xocar amb la
    # indisponibilitat) s'activen amb un literal cadascuna. Abans de
    # resoldre, `_check_fragile_hard` comprova que es poden complir i les
    # fixa; si no, diu QUINA fa el model infactible, en comptes d'un
    # "INFEASIBLE" sec. El cost de reificar és menyspreable.
    assume_h5 = model.NewBoolVar("assume_H5_acoblament_vinculat")
    assume_h7 = model.NewBoolVar("assume_H7_continuitat_revisio")
    _fragile = {
        assume_h5: "H5 (acoblament de parells vinculats)",
        assume_h7: "H7 (continuïtat de revisió en festius)",
    }
    from src.solver.preprocessing import _build_unavailability_index
    unav_index = _build_unavailability_index(unavailability_df)
    _add_structural_coupling(model, x, professionals, keys_by_day, links_by_wf=links_by_wf,
                             enforce_lit=assume_h5)
    # Preassignacions fixes: TOVES amb pes màxim (H6 ha deixat de ser
    # una dura amb assumption — un xoc de fixos ja no infactibilitza).
    total_fixed_assignment_miss = _add_preassignment_constraints(
        model, x, preassignments_df, slot_keys,
    )
    _add_review_continuity(model, x, professionals, keys_by_day, slot_rows, working_map,
                           review_slots, unav_index=unav_index, enforce_lit=assume_h7)
    comite_entries = expand_comite_to_days(
        data.get("comite", pd.DataFrame()),
        unique_days,
    )
    planning_rules = data.get("planning_rules")
    # Mode de les regles d'equilibri: el cap dur dels flips segueix el mateix
    # criteri que els termes tous (personalitzat → taula; presencial →
    # targets setmanals automàtics; mensual_presencial → target MENSUAL
    # automàtic amb un únic període «MES»; total/none/mensual_total/
    # activitat → 0 flips més enllà de l'over_fixed — no fixen cap PRES).
    _rules_mode = (getattr(planning_rules, "mode", "personalitzat")
                   or "personalitzat") if planning_rules is not None else "personalitzat"
    _weekly_pres_targets = None
    _flip_periods, _flip_period_map = unique_weeks, week_map
    # Què pot fer cadascú (exclusions i presence_mode): els targets
    # automàtics no donen a ningú feina que no pot fer — si no, la seva part
    # se l'emportava el comodí en lloc d'un company lliure.
    from src.solver.objectives_targets import _day_unit_limit, make_can_do
    _can_do = make_can_do(
        eligibility_df, presence_mode_by_prof,
        wheel_members=data.get("wheel_members"),
        fixed_preassignments=preassignments_df,
        review_slots=review_slots,
        unavailability_df=unavailability_df,
    )
    if _rules_mode == "presencial":
        from src.solver.objectives_targets import weekly_auto_targets
        # Els flips poden pujar fins al MÀXIM de la franja de cadascú (la
        # mateixa que fan servir els termes tous).
        _weekly_pres_targets = {
            k: hi for k, (_lo, hi) in weekly_auto_targets(
                "presencial", quota_hard_professionals, unique_days, unique_weeks,
                week_map, working_map, absent_days_by_prof, capacity_pct_by,
                machine_specs, can_do=_can_do, bands=True,
            ).items()
        }
    elif _rules_mode == "mensual_presencial":
        # Sense això els flips NP→PRES quedarien prohibits del tot i el
        # target presencial mensual no tindria el seu mecanisme de
        # compensació (com sí que el té el mode setmanal «presencial»).
        from src.solver.objectives_targets import monthly_auto_targets
        _monthly_t = {
            p: hi for p, (_lo, hi) in monthly_auto_targets(
                "presencial", quota_hard_professionals, unique_days,
                working_map, absent_days_by_prof, capacity_pct_by, machine_specs,
                can_do=_can_do, bands=True,
            ).items()
        }
        _flip_periods = ["MES"]
        _flip_period_map = {d: "MES" for d in unique_days}
        _weekly_pres_targets = {(p, "MES"): t for p, t in _monthly_t.items()}
    elif _rules_mode != "personalitzat":
        _weekly_pres_targets = {}

    # ── Flip INVERS (PRES→NP) ────────────────────────────────────────────
    # Simètric al pres_flip: un PRESENCIAL ordinari pot deixar de comptar
    # com a presencial (es fa en remot) per BAIXAR fins al target de qui
    # en té massa. Només es crea quan el mode d'equilibri fixa un target
    # presencial real — als modes total/none/mensual_total/activitat el
    # target és 0 com a sentinella de «cap objectiu presencial» i una
    # baixada lliure no tindria sentit. Exclou els slots FIXATS per
    # l'usuari, les peonades i qui té presence_mode=PRESENCIAL.
    #
    # DECISIÓ: el flip NP NO relaxa la compatibilitat diària (màx. 1
    # presencial/dia). Una màquina presencial feta en remot segueix
    # ocupant el dia del facultatiu; així el flip només canvia com
    # COMPTA a les regles d'equilibri, mai quantes màquines pot dur.
    # El cap d'`_add_flip_target_cap` ja el fa auto-limitat: només es
    # pot convertir l'excés per sobre del target, mai gratuïtament.
    np_flip: dict = {}
    if _rules_mode in ("presencial", "mensual_presencial", "personalitzat"):
        # Activitats marcades al catàleg com a OBLIGATÒRIAMENT PRESENCIALS:
        # mai es converteixen en remotes (l'usuari ho ha dit explícitament).
        _always_pres = {
            str(s).strip().upper()
            for s in (data.get("always_presential_slots") or set())
        }
        np_flippable_keys = sorted(
            sk for sk in {sk for sp in machine_specs.values() for sk in sp[2]}
            if sk not in fixed_slot_keys and str(sk[4]).upper() == "NORMAL"
            and str(sk[2]).strip().upper() not in _always_pres
        )
        # Simètric: cap flip PRES→NP els dies només presencials del facultatiu.
        _pres_only_days = data.get("pres_weekday_map") or {}
        for p in professionals:
            if p == "NONE" or presence_mode_by_prof.get(p) == "PRESENCIAL":
                continue
            for sk in np_flippable_keys:
                if str(sk[0]) in _pres_only_days.get(p, ()):
                    continue
                if (p, sk) in x:
                    day, franja, slot_id, presentiality, work_mode, position = sk
                    name = (
                        f"npflip_{p}_{day}_{franja}_{slot_id}_{presentiality}"
                        f"_{work_mode}_{position}"
                        .replace("-", "_").replace(" ", "_")
                    )
                    nv = model.NewBoolVar(name)
                    model.Add(nv <= x[p, sk])
                    np_flip[(p, sk)] = nv

    _add_flip_target_cap(
        model, x, pres_flip, quota_hard_professionals, unique_days,
        _flip_periods, _flip_period_map, working_map, absent_days_by_prof,
        capacity_pct_by, machine_specs, planning_rules=planning_rules,
        weekly_pres_targets=_weekly_pres_targets, np_flip=np_flip,
    )
    presential_tolerance = max(0, int(data.get("presential_tolerance", 0) or 0))

    # ── Roda d'assignació (TOVA): penalitza trencar el torn ────────────────
    _wheel_df = data.get("wheel_preferences")
    _wheel_miss_exprs = []
    if _wheel_df is not None and not getattr(_wheel_df, "empty", True):
        from src.solver.preprocessing import _matching_preassignment_keys
        # Normalització simètrica: la clau d'x usa l'id RAW del CSV.
        _prof_by_norm = {str(p).strip().upper(): p for p in professionals}
        for _wr in _wheel_df.itertuples(index=False):
            _wp = _prof_by_norm.get(
                str(getattr(_wr, "professional_id", "") or "").strip().upper()
            )
            if _wp is None:
                continue
            for _sk in _matching_preassignment_keys(_wr, slot_keys):
                if (_wp, _sk) in x:
                    _wheel_miss_exprs.append(1 - x[_wp, _sk])
    total_wheel_pref_miss = model.NewIntVar(
        0, max(1, len(_wheel_miss_exprs)), "total_wheel_pref_miss"
    )
    model.Add(
        total_wheel_pref_miss
        == (sum(_wheel_miss_exprs) if _wheel_miss_exprs else 0)
    )

    # ── Soft objectives ───────────────────────────────────────────────────────
    # MODEL DE PEONADES (cap-only): el solver crea `pn[p, sk]` per cada
    # NO_PRES no-revisió i facultatiu, amb una restricció DURA
    # `sum(pn) ≤ cap_mensual(p)`. NO hi ha penalització mínima: les
    # peonades emergeixen NATURALMENT al tier NP per absorbir l'excedent
    # de NO_PRES sobre el target setmanal (si no n'hi ha, peonades = 0).
    # Cap individual: round(peonada_cap_full_time * jornada / 100).
    # Comodí exempt; revisions excloses del conjunt elegible.
    peonada_cap_full_time = max(0, int(data.get("peonada_cap", 3) or 0))
    peonada_vars, total_peonada_shortfall = _add_peonada_monthly_cap(
        model, x, professionals, slot_keys, average_capacity_pct,
        fallback_professionals=fallback_professionals,
        cap_per_month_full_time=peonada_cap_full_time,
        review_slots=review_slots,
        secondary_slot_ids=secondary_slot_ids,
    )
    # Mútuament exclusius: si un slot NP es flipa a PRES via pres_flip,
    # NO pot ser alhora PEONADA (semànticament incoherent: una peonada
    # és NP extra; un slot flipat ja compta com a PRES). Si totes dues
    # vars existeixen per la mateixa (p, sk), prohibim que siguin 1
    # alhora.
    for (p, sk), pn_var in peonada_vars.items():
        fv = pres_flip.get((p, sk))
        if fv is not None:
            model.Add(pn_var + fv <= 1)
    (total_weekly_presential_shortfall, total_weekly_presential_overage,
     total_weekly_np_shortfall, total_weekly_np_overage) = _add_weekly_soft_terms(
        model, x, quota_hard_professionals, unique_days, unique_weeks,
        week_map, working_map, absent_days_by_prof, keys_by_day, capacity_pct_by, review_slots,
        planning_rules=planning_rules, machine_specs=machine_specs, pres_flip=pres_flip,
        presential_tolerance=presential_tolerance,
        peonada_vars=peonada_vars, eligibility_df=eligibility_df,
        np_flip=np_flip, can_do=_can_do,
    )
    # Excloem del balanç de presencialitats els facultatius que mai poden
    # fer presencials: presence_mode=NO_PRESENCIAL (p.ex. comodí TLD) i
    # fallback. Si els incloguéssim, el seu count seria sempre 0 i el seu
    # target proporcional faria que el solver pagués deviation impossible
    # de corregir.
    active_for_presential = [
        p for p in active_professionals
        if presence_mode_by_prof.get(p) != "NO_PRESENCIAL"
        and p not in fallback_professionals
    ]
    # El comodí és l'últim recurs: no entra a cap equitat (si hi entrés, el
    # solver li donaria revisions o màquines per igualar comptadors).
    active_regulars = [
        p for p in active_professionals if p not in fallback_professionals
    ]
    prior_pres = data.get("prior_presential_counts") or {}
    (pres_dev_l1, presential_counts, max_presential, min_presential,
     pres_dev_linf, _pres_target_by_p,
     cum_pres_l1, cum_pres_linf, _cum_max_presential, _cum_min_presential,
     _cum_pres_target_by_p) = _add_presentiality_balance(
        model, x, active_for_presential, professionals, slot_keys, slot_rows,
        effective_capacity_pct, pres_flip=pres_flip, flippable_keys=flippable_keys,
        np_flip=np_flip,
        slot_links=slot_links, prior_presential_counts=prior_pres,
        review_slots=review_slots,
        prior_presential_targets=data.get("prior_presential_targets"),
        limit_by_prof={
            p: sum(
                _day_unit_limit("presencial", machine_specs[d], p, _can_do)
                for d in unique_days
                if working_map.get(d, 1) == 1 and d in machine_specs
                and d not in absent_days_by_prof[p]
            )
            for p in active_for_presential
        },
    )
    # Balanç MÀQUINES ORDINÀRIES per facultatiu (= PRES + NO_PRES NORMAL,
    # SENSE peonades, SENSE revisions, SENSE guàrdies). El comodí (TLD)
    # NO entra al balanç: absorbeix l'excedent quan els facultatius reals
    # arriben al seu target.
    # Model cap-only: peonadas emergeixen NATURALMENT per absorbir
    # l'excedent de NP sobre el target NP_ord (fins al cap mensual). En
    # estat estacionari, si el calendari NP coincideix amb la suma de
    # targets NP_ord, peonadas = 0. Per al balanç ordinari passem un
    # estimat = 0 (cap subtraction al target): si en sobren, el balanç
    # podria estar lleugerament esbiaixat però el tier NP ja les empeny
    # cap a 0.
    peonada_target_per_prof = {p: 0 for p in professionals}
    prior_total = data.get("prior_total_machine_counts") or {}
    # Equitat del TOTAL entre TOTS els habituals (també els que només fan
    # no presencial), amb el límit del que cadascú pot fer al mes.
    (tot_dev_l1, tot_dev_linf, cum_tot_l1, cum_tot_linf,
     _tot_counts, _tot_target) = _add_ordinary_machine_balance(
        model, x, active_regulars, professionals, slot_keys,
        effective_capacity_pct, review_slots, slot_links=slot_links,
        prior_total_counts=prior_total,
        peonada_vars=peonada_vars,
        peonada_target_per_prof=peonada_target_per_prof,
        prior_total_targets=data.get("prior_total_machine_targets"),
        prior_peonada_counts=data.get("prior_peonada_counts") or {},
        limit_by_prof={
            p: sum(
                _day_unit_limit("total", machine_specs[d], p, _can_do)
                for d in unique_days
                if working_map.get(d, 1) == 1 and d in machine_specs
                and d not in absent_days_by_prof[p]
            )
            for p in active_regulars
        },
    )
    # Cost propi de cada peonada (per sota del comodí): només se'n marquen
    # quan algú ha de fer més que la seva part.
    total_peonades = model.NewIntVar(0, max(1, len(peonada_vars)), "total_peonades")
    model.Add(total_peonades == (sum(peonada_vars.values()) if peonada_vars else 0))
    (spread_tc, spread_rm, tc_counts, rm_counts, family_imbalance,
     max_tc, min_tc, max_rm, min_rm) = _add_tc_rm_balance(
        model, x, active_regulars, real_professionals, slot_keys, average_capacity_pct,
        review_slots=review_slots,
    )
    # NOTA: el cap dur mensual |TC−RM| ≤ max(3, ceil(…)) s'ha eliminat.
    # L'equilibri TC vs RM intra-facultatiu és TOU (no dur): es minimitza
    # la suma de |TC−RM| per facultatiu al tram 4 amb pes baix
    # (`tc_rm_balance`). `total_family_imbalance` ja NO és un dummy a 0:
    # reflecteix el desequilibri real (també és el que es reporta al log).
    _family_diff_vars = list(family_imbalance.values())
    total_family_imbalance = model.NewIntVar(
        0, max(1, len(slot_keys)), "total_family_imbalance"
    )
    model.Add(
        total_family_imbalance == (sum(_family_diff_vars) if _family_diff_vars else 0)
    )
    # Els slots de revisió amb facultatiu fix al catàleg (assignee) ja estan
    # preassignats: equilibrar-los distorsiona el repartiment dels lliures
    # (p. ex. REVISIO_TC fix a un facultatiu inflaria el seu recompte i deixaria
    # REVISIO_RM concentrat). Només equilibrem els slots de revisió lliures.
    # Comparació normalitzada (igual raó que `_review_cfg`).
    _fixed_slot_ids = {
        _norm_slot_for_cfg(s) for s in (data.get("slot_fixed_assignments") or {})
    }
    review_balance_slots = {
        s for s in review_slots if _norm_slot_for_cfg(s) not in _fixed_slot_ids
    }
    (spread_review_rm, review_rm_counts, max_review_rm, min_review_rm,
     _review_targets) = _add_review_balance(
        model, x, active_regulars, professionals, slot_rows, slot_keys,
        review_slots=review_balance_slots,
        capacity_pct=effective_capacity_pct, can_do=_can_do,
        prior_counts=data.get("prior_review_counts"),
        prior_targets=data.get("prior_review_targets"),
    )
    night_spread, _night_counts, _night_targets = _add_night_balance(
        model, x, active_regulars, slot_keys,
        review_slots=review_slots,
        capacity_pct=effective_capacity_pct, can_do=_can_do,
        prior_counts=data.get("prior_night_counts"),
        prior_targets=data.get("prior_night_targets"),
    )
    # NOTA: la restricció DURA d'equitat de revisions (round-robin
    # determinista) s'ha eliminat. Ara l'equitat de revisions és TOVA:
    # `spread_review_rm` entra a l'objectiu al tram 4 amb pes baix
    # (`review_spread`), de manera que el solver reparteix les revisions
    # lliures entre facultatius quan no perjudica cap objectiu superior.
    # L'usuari pot configurar elegibilitat per slot de revisió a
    # Restriccions › Elegibilitat per controlar qui pot fer cadascuna.
    total_tld_usage = _add_fallback_usage_penalty(
        model, x, fallback_professionals, slot_keys, review_slots,
    )
    # NOTA: el cap mensual de peonades per facultatiu s'imposa al bloc
    # «Soft objectives» més amunt (`_add_peonada_monthly_cap`).
    fac_targets_df = data.get("facultatiu_targets", pd.DataFrame())
    if fac_targets_df is not None and not fac_targets_df.empty:
        fac_targets_df = fac_targets_df[
            fac_targets_df["professional_id"].astype(str).str.strip().str.upper()
            .isin(set(professionals))
        ].copy()
    # facultatiu_target es CALCULA pels efectes col·laterals sobre el
    # model (afegeix constraints per cap setmanal de presencials per
    # facultatiu) però el seu total NO entra al Minimize: el spread PRES
    # ja porta cap al target uniforme.
    _add_facultatiu_targets(
        model, fac_targets_df, x, slot_keys, review_slots,
        pres_flip, flippable_keys, unique_weeks, week_map, working_map,
        absent_days_by_prof, capacity_pct_by, planning_rules,
        active_professionals,
    )
    total_stability_changes = _add_stability_terms(model, x, stable_assignment_by_slot)
    total_comite_pref_miss = _add_comite_preferred_machine_terms(
        model, x, slot_keys, professionals, comite_entries,
        review_slots=review_slots,
    )
    total_guard_morning_miss = _add_guard_morning_telework_terms(
        model, x, slot_keys, guard_prof_days, review_slots
    )

    # ── Objective ─────────────────────────────────────────────────────────────
    # Nota: `total_facultatiu_target_penalty` es CALCULA per a logs/UI però
    # NO entra al Minimize: el presential_spread (L1+L∞) ja porta cap a un
    # target proporcional a la jornada; afegir-hi facultatiu_target a 500k
    # generava conflicte amb el spread i feia el solver inestable.
    # ── Objectiu: optimització JERÀRQUICA per trams (lexicogràfica) ─────────
    # Workflow funcional acordat amb la usuària:
    #   Tram 1 — PRES target EXACTE (shortfall + overage). Si el
    #      calendari demana més PRES dels que la suma de targets dona,
    #      el solver paga overage (cobertura del calendari és HARD); si
    #      en demana menys, paga shortfall (es flipa NP→PRES fins arribar).
    #   Tram 2 — NP_ord target EXACTE (shortfall + overage). NP_ord =
    #      NP_total − peonadas_setmana. Si NP_total > target, les peonades
    #      absorbeixen l'excedent fins al cap mensual (HARD = round(3 *
    #      jornada / 100)); si NP_total < target, peonadas = 0. L'excedent
    #      no absorbit va al comodí (TLD) via cobertura.
    #   Tram 3 — Equitat del TOTAL (feina segons la jornada, mensual i
    #      acumulat) + estabilitat, comodí i peonades.
    #   Tram 4 — Equitat PRES entre facultatius (dins del que deixa el
    #      tram 3) + secundaris (comitè, teletreball, TC/RM, revisions).
    # Una suma ponderada única NO garanteix aquest ordre: el cost real és
    # pes×valor i les desviacions d'spread valen >1, així que un spread gran
    # pot superar el presencial. Per això resolem TRAM A TRAM: optimitzem el
    # tram, bloquegem el seu valor (≤ millor + slack) i passem al següent.
    # Els pesos de SOLVER_WEIGHTS ordenen DINS de cada tram (on sí que són
    # trade-offs reals); l'ordre ENTRE trams el garanteix el bloqueig.
    # `facultatiu_target` segueix sense entrar a l'objectiu (només efectes
    # col·laterals sobre el model, vegeu més amunt).
    W = SOLVER_WEIGHTS
    tier_terms = [
        ("presencial", [
            # Últim recurs: activitats SENSE COBRIR. Amb tier_slack=0 el
            # nombre queda bloquejat per a la resta de trams.
            (total_uncovered, W["uncovered"]),
            # Abans una doble feina que una activitat sense cobrir.
            (total_overload, W["overload"]),
            # Ex-dura, ara TOVA: els fixos (màquines fixes per facultatiu +
            # canvis manuals).
            (total_fixed_assignment_miss, W["fixed_assignment_violation"]),
            # Dies NP-only per facultatiu (soft): penalitza cada PRES
            # assignat al facultatiu en un dia marcat com a no-presencial.
            (total_no_pres_weekday_violation, W["no_pres_weekday_violation"]),
            # Dies PRES-only per facultatiu (simètric): penalitza NP.
            (total_pres_weekday_violation, W["pres_weekday_violation"]),
            # Regles d'equilibri (shortfall + overage sobre el target PRES
            # EXACTE): després dels compromisos de dia de cada facultatiu
            # i per sobre de la roda i els comitès.
            (total_weekly_presential_shortfall, W["weekly_presential_shortfall"]),
            (total_weekly_presential_overage, W["weekly_presential_shortfall"]),
            # Roda d'assignació: el torn rotatori es respecta per sobre de
            # l'equitat (trams 3-4). Abans era al tram 4 i, quan algú feia
            # doble feina, l'equitat de presencials li treia torns de roda.
            (total_wheel_pref_miss, W["wheel_preference"]),
        ]),
        ("no_presencial", [
            # Dobles feines (ja fixades al tram 1, igual que la roda): quines
            # activitats s'agrupen. Primer del mateix lloc, després de la
            # mateixa activitat. Aquí no poden afegir cap doble feina.
            (total_double_other_place, W["double_shift_other_place"]),
            (total_double_other_activity, W["double_shift_other_activity"]),
            # Shortfall: sobre np_incl (compta peonades) → convertir NP en
            # peonada NO genera shortfall. Overage: sobre np_ord (sense
            # peonades) → l'excés d'NP ordinari es paga com a peonada.
            (total_weekly_np_shortfall, W["weekly_shortfall"]),
            (total_weekly_np_overage, W["weekly_overage"]),
            # NOTA: les peonades no s'empenyen cap a un cap fix. Surten al
            # tram 3 quan algú ha de fer més que la seva part (l'excés
            # d'ordinàries es marca com a peonada, amb cost propi). El
            # `peonada_cap` segueix sent el màxim dur mensual.
        ]),
        # Equitat del TOTAL abans que la de presencials: la feina es
        # reparteix segons la jornada (regla de l'usuari). Abans anava
        # després i, amb els presencials ja igualats, qui tenia una roda
        # no presencial feia el doble de feina que els altres.
        ("equitat_total", [
            (tot_dev_l1, W["ordinary_spread_l1"]),
            (tot_dev_linf, W["ordinary_spread_max"]),
            (cum_tot_l1, W["ordinary_cum_spread_l1"]),
            (cum_tot_linf, W["ordinary_cum_spread_max"]),
            (total_stability_changes, W["stability"]),
            # Comodí i peonades al MATEIX tram que l'equitat: la feina de
            # més la fan primer els habituals com a peonada (més barata
            # que el comodí, fins al sostre) i, després, el comodí.
            (total_tld_usage, W["tld_usage"]),
            (total_peonades, W["peonada"]),
        ]),
        ("equitat_presencials", [
            (pres_dev_l1, W["presential_spread_l1"]),
            (pres_dev_linf, W["presential_spread_max"]),
            (cum_pres_l1, W["presential_cum_spread_l1"]),
            (cum_pres_linf, W["presential_cum_spread_max"]),
            (total_comite_pref_miss, W["comite_preferred_machine"]),
            (total_guard_morning_miss, W["guard_morning_telework"]),
            # Equilibri TC/RM intra-facultatiu (TOU, pes baix): suma de
            # |TC−RM| per facultatiu. Desempat, no competeix amb les
            # equitats principals.
            (total_family_imbalance, W["tc_rm_balance"]),
            # Equitat de revisions lliures (TOVA, pes baix): desviació de la
            # part justa de cada tipus (segons la jornada i els dies que hi
            # és). Les revisions no compten com a màquina, així que
            # repartir-les no perjudica la resta d'objectius.
            (spread_review_rm, W["review_spread"]),
            # Equitat de nits (part segons la jornada, mes i acumulat): per
            # sota de la de presencials i per sobre de les revisions.
            (night_spread, W["night_spread"]),
        ]),
    ]

    # ── Solve per trams ─────────────────────────────────────────────────────────
    # Cada tram és un Solve independent (CP-SAT no és incremental). El temps
    # total (PAC3_SOLVER_MAX_SECONDS, per mes) es reparteix: el tram 2 és el
    # feixuc. Cada tram s'inicialitza (warm-start) amb la solució del tram
    # anterior, així el re-solve amb el tram superior bloquejat és molt ràpid.
    # PAC3_SOLVER_TIER_SLACK: marge absolut en bloquejar un tram (0 = estricte).
    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = _solver_int_env("PAC3_SOLVER_WORKERS", 8)
    solver.parameters.random_seed = 42
    # El temps de wall ≈ el pressupost (PAC3_SOLVER_MAX_SECONDS): CP-SAT no
    # arriba a PROVAR l'optimalitat aquí, així que no para abans de l'hora.
    # Default 60s: el tram 3 (equitat del total) és el feixuc i necessita
    # marge per baixar de FEASIBLE a OPTIMAL. Per màquines lentes pujar a 90-120s; per
    # màquines ràpides pots baixar a 30s. Les restriccions DURES (cap de
    # peonades, equitat de revisions, cobertura) es compleixen sempre,
    # independentment del temps de cerca.
    total_budget = float(_solver_int_env("PAC3_SOLVER_MAX_SECONDS", 60))
    # 4 trams (PRES, NP, equitat del total, equitat PRES). Concentrem temps
    # a l'equitat del total, que sol acabar FEASIBLE (no OPTIMAL). El tram 1
    # és instantani quan no falta gent (objectiu 0), però amb dobles feines
    # ha de buscar-ne el mínim respectant la roda: amb el 10% (6 s a 60 s)
    # s'aturava a mig camí (una doble feina i un torn de roda de més). El
    # temps que un tram no gasta passa al següent (`_solve_tiers`).
    tier_budget_frac = (0.25, 0.15, 0.35, 0.25)
    try:
        tier_slack = max(0, int(os.environ.get("PAC3_SOLVER_TIER_SLACK", "0")))
    except (TypeError, ValueError):
        tier_slack = 0

    # ── Diagnòstic per tram ──────────────────────────────────────────────────
    # Per a cada tram, escrivim a stdout (que es captura al log de generació)
    # i a outputs/solver_log.txt el valor de cada terme i el subtotal del
    # tram. Ajuda a entendre quan el solver "es queda atrapat" en algun tram
    # i veure si les peonades, presencials o ordinaries es resolen bé.
    solver_log_lines: list[str] = []

    def _log(line: str) -> None:
        print(line)
        solver_log_lines.append(line)

    # Warm-start (opcional): sembra el solver amb un calendari anterior
    # com a HINTS (sense penalització, a diferència de `stability_from`).
    # Així clics repetits de Generar MILLOREN el pla en lloc de recomençar
    # de zero: el solver parteix de l'última solució i la refina dins del
    # pressupost. _solve_tiers neteja i re-sembra els hints a cada tram, així
    # que aquests només afecten el punt de partida del primer tram.
    _hinted_keys: set = set()
    _warm = data.get("warm_start_assignments")
    if _warm is not None and not _warm.empty:
        _warm_by_slot = _stability_by_slot(_warm, professionals, slot_keys)
        _n_hints = 0
        for _sk, _prof in _warm_by_slot.items():
            if (_prof, _sk) in x:
                model.AddHint(x[_prof, _sk], 1)
                _hinted_keys.add((_prof, _sk))
                _n_hints += 1
        _log(f"Warm-start: {_n_hints} assignacions sembrades del pla anterior.")

    # Les preassignacions fixes (màquines fixes, canvis manuals, roda...) són
    # toves de pes màxim: s'han de complir si és possible. Sense cap pista,
    # amb poc temps el tram 1 podia acabar amb fixes incomplertes que sí que
    # cabien (p. ex. una màquina fixa «tots els dies» feta per un altre 6
    # dies). Se'ls dona com a punt de partida (no força res).
    # (Els hints ja posats es porten aquí: llegir `model.Proto().solution_hint`
    # deixa marcat un hint buit al model i, només amb això, CP-SAT busca
    # d'una altra manera: el cas gran de proves passava de trobar solució
    # al tram 1 a no trobar-ne cap en 15 s.)
    from src.solver.preprocessing import _matching_preassignment_keys as _match_pre
    if preassignments_df is not None and not preassignments_df.empty:
        for _row in preassignments_df.itertuples(index=False):
            try:
                if int(_row.fixed) != 1:
                    continue
            except (TypeError, ValueError):
                continue
            for _sk in _match_pre(_row, slot_keys):
                _key = (_row.professional_id, _sk)
                if _key in x and _key not in _hinted_keys:
                    model.AddHint(x[_key], 1)
                    _hinted_keys.add(_key)
                    break

    _culprits, _maybe_culprits, status = _check_fragile_hard(
        model, solver, _fragile, total_budget, _log,
    )
    if not _culprits and status != cp_model.INFEASIBLE:
        status = _solve_tiers(
            model, solver, tier_terms, x,
            total_budget, tier_budget_frac, tier_slack, _log,
        )

    # ── Resum per facultatiu (PRES / NORMAL / Peonades / Ordinàries / TLD) ───
    uncovered_reasons: dict = {}
    double_shifts: dict = {}
    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        _log_per_professional_summary(
            _log, solver, real_professionals, presential_counts,
            peonada_vars, x, slot_keys, review_slots,
        )
        n_uncovered = solver.Value(total_uncovered)
        # Dobles feines: (dia, facultatiu) → activitats que fa aquell dia.
        for (p, day, _kind), var in overload.items():
            if solver.Value(var) and (day, p) not in double_shifts:
                double_shifts[(day, p)] = [
                    (str(sk[1]), str(sk[2])) for sk in keys_by_day.get(day, [])
                    if str(sk[2]) not in review_slots and solver.Value(x[p, sk])
                ]
        if n_uncovered or double_shifts:
            # Per què hi ha activitats SENSE COBRIR o DOBLES FEINES: dies
            # amb menys facultatius disponibles que activitats (al log i a
            # l'avís de l'app).
            deficit_kwargs = dict(
                review_slots=review_slots, links_by_wf=links_by_wf,
                unlimited_professionals=fallback_professionals,
                presence_mode_by_prof=presence_mode_by_prof,
            )
            uncovered_reasons = _availability_deficits(
                keys_by_day, professionals, unavailability_df, **deficit_kwargs,
            )
            if double_shifts:
                _log(f"\nDOBLE FEINA: {len(double_shifts)} cop(s) un facultatiu "
                     "assumeix més d'una activitat (no hi havia prou gent).")
            # Les d'una roda: només hi poden anar els seus integrants.
            for sk, var in uncovered.items():
                members = wheel_members.get((str(sk[0]), str(sk[2]).strip().upper()))
                if members and solver.Value(var):
                    uncovered_reasons[(str(sk[0]), str(sk[2]))] = (
                        f"només la poden fer els de la roda ({', '.join(sorted(members))}) "
                        "i cap no està lliure"
                    )
            if n_uncovered:
                _log(f"\nSENSE COBRIR: {n_uncovered} activitat(s) sense cap facultatiu disponible.")
            report = _availability_problem_report(
                keys_by_day, professionals, unavailability_df, **deficit_kwargs,
            )
            if report:
                _log(report)
        # Escriure tot el log a fitxer per inspecció posterior.
        try:
            from pathlib import Path as _Path
            _log_path = _Path("outputs/solver_log.txt")
            _log_path.parent.mkdir(parents=True, exist_ok=True)
            _log_path.write_text("\n".join(solver_log_lines), encoding="utf-8")
        except OSError:
            pass

    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        if status == cp_model.INFEASIBLE:
            return _infeasibility_message(_culprits or _maybe_culprits), [], []
        return "No s'ha trobat solució.", [], []

    text, schedule_rows, metrics_rows = _extract_solution(
        solver, x, professionals, real_professionals, active_professionals,
        slot_keys, slot_rows, unique_days, presential_counts,
        tc_counts, rm_counts, family_imbalance, review_rm_counts,
        pres_dev_l1, max_presential, min_presential,
        spread_tc, max_tc, min_tc, spread_rm, max_rm, min_rm,
        spread_review_rm, max_review_rm, min_review_rm,
        total_family_imbalance, average_capacity_pct,
        pres_flip=pres_flip,
        np_flip=np_flip,
        pres_dev_linf=pres_dev_linf,
        peonada_vars=peonada_vars,
        effective_capacity_pct=effective_capacity_pct,
        uncovered=uncovered,
        uncovered_reasons=uncovered_reasons,
        double_shifts=double_shifts,
    )
    # Quota justa d'aquest mes (amb la seva capacitat): generate_weekday les
    # suma per al target acumulat dels mesos següents de la tanda.
    for row in metrics_rows:
        p = row.get("professional")
        # Parts EXACTES (no arrodonides): l'acumulat les suma i arrodoneix
        # al final.
        row["presential_target"] = round(float(_pres_target_by_p.get(p, 0.0)), 4)
        row["ordinary_target"] = round(float(_tot_target.get(p, 0.0)), 4)
        row["night_target"] = round(float(_night_targets.get(p, 0.0)), 4)
        row["review_targets"] = ";".join(
            f"{t}={round(s, 4)}" for (pp, t), s in sorted(_review_targets.items())
            if pp == p
        )
    return text, schedule_rows, metrics_rows
