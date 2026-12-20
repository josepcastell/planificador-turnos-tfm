"""Equitat/balanç sobre comptadors (presencialitats, no-presencialitats,
màquines ordinàries, dies de treball, TC/RM, revisions). Conjuntament són
les penalitzacions de "spread" entre facultatius actius."""

from src.domain.constants import GUARDS_RESERVED_SLOT_IDS
from src.domain.schedule_format import slot_metric_family
from src.solver.constraints import _slot_groups_from_pairs
from src.solver.normalize import _make_slot_key, _norm_set


def _apportion_by_capacity(total, actius, capacity_pct):
    """Reparteix `total` unitats ENTERES entre `actius` proporcionalment a
    la jornada (`capacity_pct`), amb el mètode del RESIDU MAJOR: la
    diferència d'arrodoniment s'assigna primer als de més jornada
    (round-robin determinista). Retorna {p: int} amb suma == total, o {}
    si no es pot repartir (cap actiu, total ≤ 0 o suma de jornades ≤ 0)."""
    if not actius or total <= 0:
        return {}
    sum_j = sum(max(0, capacity_pct.get(p, 100)) for p in actius)
    if sum_j <= 0:
        return {}
    target = {
        p: int(round(total * max(0, capacity_pct.get(p, 100)) / sum_j))
        for p in actius
    }
    diff = total - sum(target.values())
    ordered = sorted(actius, key=lambda p: -max(0, capacity_pct.get(p, 100)))
    i = 0
    while diff != 0 and ordered:
        p = ordered[i % len(ordered)]
        if diff > 0:
            target[p] += 1
            diff -= 1
        elif target[p] > 0:
            target[p] -= 1
            diff += 1
        i += 1
    return target


def _apportion_capped(total, capacity, limit):
    """Com `_apportion_by_capacity`, però ningú rep més del que pot fer
    (`limit[p]`): la part que no pot fer passa a la resta, en proporció a
    la jornada. Si la càrrega supera el que poden fer entre tots, el
    sobrant no va a ningú (el cobreix el comodí). Retorna {p: int} només
    per als que poden fer alguna cosa."""
    out = {p: 0 for p in capacity if limit.get(p, 0) > 0}
    free = set(out)
    remaining = min(total, sum(limit[p] for p in free))
    while remaining > 0 and free:
        share = _apportion_by_capacity(remaining, sorted(free), capacity)
        if not share:
            break
        full = {p for p in free if share[p] > limit[p]}
        if not full:
            for p in free:
                out[p] = share[p]
            break
        for p in full:
            out[p] = limit[p]
            remaining -= limit[p]
        free -= full
    return out


def _share_bands(total, capacity, limit=None):
    """Part justa de cadascú com a franja entera (mínim, màxim): la part
    exacta (proporcional a la jornada, sense passar del que pot fer —
    `limit`—; el que no hi cap queda per al comodí) arrodonida avall i
    amunt. Amb una part entera, mínim = màxim.

    Per als objectius del tram 1 (setmanals i mensuals). Amb una quota
    entera exacta, el residu de l'arrodoniment anava SEMPRE al primer per
    ordre alfabètic i setmana rere setmana el mateix facultatiu feia una
    activitat de més (amb dos i una activitat al dia, 13 contra 9 al mes);
    l'equitat del tram 3 no ho podia desfer perquè té menys prioritat.
    Amb la franja, qui fa la de més ho decideixen la roda i l'equitat."""
    return {p: _band(s) for p, s in _exact_shares(total, capacity, limit).items()}


def _band(share):
    """Franja entera (mínim, màxim) d'una part exacta."""
    import math
    return (math.floor(share + 1e-9), math.ceil(share - 1e-9))


def _exact_shares(total, capacity, limit=None):
    """Part EXACTA (fraccionària) de cadascú: `total` repartit en proporció
    a `capacity`, sense que ningú passi del seu `limit` (la seva part passa
    als altres; el que no hi cap no va a ningú). Només hi surten els que
    poden fer alguna cosa. Les quotes acumulades entre mesos sumen aquestes
    parts i les arrodoneixen al final: si s'arrodonia cada mes, el residu
    anava sempre al mateix i l'error creixia mes rere mes."""
    lim = limit if limit is not None else {}
    free = {
        p for p in capacity
        if capacity.get(p, 0) > 0 and (limit is None or lim.get(p, 0) > 0)
    }
    remaining = total if limit is None else min(total, sum(lim[p] for p in free))
    share: dict = {p: 0.0 for p in free}
    while free and remaining > 0:
        tot_cap = sum(capacity[p] for p in free)
        full = {
            p for p in free
            if limit is not None and remaining * capacity[p] / tot_cap > lim[p] + 1e-9
        }
        if not full:
            for p in free:
                share[p] = remaining * capacity[p] / tot_cap
            break
        for p in full:
            share[p] = float(lim[p])
            remaining -= lim[p]
        free -= full
    return share


