from pathlib import Path
import argparse
import sys
import pandas as pd

from src.core.data_loader import load_common_data, load_weekday_data
from src.modules.weekday_solver import solve_weekday
from src.services.schedule_io import (
    export_schedule,
    enrich_schedule_with_slot_metadata,
    filter_module_to_month,
    load_stability_assignments,
)


class PlanningInfeasible(RuntimeError):
    """El solver no troba calendari amb aquestes dades (p.ex. dies sense
    prou facultatius). No és un error del programa: l'explicació ja s'ha
    escrit a stdout, així que el CLI surt sense traceback."""


def _read_csv_if_exists(path: Path) -> pd.DataFrame:
    if path.exists() and path.stat().st_size > 0:
        return pd.read_csv(path)
    return pd.DataFrame()


def _filter_out_generated_months(
    df: pd.DataFrame,
    year: int,
    start_month: int,
    end_month: int,
    date_col: str = "day",
) -> pd.DataFrame:
    """Treu les files generades al scope. El scope segueix la mateixa
    regla que `filter_module_to_month`: el MES NATURAL (de l'1 a
    l'últim dia del mes). Regenerar un mes esborra i torna a generar
    exactament els seus dies de calendari."""
    if df.empty or date_col not in df.columns:
        return pd.DataFrame(columns=df.columns)
    out = df.copy()
    dates = pd.to_datetime(out[date_col], errors="coerce")
    generated_scope = (
        (dates.dt.year == year)
        & (dates.dt.month >= start_month)
        & (dates.dt.month <= end_month)
    )
    return out.loc[~generated_scope.fillna(False)].copy()


def _filter_metrics_out_generated_months(
    df: pd.DataFrame,
    year: int,
    start_month: int,
    end_month: int,
) -> pd.DataFrame:
    if df.empty or "year_month" not in df.columns:
        return pd.DataFrame(columns=df.columns)
    out = df.copy()
    year_month = pd.to_datetime(out["year_month"].astype(str) + "-01", errors="coerce")
    generated_scope = (
        (year_month.dt.year == year)
        & (year_month.dt.month >= start_month)
        & (year_month.dt.month <= end_month)
    )
    return out.loc[~generated_scope.fillna(False)].copy()


def _write_combined(
    frames: list[pd.DataFrame],
    output_path: str,
    existing_df: pd.DataFrame | None = None,
    year: int | None = None,
    start_month: int | None = None,
    end_month: int | None = None,
) -> None:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    preserved = pd.DataFrame()
    if (
        existing_df is not None
        and year is not None
        and start_month is not None
        and end_month is not None
    ):
        preserved = _filter_out_generated_months(existing_df, year, start_month, end_month)

    all_frames = [frame for frame in [preserved, *frames] if frame is not None and not frame.empty]
    if not all_frames:
        pd.DataFrame(columns=["day", "franja", "slot_id", "professional"]).to_csv(path, index=False)
        return
    out = pd.concat(all_frames, ignore_index=True).drop_duplicates()
    sort_cols = [col for col in ["day", "franja", "slot_id", "professional"] if col in out.columns]
    out = out.sort_values(sort_cols).reset_index(drop=True)
    out.to_csv(path, index=False)


def _solve_month_to_frame(result: dict, temp_output_path: Path) -> pd.DataFrame:
    temp_output_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        export_schedule(result["schedule"], str(temp_output_path))
        enrich_schedule_with_slot_metadata(str(temp_output_path))
        return _read_csv_if_exists(temp_output_path)
    finally:
        temp_output_path.unlink(missing_ok=True)