def _cumulative_exact(total_acum, actius, capacity_pct, prior_targets, month_exact):
    """Part exacta ACUMULADA: la suma de les parts exactes dels mesos
    anteriors (`prior_targets`, cadascuna amb la capacitat del seu mes:
    qui va fer vacances no les recupera) més la d'aquest mes. Sense
    `prior_targets` (crides antigues), l'acumulat repartit amb la
    capacitat del mes actual."""
    if prior_targets is None:
        return _exact_shares(
            total_acum, {p: capacity_pct.get(p, 100) for p in actius},
        )
    return {
        p: float(prior_targets.get(p, 0) or 0) + float(month_exact.get(p, 0.0))
        for p in actius
    }


def _cumulative_targets(total_acum, actius, capacity_pct, prior_targets, month_targets):
    """Target ACUMULAT per facultatiu. Amb `prior_targets` (quotes justes
    dels mesos anteriors, cadascuna amb la capacitat del seu mes): la seva
    suma + la quota d'aquest mes. Sense: el total acumulat repartit amb la
    capacitat del mes actual (com abans; feia recuperar les vacances)."""
    if prior_targets is None:
        return _apportion_by_capacity(total_acum, actius, capacity_pct)
    return {
        p: int(prior_targets.get(p, 0) or 0) + int(month_targets.get(p, 0) or 0)
        for p in actius
    }


def _add_count_balance(model, x, active_professionals, professionals, slot_keys,
                       average_capacity_pct, slot_links=None,
                       prior_counts=None, presentiality_filter="PRESENCIAL",
                       name_prefix="pres", exclude_work_modes=(),
                       extra_terms_by_prof=None, review_slots=None,
                       prior_targets=None, limit_by_prof=None):
    """Helper genèric d'equilibri sobre slots d'una presentialitat concreta.
    Comparteix la lògica entre PRESENCIAL i NO_PRESENCIAL:
      · Col·lapsa parells vinculats (OR per (dia, parell-canònic, work_mode,
        posició)), alineat amb `_collapse_linked` a la UI.
      · Target individual proporcional a la jornada efectiva.
      · Minimitza L1 (suma desviacions) + L∞ (màx desviació) mensual.
      · Si rep `prior_counts` (mesos anteriors), afegeix també L1+L∞ sobre
        el comptador ACUMULAT. El target acumulat és la suma de les quotes
        justes de cada mes (`prior_targets` + la d'aquest), calculades amb
        la capacitat de CADA mes: qui era de vacances el mes passat no ha
        de recuperar-ho ara. Sense `prior_targets` (crides antigues), es
        reparteix l'acumulat amb la capacitat del mes actual.
      · `extra_terms_by_prof`: dict {prof: [vars]} amb termes addicionals a
        sumar al comptador d'aquell professional (p.ex. flips per a PRES).
    Retorna (l1_mes, counts_per_p, max_var, min_var, linf_mes, target_per_p,
             cum_l1, cum_linf, cum_max, cum_min, cum_target_per_p)."""
    slot_links = slot_links or []
    extra_terms_by_prof = extra_terms_by_prof or {}
    # Tancament TRANSITIU: amb cadenes (A,B)+(B,C) el bloc sencer [A,B,C]
    # ha de compartir clau canònica — un dict simple de partners
    # sobreescriuria B i partiria el bloc en 2 grups mentre l'acoblament
    # dur força 1 sola persona.
    link_canon: dict[str, str] = {}
    for block in _slot_groups_from_pairs(
        (str(a).strip().upper(), str(b).strip().upper()) for a, b in slot_links
    ):
        canon = min(block)
        for s in block:
            link_canon[s] = canon

    exclude_wm = {str(w).strip().upper() for w in (exclude_work_modes or ())}
    # Defensa: si un slot de revisio acaba al slot_keys amb presentiality
    # PRESENCIAL (cas patològic d'una configuració incorrecta del catàleg),
    # NO ha d'entrar al comptador de presencials. Els slots de revisio
    # estan totalment aïllats del balanç ordinari/presencial.
    review_set = _norm_set(review_slots)
    presential_keys = [
        sk for sk in slot_keys
        if sk[3] == presentiality_filter
        and str(sk[4]).strip().upper() not in exclude_wm
        and str(sk[2]).strip().upper() not in review_set
    ]

    def _group_key(sk):
        sid = str(sk[2]).strip().upper()
        canon = link_canon.get(sid)
        if canon is None:
            return (sk[0], sid, sk[4], sk[5])
        return (sk[0], "__LINK__", canon, sk[4], sk[5])

    groups: dict = {}
    for sk in presential_keys:
        groups.setdefault(_group_key(sk), []).append(sk)

    extra_max = max((len(v) for v in extra_terms_by_prof.values()), default=0)
    target_base = max(1, len(groups))
    max_p = max(1, len(groups) + extra_max)
    presential_counts = {}
    for p in professionals:
        terms = []
        for gidx, (gkey, gkeys) in enumerate(groups.items()):
            xs = [x[p, sk] for sk in gkeys]
            if len(xs) == 1:
                terms.append(xs[0])
            else:
                g_var = model.NewBoolVar(f"{name_prefix}_group_{p}_{gidx}")
                model.AddMaxEquality(g_var, xs)
                terms.append(g_var)
        terms.extend(extra_terms_by_prof.get(p, []))
        var = model.NewIntVar(0, max_p, f"{name_prefix}_count_{p}")
        model.Add(var == (sum(terms) if terms else 0))
        presential_counts[p] = var

    actius = list(active_professionals)
    # Part EXACTA de cadascú, i la desviació es mesura fora de la franja
    # (mínim, màxim): amb una quota entera el residu de l'arrodoniment
    # anava sempre als mateixos. Ningú rep una part que no pot fer (p. ex.
    # qui té una màquina fixa no presencial cada matí): la passa als altres.
    target_p = _exact_shares(
        len(groups),
        {p: average_capacity_pct.get(p, 100) for p in actius},
        limit_by_prof,
    )

    devs = {}
    for p in actius:
        lo, hi = _band(target_p.get(p, 0.0))
        d = model.NewIntVar(0, max_p, f"{name_prefix}_dev_{p}")
        model.Add(d >= presential_counts[p] - hi)
        model.Add(d >= lo - presential_counts[p])
        devs[p] = d

    l1 = model.NewIntVar(0, max_p * max(1, len(actius)), f"{name_prefix}_dev_l1")
    model.Add(l1 == (sum(devs.values()) if devs else 0))
    linf = model.NewIntVar(0, max_p, f"{name_prefix}_dev_linf")
    if devs:
        for d in devs.values():
            model.Add(linf >= d)
    else:
        model.Add(linf == 0)

    max_v = model.NewIntVar(0, max_p, f"max_{name_prefix}")
    min_v = model.NewIntVar(0, max_p, f"min_{name_prefix}")
    if actius:
        active_counts = [presential_counts[p] for p in actius]
        model.AddMaxEquality(max_v, active_counts)
        model.AddMinEquality(min_v, active_counts)
    else:
        model.Add(max_v == 0)
        model.Add(min_v == 0)

    prior = prior_counts or {}
    cum_l1 = model.NewIntVar(0, 1, f"cum_{name_prefix}_dev_l1")
    cum_linf = model.NewIntVar(0, 1, f"cum_{name_prefix}_dev_linf")
    cum_max = model.NewIntVar(0, 1, f"cum_max_{name_prefix}")
    cum_min = model.NewIntVar(0, 1, f"cum_min_{name_prefix}")
    cum_target_by_p: dict = {}
    if actius and prior:
        sum_prior = sum(int(prior.get(p, 0) or 0) for p in actius)
        # target_base (grups reals del mes), NO max_p (que inclou el màxim
        # teòric de flips): amb el target inflat, tots els acumulats queden
        # per sota i el terme L1 perd el gradient (qualsevol repartiment
        # costa gairebé igual).
        total_acum = sum_prior + len(groups)
        cum_target_by_p = _cumulative_exact(
            total_acum, actius, average_capacity_pct, prior_targets, target_p,
        )
        ub_acum = int(max(1, total_acum + 1, sum(cum_target_by_p.values()) + 2))
        cumulative = {}
        for p in actius:
            pr = int(prior.get(p, 0) or 0)
            c = model.NewIntVar(0, ub_acum, f"cum_{name_prefix}_{p}")
            model.Add(c == pr + presential_counts[p])
            cumulative[p] = c
        cum_devs = {}
        for p in actius:
            lo, hi = _band(cum_target_by_p.get(p, 0.0))
            d = model.NewIntVar(0, ub_acum, f"cum_{name_prefix}_dev_{p}")
            model.Add(d >= cumulative[p] - hi)
            model.Add(d >= lo - cumulative[p])
            cum_devs[p] = d
        cum_l1 = model.NewIntVar(0, ub_acum * max(1, len(actius)), f"cum_{name_prefix}_dev_l1")
        model.Add(cum_l1 == (sum(cum_devs.values()) if cum_devs else 0))
        cum_linf = model.NewIntVar(0, ub_acum, f"cum_{name_prefix}_dev_linf")
        for d in cum_devs.values():
            model.Add(cum_linf >= d)
        cum_max = model.NewIntVar(0, ub_acum, f"cum_max_{name_prefix}")
        cum_min = model.NewIntVar(0, ub_acum, f"cum_min_{name_prefix}")
        model.AddMaxEquality(cum_max, list(cumulative.values()))
        model.AddMinEquality(cum_min, list(cumulative.values()))
    else:
        model.Add(cum_l1 == 0)
        model.Add(cum_linf == 0)
        model.Add(cum_max == 0)
        model.Add(cum_min == 0)

    return (l1, presential_counts, max_v, min_v, linf, target_p,
            cum_l1, cum_linf, cum_max, cum_min, cum_target_by_p)