def _accumulate_counts_by_presentiality(
    schedule_frames: list[pd.DataFrame],
    review_slots: set[str],
    target_presentiality: str,
    exclude_work_modes: tuple[str, ...] = (),
) -> dict[str, int]:
    """Comptador per facultatiu d'slots amb la presencialitat indicada,
    col·lapsant els BLOCS vinculats com fa el solver: per (dia-setmana,
    franja) segons els templates (+ vincles globals del catàleg), amb
    tancament transitiu. Es fa servir entre mesos perquè el solver del
    mes N rebi l'acumulat dels mesos anteriors."""
    from src.domain.constants import UNCOVERED_PROFESSIONAL, WEEKDAY_CODES
    from src.services.slot_catalog import (
        load_slot_catalog,
        slot_link_pairs,
        slot_link_pairs_by_weekday_franja,
    )
    from src.solver.constraints import _slot_groups_from_pairs

    import sys as _sys
    links_by_wf: dict = {}
    try:
        tdf = pd.read_csv("data/weekday/weekly_slot_templates.csv")
        links_by_wf = {
            k: list(v) for k, v in slot_link_pairs_by_weekday_franja(tdf).items()
        }
    except Exception as _exc:
        links_by_wf = {}
        print(
            f"AVIS: no s'han pogut llegir les vinculacions dels templates ({_exc}); "
            "l'equitat acumulada entre mesos comptara els vinculats per separat.",
            file=_sys.stderr,
        )
    try:
        catalog = load_slot_catalog(Path("data/slot_catalog.csv"))
        global_pairs = list(slot_link_pairs(catalog))
    except Exception as _exc:
        global_pairs = []
        print(
            f"AVIS: no s'ha pogut llegir el cataleg ({_exc}); vinculacions "
            "globals ignorades a l'acumulat entre mesos.",
            file=_sys.stderr,
        )

    canon_cache: dict = {}

    def _canon_map(wd: str, fr: str) -> dict:
        key = (wd, fr)
        if key not in canon_cache:
            pairs = list(links_by_wf.get(key, [])) + global_pairs
            mapping: dict = {}
            for block in _slot_groups_from_pairs(pairs):
                canon = min(block)
                for s in block:
                    mapping[str(s).strip().upper()] = canon
            canon_cache[key] = mapping
        return canon_cache[key]

    review_upper = {str(s).strip().upper() for s in (review_slots or set())}
    target_upper = str(target_presentiality).strip().upper()
    exclude_wm = {str(w).strip().upper() for w in (exclude_work_modes or ())}
    counts: dict[str, int] = {}
    for df in schedule_frames:
        if df is None or df.empty:
            continue
        cols = set(df.columns)
        if not {"day", "slot_id", "presentiality"}.intersection(cols):
            continue
        prof_col = "professional" if "professional" in cols else "professional_id"
        seen_groups: set = set()
        for _, r in df.iterrows():
            sid = str(r.get("slot_id", "") or "").strip().upper()
            pres = str(r.get("presentiality", "") or "").strip().upper()
            wm = str(r.get("work_mode", "") or "").strip().upper()
            prof = str(r.get(prof_col, "") or "").strip().upper()
            if not prof or prof in {"", "NONE", "NAN", UNCOVERED_PROFESSIONAL} or pres != target_upper:
                continue
            if sid in review_upper or wm in exclude_wm:
                continue
            day_str = str(r.get("day", ""))
            try:
                wd = WEEKDAY_CODES[pd.Timestamp(day_str).weekday()]
            except (ValueError, TypeError):
                wd = ""
            fr = str(r.get("franja", "") or "").strip().upper()
            canon = _canon_map(wd, fr).get(sid, sid)
            key = (prof, day_str, canon)
            if key in seen_groups:
                continue
            seen_groups.add(key)
            counts[prof] = counts.get(prof, 0) + 1
    return counts


def _accumulate_presential_counts(
    schedule_frames: list[pd.DataFrame],
    review_slots: set[str],
) -> dict[str, int]:
    """Wrapper compat: presencials. Vegeu _accumulate_counts_by_presentiality."""
    return _accumulate_counts_by_presentiality(schedule_frames, review_slots, "PRESENCIAL")


# Mapatge restriccio_key -> camps a preservar quan es "manté" només
# aquesta restricció. La resta de camps al common/weekday_input es
# blanquejen. Les que no apareixen aquí (guards, template_overrides) es
# preserven sempre perquè es consoliden al pre-procés abans del solver.
#
# Les claus ESTRUCTURALS (eligibility, absences, unavailability per
# guàrdies/postguàrdies) NO surten aquí: s'apliquen SEMPRE (al calendari
# inicial i al definitiu) perquè formen part de la pestanya Estructura.
_KEEP_FIELDS = {
    "comite": {"common.comite"},
    "tolerance": {"common.presential_tolerance"},
    "peonada_cap": {"common.peonada_cap"},
    "preassignments": {"weekday.preassignments"},
    "fixed_machines": {"common.slot_fixed_assignments"},
    "non_working_weekdays": {"professionals.non_working_weekdays"},
    "no_pres_weekdays": {"professionals.no_pres_weekdays"},
    "pres_weekdays": {"professionals.pres_weekdays"},
    "fallback": {"professionals.fallback"},
}