def _add_presentiality_balance(model, x, active_professionals, professionals, slot_keys,
                               slot_rows, average_capacity_pct, pres_flip=None,
                               flippable_keys=None, slot_links=None,
                               prior_presential_counts=None, review_slots=None,
                               np_flip=None, prior_presential_targets=None,
                               limit_by_prof=None):
    """Equilibri de PRESENCIALITATS per facultatiu actiu. Vegeu
    `_add_count_balance` per al detall. Inclou els flips de les DUES
    direccions perquè muten el schedule final i el comptador de l'equitat
    ha de coincidir amb el que veu l'usuari: els PRES flips sumen i els
    NP flips (PRES→NP) resten. EXCLOU les revisions (no compten com a
    presencial al balanç ni al target)."""
    pres_flip = pres_flip or {}
    np_flip = np_flip or {}
    flippable_keys = flippable_keys or []
    # Els slots d'un bloc VINCULAT es col·lapsen al comptador (OR del
    # bloc): restar-hi un flip NP podria baixar del zero i infactibilitzar.
    # Es deixen fora de la resta (tampoc són np-flipables a `core`).
    linked_slot_ids = set()
    for a, b in (slot_links or []):
        linked_slot_ids.add(str(a).strip().upper())
        linked_slot_ids.add(str(b).strip().upper())
    np_by_prof: dict = {}
    for (pp, sk), nf in np_flip.items():
        if str(sk[2]).strip().upper() in linked_slot_ids:
            continue
        np_by_prof.setdefault(pp, []).append(nf)
    extra: dict = {}
    for p in professionals:
        terms_p = [pres_flip[(p, sk)] for sk in flippable_keys if (p, sk) in pres_flip]
        terms_p += [-nf for nf in np_by_prof.get(p, [])]
        if terms_p:
            extra[p] = terms_p
    return _add_count_balance(
        model, x, active_professionals, professionals, slot_keys,
        average_capacity_pct, slot_links=slot_links,
        prior_counts=prior_presential_counts,
        presentiality_filter="PRESENCIAL",
        name_prefix="pres",
        extra_terms_by_prof=extra,
        review_slots=review_slots,
        prior_targets=prior_presential_targets,
        limit_by_prof=limit_by_prof,
    )


def _add_ordinary_machine_balance(model, x, active_professionals, professionals, slot_keys,
                               average_capacity_pct, review_slots, slot_links=None,
                               prior_total_counts=None, peonada_vars=None,
                               peonada_target_per_prof=None, prior_total_targets=None,
                               limit_by_prof=None, prior_peonada_counts=None):
    """Equitat del TOTAL de feina per facultatiu actiu (PRES + NO_PRES,
    peonades incloses), col·lapsant parells vinculats com fa la UI. EXCLOU
    revisions i guàrdies. El comodí (fallback) ha d'estar exclòs dels
    `active_professionals`. L1+L∞ mensual + acumulat sobre la desviació
    fora de la franja de la part justa (vegeu el cos).

    `peonada_vars` (opcional): dict {(p, sk): BoolVar} amb les peonades
    decidides pel solver (vegeu `_add_peonada_monthly_cap`): compten com a
    feina feta (dèficit) però no com a excés. `prior_total_counts` són els
    totals dels mesos anteriors (peonades incloses) i `prior_peonada_counts`
    les seves peonades. `peonada_target_per_prof` es conserva per
    compatibilitat i ja no s'usa.

    Retorna (l1, linf, cum_l1, cum_linf, total_per_p, part_exacta_per_p)."""
    slot_links = slot_links or []
    review = _norm_set(review_slots)
    peonada_vars = peonada_vars or {}
    # Tancament TRANSITIU (vegeu _add_count_balance): un bloc encadenat
    # comparteix una única clau canònica.
    link_canon: dict[str, str] = {}
    for block in _slot_groups_from_pairs(
        (str(a).strip().upper(), str(b).strip().upper()) for a, b in slot_links
    ):
        canon = min(block)
        for s in block:
            link_canon[s] = canon

    machine_keys = [
        sk for sk in slot_keys
        if str(sk[2]).strip().upper() not in review
        and str(sk[2]).strip().upper() not in GUARDS_RESERVED_SLOT_IDS
        and str(sk[4]).strip().upper() != "PEONADA"
    ]

    def _group_key(sk):
        """Clau canònica del grup per al col·lapse:
          · Vinculats: slot_a i slot_b s'unifiquen en una clau canònica
            (la mateixa per als dos), AMB la mateixa presencialitat.
            Així un facultatiu que té el parell sencer (PRES + PRES)
            compta 1 sola vegada per al balanç.
          · Doblats: les 2 files (PRES + NP) tenen el mateix slot_id i
            posició, però DIFERENT presentiality. Incloent-la a la clau,
            les 2 files queden en grups separats → cada facultatiu
            que les cobreix compta 1 vegada per cada posició.

        Doblat + Vinculat: PRES (del doblat) + partner del link en un grup,
        NP (de l'altra meitat del doblat) en un grup separat. El facultatiu
        del parell linkat compta 1; el del NP doblat compta 1."""
        sid = str(sk[2]).strip().upper()
        pres = str(sk[3]).strip().upper()
        canon = link_canon.get(sid)
        if canon is None:
            return (sk[0], sid, sk[4], sk[5], pres)
        return (sk[0], "__LINK__", canon, sk[4], sk[5], pres)

    groups: dict = {}
    for sk in machine_keys:
        groups.setdefault(_group_key(sk), []).append(sk)

    # Index ràpid de peonades per facultatiu (per restar-les del comptador).
    peonadas_by_prof: dict = {}
    for (p_pn, sk_pn), pn_var in peonada_vars.items():
        peonadas_by_prof.setdefault(p_pn, []).append(pn_var)

    max_p = max(1, len(groups))
    # Comptador TOTAL (feina feta, peonades incloses) i ORDINÀRIES (sense
    # les peonades del facultatiu).
    total_counts = {}
    ordinary = {}
    for p in professionals:
        terms = []
        for gidx, (gkey, gkeys) in enumerate(groups.items()):
            xs = [x[p, sk] for sk in gkeys]
            if len(xs) == 1:
                terms.append(xs[0])
            else:
                g_var = model.NewBoolVar(f"tot_group_{p}_{gidx}")
                model.AddMaxEquality(g_var, xs)
                terms.append(g_var)
        total = model.NewIntVar(0, max_p, f"tot_count_{p}")
        model.Add(total == (sum(terms) if terms else 0))
        total_counts[p] = total
        peonadas_p = peonadas_by_prof.get(p, [])
        ordinary[p] = total - sum(peonadas_p) if peonadas_p else total

    actius = list(active_professionals)
    # Part EXACTA de cadascú (proporcional a la jornada, sense passar del
    # que pot fer: `limit_by_prof`) i franja (mínim, màxim) al voltant.
    #   · DÈFICIT: el TOTAL (peonades incloses) per sota del mínim. Abans
    #     quedar curt no costava res i, com que les peonades eren
    #     gratuïtes, la feina de més anava als companys com a peonades
    #     mentre el mateix facultatiu (el primer de la llista, o el de
    #     jornada reduïda) quedava mes rere mes per sota de la seva part.
    #   · EXCÉS: les ORDINÀRIES per sobre del màxim. La feina de més que
    #     algú ha de fer perquè els altres no poden es marca com a peonada
    #     (cost propi, petit, al mateix tram) en lloc de pagar l'excés; per
    #     això el sobrant el fan primer els habituals (fins al sostre de
    #     peonades) i només després el comodí.
    target_p = _exact_shares(
        len(groups),
        {p: average_capacity_pct.get(p, 100) for p in actius},
        limit_by_prof,
    )

    def _dev(name, total_expr, ord_expr, lo, hi, ub):
        short = model.NewIntVar(0, ub, f"{name}_short")
        model.Add(short >= lo - total_expr)
        over = model.NewIntVar(0, ub, f"{name}_over")
        model.Add(over >= ord_expr - hi)
        both = model.NewIntVar(0, 2 * ub, f"{name}_dev")
        model.Add(both == short + over)
        return both

    devs = {}
    for p in actius:
        lo, hi = _band(target_p.get(p, 0.0))
        devs[p] = _dev(f"tot_{p}", total_counts[p], ordinary[p], lo, hi, max_p)

    l1 = model.NewIntVar(0, 2 * max_p * max(1, len(actius)), "tot_dev_l1")
    model.Add(l1 == (sum(devs.values()) if devs else 0))
    linf = model.NewIntVar(0, 2 * max_p, "tot_dev_linf")
    if devs:
        for d in devs.values():
            model.Add(linf >= d)
    else:
        model.Add(linf == 0)

    prior = prior_total_counts or {}
    prior_pn = prior_peonada_counts or {}
    cum_l1 = model.NewIntVar(0, 1, "cum_tot_dev_l1")
    cum_linf = model.NewIntVar(0, 1, "cum_tot_dev_linf")
    if actius and prior:
        sum_prior = sum(int(prior.get(p, 0) or 0) for p in actius)
        total_acum = sum_prior + len(groups)
        cum_target = _cumulative_exact(
            total_acum, actius, average_capacity_pct, prior_total_targets, target_p,
        )
        ub_acum = int(max(1, total_acum + 1, sum(cum_target.values()) + 2))
        cum_devs = {}
        for p in actius:
            lo, hi = _band(cum_target.get(p, 0.0))
            pr = int(prior.get(p, 0) or 0)
            pr_ord = pr - int(prior_pn.get(p, 0) or 0)
            cum_devs[p] = _dev(
                f"cum_tot_{p}", pr + total_counts[p], pr_ord + ordinary[p],
                lo, hi, ub_acum,
            )
        cum_l1 = model.NewIntVar(0, 2 * ub_acum * max(1, len(actius)), "cum_tot_dev_l1")
        model.Add(cum_l1 == (sum(cum_devs.values()) if cum_devs else 0))
        cum_linf = model.NewIntVar(0, 2 * ub_acum, "cum_tot_dev_linf")
        for d in cum_devs.values():
            model.Add(cum_linf >= d)
    else:
        model.Add(cum_l1 == 0)
        model.Add(cum_linf == 0)

    return l1, linf, cum_l1, cum_linf, total_counts, target_p