def _accumulate_targets(metrics_frames, column: str) -> dict | None:
    """Suma per facultatiu la quota `column` dels mesos ja generats en
    aquesta tanda. None si no n'hi ha cap (primer mes)."""
    frames = [f for f in metrics_frames if column in f.columns]
    if not frames:
        return None
    out: dict = {}
    for frame in frames:
        for p, value in zip(frame["professional"], frame[column]):
            try:
                v = float(value)
            except (TypeError, ValueError):
                continue
            if v == v:  # NaN fora
                out[str(p)] = out.get(str(p), 0.0) + v
    return out


def _accumulate_review_targets(metrics_frames) -> dict | None:
    """Suma per (facultatiu, tipus) les parts exactes de revisions dels mesos
    ja generats (columna `review_targets`: «TIPUS=part;…»)."""
    frames = [f for f in metrics_frames if "review_targets" in f.columns]
    if not frames:
        return None
    out: dict = {}
    for frame in frames:
        for p, cell in zip(frame["professional"], frame["review_targets"]):
            for item in str(cell if cell == cell else "").split(";"):
                rtype, sep, value = item.partition("=")
                if not sep:
                    continue
                try:
                    key = (str(p).strip().upper(), rtype.strip().upper())
                    out[key] = out.get(key, 0.0) + float(value)
                except (TypeError, ValueError):
                    continue
    return out


def _accumulate_review_counts(schedule_frames, review_slots) -> dict:
    """Revisions fetes per (facultatiu, tipus) als mesos ja generats."""
    from src.domain.constants import UNCOVERED_PROFESSIONAL
    review_upper = {str(s).strip().upper() for s in (review_slots or set())}
    out: dict = {}
    for df in schedule_frames:
        if df is None or df.empty or "slot_id" not in df.columns:
            continue
        prof_col = "professional" if "professional" in df.columns else "professional_id"
        for prof, sid in zip(df[prof_col], df["slot_id"]):
            sid = str(sid or "").strip().upper()
            prof = str(prof or "").strip().upper()
            if sid not in review_upper or prof in {"", "NONE", "NAN", UNCOVERED_PROFESSIONAL}:
                continue
            out[(prof, sid)] = out.get((prof, sid), 0) + 1
    return out


def _accumulate_nights(schedule_frames, review_slots) -> dict:
    """Nits (franja NIT, sense revisions) per facultatiu als mesos ja generats."""
    from src.domain.constants import UNCOVERED_PROFESSIONAL
    review_upper = {str(s).strip().upper() for s in (review_slots or set())}
    out: dict = {}
    for df in schedule_frames:
        if df is None or df.empty or "franja" not in df.columns:
            continue
        prof_col = "professional" if "professional" in df.columns else "professional_id"
        for prof, sid, franja in zip(df[prof_col], df["slot_id"], df["franja"]):
            prof = str(prof or "").strip().upper()
            if (
                str(franja or "").strip().upper() != "NIT"
                or str(sid or "").strip().upper() in review_upper
                or prof in {"", "NONE", "NAN", UNCOVERED_PROFESSIONAL}
            ):
                continue
            out[prof] = out.get(prof, 0) + 1
    return out


def _accumulate_peonades(schedule_frames, review_slots) -> dict:
    """Peonades (work_mode PEONADA) per facultatiu als mesos ja generats."""
    from src.domain.constants import UNCOVERED_PROFESSIONAL
    review_upper = {str(s).strip().upper() for s in (review_slots or set())}
    out: dict = {}
    for df in schedule_frames:
        if df is None or df.empty or "work_mode" not in df.columns:
            continue
        prof_col = "professional" if "professional" in df.columns else "professional_id"
        for prof, sid, wm in zip(df[prof_col], df["slot_id"], df["work_mode"]):
            prof = str(prof or "").strip().upper()
            if (
                str(wm or "").strip().upper() != "PEONADA"
                or str(sid or "").strip().upper() in review_upper
                or prof in {"", "NONE", "NAN", UNCOVERED_PROFESSIONAL}
            ):
                continue
            out[prof] = out.get(prof, 0) + 1
    return out