def _add_tc_rm_balance(model, x, active_professionals, real_professionals, slot_keys,
                       average_capacity_pct, review_slots=None):
    max_p = len(slot_keys)
    max_norm = max_p * 10000
    tc_counts, rm_counts, family_imbalance = {}, {}, {}

    review_set = _norm_set(review_slots)
    tc_family_keys = [
        sk for sk in slot_keys
        if slot_metric_family(sk[2]) == "TC"
        and str(sk[2]).strip().upper() not in review_set
    ]
    rm_family_keys = [
        sk for sk in slot_keys
        if slot_metric_family(sk[2]) == "RM"
        and str(sk[2]).strip().upper() not in review_set
    ]

    for p in real_professionals:
        tc_var = model.NewIntVar(0, max_p, f"tc_count_total_{p}")
        rm_var = model.NewIntVar(0, max_p, f"rm_count_total_{p}")
        diff_var = model.NewIntVar(0, max_p, f"family_diff_total_{p}")
        model.Add(tc_var == sum(x[p, sk] for sk in tc_family_keys))
        model.Add(rm_var == sum(x[p, sk] for sk in rm_family_keys))
        model.AddAbsEquality(diff_var, tc_var - rm_var)
        tc_counts[p] = tc_var
        rm_counts[p] = rm_var
        family_imbalance[p] = diff_var

    norm_tc, norm_rm = {}, {}
    for p in real_professionals:
        cap = max(1, average_capacity_pct.get(p, 100))
        ntc = model.NewIntVar(0, max_norm, f"normalized_tc_{p}")
        nrm = model.NewIntVar(0, max_norm, f"normalized_rm_{p}")
        model.Add(ntc == tc_counts[p] * (10000 // cap))
        model.Add(nrm == rm_counts[p] * (10000 // cap))
        norm_tc[p] = ntc
        norm_rm[p] = nrm

    max_tc = model.NewIntVar(0, max_norm, "max_tc_family")
    min_tc = model.NewIntVar(0, max_norm, "min_tc_family")
    spread_tc = model.NewIntVar(0, max_norm, "spread_tc_family")
    max_rm = model.NewIntVar(0, max_norm, "max_rm_family")
    min_rm = model.NewIntVar(0, max_norm, "min_rm_family")
    spread_rm = model.NewIntVar(0, max_norm, "spread_rm_family")
    for p in active_professionals:
        model.Add(max_tc >= norm_tc[p])
        model.Add(min_tc <= norm_tc[p])
        model.Add(max_rm >= norm_rm[p])
        model.Add(min_rm <= norm_rm[p])
    model.Add(spread_tc == max_tc - min_tc)
    model.Add(spread_rm == max_rm - min_rm)
    return spread_tc, spread_rm, tc_counts, rm_counts, family_imbalance, max_tc, min_tc, max_rm, min_rm


def _fair_share_terms(model, counts, n_items, capacity_pct, limits, tag,
                      prior_counts=None, prior_targets=None):
    """Desviació de cada facultatiu fora de la franja de la seva part justa
    d'un grup de `n_items` activitats: del mes i, si hi ha mesos previs a la
    tanda, de l'acumulat. `counts` {p: IntVar}; `limits` {p: quantes en pot
    fer}; `prior_*` {p: valor}. Retorna (termes, cota_superior, parts)."""
    n = max(1, int(n_items))
    exact = _exact_shares(
        n_items, {p: capacity_pct.get(p, 100) for p in counts}, limits,
    )
    prior_c = prior_counts or {}
    prior_t = prior_targets or {}
    cum_ub = n + sum(int(prior_c.get(p, 0) or 0) for p in counts) + 2
    terms, ub = [], 0
    for p, c in counts.items():
        lo, hi = _band(exact.get(p, 0.0))
        d = model.NewIntVar(0, n, f"{tag}_dev_{p}")
        model.Add(d >= c - hi)
        model.Add(d >= lo - c)
        terms.append(d)
        ub += n
        if prior_c or prior_t:
            pr = int(prior_c.get(p, 0) or 0)
            clo, chi = _band(float(prior_t.get(p, 0) or 0) + exact.get(p, 0.0))
            cd = model.NewIntVar(0, cum_ub, f"{tag}_cum_dev_{p}")
            model.Add(cd >= pr + c - chi)
            model.Add(cd >= clo - pr - c)
            terms.append(cd)
            ub += cum_ub
    return terms, ub, exact


def _add_night_balance(model, x, active_professionals, slot_keys,
                       review_slots=None, capacity_pct=None, can_do=None,
                       prior_counts=None, prior_targets=None):
    """Equitat de NITS (tova): cadascú fa la part de nits que li toca segons
    la jornada i els dies que hi és i en pot fer (`can_do`), al mes i
    acumulat. Abans no n'hi havia: l'equitat del total i de presencials no
    mira la franja, i en un cas un facultatiu en feia 100 i els altres
    entre 17 i 55. Retorna (desviació_total, comptes, parts_exactes)."""
    review_set = _norm_set(review_slots)
    night_keys = [
        sk for sk in slot_keys
        if str(sk[1]).strip().upper() == "NIT"
        and str(sk[2]).strip().upper() not in review_set
    ]
    actius = list(active_professionals)
    counts = {}
    for p in actius:
        c = model.NewIntVar(0, max(1, len(night_keys)), f"night_count_{p}")
        model.Add(c == sum(x[p, sk] for sk in night_keys))
        counts[p] = c
    if not night_keys or not actius or capacity_pct is None:
        spread = model.NewIntVar(0, 0, "night_spread")
        return spread, counts, {}
    allowed = getattr(can_do, "allowed", None) or can_do
    # Una nit per dia i persona: el límit són els DIES amb alguna nit que
    # pot fer, no el nombre d'activitats de nit.
    limits = {
        p: len({sk[0] for sk in night_keys if allowed is None or allowed(p, sk)})
        for p in actius
    }
    def _by_upper(d):
        return {str(k).strip().upper(): v for k, v in (d or {}).items()}
    pc, pt = _by_upper(prior_counts), _by_upper(prior_targets)
    prior_c = {p: pc.get(str(p).strip().upper(), 0) for p in actius}
    prior_t = {p: pt.get(str(p).strip().upper(), 0) for p in actius} if pt else {}
    terms, ub, exact = _fair_share_terms(
        model, counts, len(night_keys), capacity_pct, limits, "night",
        prior_counts=prior_c if prior_counts else None, prior_targets=prior_t,
    )
    spread = model.NewIntVar(0, max(1, ub), "night_spread")
    model.Add(spread == sum(terms))
    return spread, counts, exact


def _add_review_balance(model, x, active_professionals, professionals, slot_rows, slot_keys,
                        review_slots=None, capacity_pct=None, can_do=None,
                        prior_counts=None, prior_targets=None):
    """Equitat de revisions SOFT, per a cada TIPUS de revisió PER SEPARAT
    (p.ex. REVISIO_RM pel seu compte i REVISIO_TC pel seu), sumant-ne els
    resultats. Amb `capacity_pct`: desviació fora de la franja de la part
    justa (proporcional a la jornada i als dies que cadascú hi és i la pot
    fer, `can_do`), del mes i acumulada amb els mesos anteriors de la tanda
    (`prior_counts`/`prior_targets`, claus (facultatiu, tipus)). Abans
    s'igualava el nombre absolut (max−min): qui tenia jornada reduïda o
    tornava de vacances n'havia de fer tantes com els altres. Sense
    `capacity_pct` (crides antigues), l'spread max−min.

    Important: és un balanç NOMÉS entre revisions del MATEIX tipus. NO té
    cap relació amb les màquines ordinàries ni amb el balanç TC/RM de
    màquines: agrupem per l'`slot_id` de la revisió, no per família de
    màquina.

    Separar per tipus és clau: si totes les revisions es comptessin
    juntes, una revisió restringida a un sol facultatiu per elegibilitat
    (p.ex. REVISIO_TC només l'pot fer un) deixaria clavat l'spread global i
    neutralitzaria el repartiment de les altres (REVISIO_RM acabaria
    concentrat en un facultatiu).

    Retorna (spread_total, review_counts_per_prof, max_total, min_total,
    parts_exactes): els tres del mig són sobre el comptador TOTAL de
    revisions (per a l'informe del log/mètriques); `parts_exactes` és
    {(facultatiu, tipus): part exacta del mes} per a l'acumulat."""
    review_set = _norm_set(review_slots)
    review_keys = [
        _make_slot_key(r) for r in slot_rows
        if str(r.slot_id).strip().upper() in review_set
    ]
    max_r = max(1, len(review_keys))
    actius = list(active_professionals)

    # Comptador TOTAL de revisions per facultatiu (per a l'informe).
    review_counts = {}
    for p in professionals:
        rc = model.NewIntVar(0, max_r, f"review_count_{p}")
        model.Add(rc == sum(x[p, sk] for sk in review_keys))
        review_counts[p] = rc

    # Claus agrupades pel TIPUS de revisió (slot_id de la pròpia revisió).
    # NO s'agrupa per família de màquina: cada tipus de revisió s'equilibra
    # pel seu compte.
    keys_by_type: dict[str, list] = {}
    for sk in review_keys:
        keys_by_type.setdefault(str(sk[2]).strip().upper(), []).append(sk)

    # Desviació INDEPENDENT per tipus de revisió; el total és la suma.
    allowed = getattr(can_do, "allowed", None) or can_do
    prior_c = prior_counts or {}
    prior_t = prior_targets or {}
    shares_out: dict = {}
    type_spreads = []
    spread_ub = 0
    for rtype, rkeys in keys_by_type.items():
        rmax = max(1, len(rkeys))
        safe = rtype.replace(" ", "_")
        rcounts = {}
        for p in actius:
            rc = model.NewIntVar(0, rmax, f"review_{safe}_{p}")
            model.Add(rc == sum(x[p, sk] for sk in rkeys))
            rcounts[p] = rc
        if not rcounts:
            continue
        if capacity_pct is None:
            rmax_v = model.NewIntVar(0, rmax, f"max_review_{safe}")
            rmin_v = model.NewIntVar(0, rmax, f"min_review_{safe}")
            rspread = model.NewIntVar(0, rmax, f"spread_review_{safe}")
            model.AddMaxEquality(rmax_v, list(rcounts.values()))
            model.AddMinEquality(rmin_v, list(rcounts.values()))
            model.Add(rspread == rmax_v - rmin_v)
            type_spreads.append(rspread)
            spread_ub += rmax
            continue
        limits = {
            p: sum(1 for sk in rkeys if allowed is None or allowed(p, sk))
            for p in actius
        }
        has_prior = bool(prior_c or prior_t)
        terms, ub, exact = _fair_share_terms(
            model, rcounts, len(rkeys), capacity_pct, limits, f"review_{safe}",
            prior_counts=(
                {p: prior_c.get((str(p).strip().upper(), rtype), 0) for p in actius}
                if has_prior else None
            ),
            prior_targets=(
                {p: prior_t.get((str(p).strip().upper(), rtype), 0) for p in actius}
                if has_prior else None
            ),
        )
        for p in actius:
            shares_out[(p, rtype)] = exact.get(p, 0.0)
        type_spreads.extend(terms)
        spread_ub += ub

    spread = model.NewIntVar(0, max(1, spread_ub), "spread_review_rm")
    model.Add(spread == (sum(type_spreads) if type_spreads else 0))

    # max/min sobre el comptador TOTAL de revisions (per a l'informe).
    max_v = model.NewIntVar(0, max_r, "max_review_rm")
    min_v = model.NewIntVar(0, max_r, "min_review_rm")
    if actius:
        model.AddMaxEquality(max_v, [review_counts[p] for p in actius])
        model.AddMinEquality(min_v, [review_counts[p] for p in actius])
    else:
        model.Add(max_v == 0)
        model.Add(min_v == 0)
    return spread, review_counts, max_v, min_v, shares_out