def _strip_optional_restrictions(
    common: dict, weekday_input: dict, keep: str | None = None,
) -> None:
    """NO-OP. Mantingut per compatibilitat amb les CLI flags antigues
    (`--initial`, `--keep-restriction`). Ara totes les restriccions
    s'apliquen sempre — només hi ha UN calendari (el de la pestanya
    «Calendari»). Aquesta funció és ara un placeholder per evitar
    haver de tocar tot el call site."""
    # Intentionally empty: cap restricció es buida.
    _ = (common, weekday_input, keep)


def generate_weekday(
    year: int, start_month: int, end_month: int,
    stability_from: str | None = None,
    initial: bool = False,
    keep_restriction: str | None = None,
    warm_start: bool = False,
    force_rules_mode: str | None = None,
    schedule_out: str = "outputs/schedule_weekday.csv",
    metrics_out: str = "outputs/metrics_weekday.csv",
    previous_year_schedule: str | None = None,
) -> None:
    common = load_common_data("data")
    if previous_year_schedule:
        # Calendari de l'any anterior: la roda hi continua (vegeu
        # wheel_assignments._carry_offset).
        common["previous_year_schedule"] = _read_csv_if_exists(Path(previous_year_schedule))
    if force_rules_mode is not None:
        # Passada BASE del flux de proposta: es generen les franges tal com
        # estan definides, amb les regles d'equilibri en el mode indicat
        # (normalment "none").
        from src.domain.planning_rules import PlanningRules
        _r = common.get("planning_rules") or PlanningRules.defaults()
        common["planning_rules"] = PlanningRules(
            target_machines=dict(_r.target_machines),
            target_presential=dict(_r.target_presential),
            mode=force_rules_mode,
            balance_activity=_r.balance_activity,
        )
    existing_schedule = _read_csv_if_exists(Path("outputs/schedule_weekday.csv"))
    existing_metrics = _read_csv_if_exists(Path("outputs/metrics_weekday.csv"))
    review_slots = common.get("review_slots") or set()
    schedule_frames = []
    metrics_frames = []
    month_count = max(1, end_month - start_month + 1)
    for month in range(start_month, end_month + 1):
        month_common = common.copy()
        weekday = filter_module_to_month(load_weekday_data("data/weekday", year=year), year, month)
        _cal = weekday.get("calendar_slots")
        if _cal is None or _cal.empty:
            # Mes sense cap activitat (franges buides, o tot el mes festiu):
            # és un mes buit vàlid. Abans avortava tot el trimestre amb
            # «No s'ha pogut generar» i no s'escrivia cap mes.
            print(f"MES_SENSE_ACTIVITATS\t{year}-{month:02d}")
            continue
        if initial:
            # Calendari INICIAL: ignora totes les restriccions opcionals
            # (s'aplicaran al Regenerar).
            _strip_optional_restrictions(month_common, weekday)
        elif keep_restriction:
            # Regenerar per-desplegable: només aplica la restricció
            # indicada; la resta s'esborra. La continuïtat amb el
            # definitiu actual la dóna el `stability_from`.
            _strip_optional_restrictions(
                month_common, weekday, keep=keep_restriction,
            )
        stability_assignments = load_stability_assignments(stability_from, year, month)
        # Cross-month: counts acumulats fins ara dins l'scope generat
        # (mesos anteriors d'aquesta tanda) per PRESENCIAL i NO_PRESENCIAL.
        # El primer mes rep dicts buits.
        prior_pres = _accumulate_counts_by_presentiality(
            schedule_frames, review_slots, "PRESENCIAL")
        prior_nopres = _accumulate_counts_by_presentiality(
            schedule_frames, review_slots, "NO_PRESENCIAL",
            exclude_work_modes=("PEONADA",),
        )
        month_common["prior_no_presential_counts"] = prior_nopres
        # Acumulat del TOTAL (PRES + NP, peonades incloses) i de les
        # peonades per a l'equitat acumulada del total (`cum_tot_l1`/
        # `cum_tot_linf` a core.py).
        prior_nopres_all = _accumulate_counts_by_presentiality(
            schedule_frames, review_slots, "NO_PRESENCIAL",
        )
        month_common["prior_total_machine_counts"] = {
            p: prior_pres.get(p, 0) + prior_nopres_all.get(p, 0)
            for p in set(prior_pres) | set(prior_nopres_all)
        }
        month_common["prior_peonada_counts"] = _accumulate_peonades(
            schedule_frames, review_slots)
        month_common["prior_review_counts"] = _accumulate_review_counts(
            schedule_frames, review_slots)
        month_common["prior_review_targets"] = _accumulate_review_targets(
            metrics_frames)
        month_common["prior_night_counts"] = _accumulate_nights(
            schedule_frames, review_slots)
        month_common["prior_night_targets"] = _accumulate_targets(
            metrics_frames, "night_target")
        # Quotes justes dels mateixos mesos, cadascuna calculada amb la
        # capacitat del seu mes (absències incloses). Sense elles, el target
        # acumulat es repartia amb la capacitat del mes actual i qui havia
        # fet vacances el mes anterior les havia de «recuperar».
        month_common["prior_presential_targets"] = _accumulate_targets(
            metrics_frames, "presential_target")
        month_common["prior_total_machine_targets"] = _accumulate_targets(
            metrics_frames, "ordinary_target")
        # Warm-start: sembra el solver amb el calendari anterior d'aquest
        # mes (hints, sense forçar) perquè el millori en lloc de recomençar.
        warm_month = None
        if (
            warm_start and existing_schedule is not None
            and not existing_schedule.empty
            and "day" in existing_schedule.columns
        ):
            from src.domain.month_scope import in_logical_month
            _wdays = pd.to_datetime(existing_schedule["day"], errors="coerce")
            warm_month = existing_schedule.loc[
                in_logical_month(_wdays, year, month)
            ].copy()
        result = solve_weekday(
            month_common, weekday,
            stability_assignments=stability_assignments,
            prior_presential_counts=prior_pres,
            warm_start_assignments=warm_month,
        )
        print(result["text"])
        if not result["ok"]:
            raise PlanningInfeasible(f"No s'ha pogut generar el planning laborable de {year}-{month:02d}")
        schedule = _solve_month_to_frame(
            result,
            Path(f"outputs/.schedule_weekday_{year}_{month:02d}.tmp.csv"),
        )
        if not schedule.empty:
            schedule_frames.append(schedule)
        if result["metrics"]:
            metrics = pd.DataFrame(result["metrics"])
            metrics.insert(0, "year_month", f"{year}-{month:02d}")
            metrics_frames.append(metrics)

    _write_combined(
        schedule_frames,
        schedule_out,
        existing_schedule,
        year,
        start_month,
        end_month,
    )
    preserved_metrics = _filter_metrics_out_generated_months(
        existing_metrics,
        year,
        start_month,
        end_month,
    )
    metric_output_frames = [frame for frame in [preserved_metrics, *metrics_frames] if not frame.empty]
    if metric_output_frames:
        pd.concat(metric_output_frames, ignore_index=True).to_csv(metrics_out, index=False)
    print(f"Planning laborable generat a {schedule_out}")


def parse_args():
    parser = argparse.ArgumentParser(description="Genera el planning d'entre setmana.")
    # Es manté el positional `part` (només "weekday") per compatibilitat amb
    # la invocació de l'app. Ja no hi ha altres parts de generació.
    parser.add_argument("part", choices=["weekday"])
    parser.add_argument("--year", type=int, required=True)
    parser.add_argument("--start-month", type=int, default=1)
    parser.add_argument("--end-month", type=int, default=12)
    parser.add_argument("--stability-from", default=None)
    parser.add_argument(
        "--initial", action="store_true",
        help="Mode 'calendari inicial': ignora totes les restriccions "
             "opcionals (absències, guàrdies, comitès, elegibilitat, dies "
             "NP/PRES per facultatiu, indisponibilitats, preassignacions "
             "manuals, màquines fixes; tolerància=0, peonada_cap=3).",
    )
    parser.add_argument(
        "--keep-restriction", default=None,
        help="Quan es regenera, aplica NOMÉS aquesta restricció (la resta "
             "s'esborren com a --initial). Claus vàlides: " + ", ".join(
                 sorted(_KEEP_FIELDS.keys())
             ),
    )
    parser.add_argument(
        "--max-seconds", type=int, default=None,
        help="Pressupost de temps del solver per mes (segons). Més temps = "
             "més convergència (millor equilibri/peonades). Fixa "
             "PAC3_SOLVER_MAX_SECONDS per a aquesta execució.",
    )
    parser.add_argument(
        "--warm-start", action="store_true",
        help="Parteix del calendari anterior (outputs/schedule_weekday.csv) "
             "com a punt de partida (hints) i el MILLORA, en lloc de "
             "recomençar de zero. Útil per refinar amb clics repetits.",
    )
    parser.add_argument(
        "--previous-year-schedule", default=None,
        help="Calendari de l'any anterior: les rodes hi continuen el torn "
             "(sense, cada any comencen pel primer de la llista).",
    )
    return parser.parse_args()


def _main() -> None:
    import os
    args = parse_args()
    if args.max_seconds is not None and args.max_seconds > 0:
        os.environ["PAC3_SOLVER_MAX_SECONDS"] = str(args.max_seconds)
    # FLUX DE PROPOSTA (regles d'equilibri amb acceptació de l'usuari):
    # quan hi ha un mode d'equilibri actiu i és una generació completa (no
    # un reajust amb --stability-from ni un --keep-restriction), es fan
    # DUES passades:
    #   1) BASE  — sense regles d'equilibri (les franges manen) → outputs/.
    #   2) PROPOSTA — amb les regles actives, ancorada a la base (stability)
    #      perquè els canvis siguin els MÍNIMS → *_proposta.csv.
    # La UI mostra la diferència i l'usuari decideix si l'aplica.
    from src.domain.planning_rules import PlanningRules as _PR
    _rules_mode = _PR.from_csv(Path("data/planning_rules.csv")).mode
    _two_pass = (
        _rules_mode != "none"
        and not args.stability_from
        and not args.keep_restriction
    )
    if _two_pass:
        print("[Proposta] Passada 1/2: BASE segons les franges (sense regles d'equilibri)")
        generate_weekday(
            args.year, args.start_month, args.end_month,
            stability_from=None,
            initial=args.initial,
            keep_restriction=None,
            warm_start=args.warm_start,
            force_rules_mode="none",
            previous_year_schedule=args.previous_year_schedule,
        )
        print("[Proposta] Passada 2/2: PROPOSTA amb regles d'equilibri (mode "
              f"{_rules_mode}), canvis mínims sobre la base")
        generate_weekday(
            args.year, args.start_month, args.end_month,
            stability_from="outputs/schedule_weekday.csv",
            initial=args.initial,
            keep_restriction=None,
            warm_start=False,
            schedule_out="outputs/schedule_weekday_proposta.csv",
            metrics_out="outputs/metrics_weekday_proposta.csv",
            previous_year_schedule=args.previous_year_schedule,
        )
        print("[Proposta] Llesta: revisa i accepta els canvis a la pestanya Calendari.")
    else:
        # Sense flux de proposta (mode none / reajust): elimina propostes
        # antigues perquè el panell no oferís aplicar un diff OBSOLET sobre
        # el calendari que estem a punt de renovar.
        Path("outputs/schedule_weekday_proposta.csv").unlink(missing_ok=True)
        Path("outputs/metrics_weekday_proposta.csv").unlink(missing_ok=True)
        generate_weekday(
            args.year, args.start_month, args.end_month,
            stability_from=args.stability_from,
            initial=args.initial,
            keep_restriction=args.keep_restriction,
            warm_start=args.warm_start,
            previous_year_schedule=args.previous_year_schedule,
        )


if __name__ == "__main__":
    try:
        _main()
    except PlanningInfeasible as exc:
        sys.exit(f"ERROR: {exc}")
