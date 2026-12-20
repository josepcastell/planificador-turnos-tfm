from pathlib import Path


WEEKDAY_SCOPE_OPTIONS = ["Mes seleccionat", "Trimestre"]

CATALAN_MONTHS = {
    1: "Gener",
    2: "Febrer",
    3: "Març",
    4: "Abril",
    5: "Maig",
    6: "Juny",
    7: "Juliol",
    8: "Agost",
    9: "Setembre",
    10: "Octubre",
    11: "Novembre",
    12: "Desembre",
}

WEEKDAY_LABELS = ["Dilluns", "Dimarts", "Dimecres", "Dijous", "Divendres", "Dissabte", "Diumenge"]
WEEKDAY_NAMES_BY_INDEX = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"]
WEEKDAY_TEMPLATE_COLUMNS = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY"]
# Llista de slots "llavor" per a una instal·lació NOVA. Es manté BUIDA a
# propòsit: el catàleg comença en blanc i cada servei crea les seves pròpies
# activitats. Així el programa públic no incrusta cap nom de màquina real.
# (S'usa també per ordenar slots; amb la llista buida, s'ordenen alfabèticament.)
CORE_SLOT_IDS: list[str] = []

# Slots gestionats exclusivament des de la pestanya Guàrdies (Calendari base).
# No s'inclouen al catàleg de slots editable per evitar que apareguin als
# templates d'entre setmana / cap de setmana.
GUARDS_RESERVED_SLOT_IDS = {"GD", "POST_GUARDIA", "REFUERZO"}

FRANJA_ORDER = {"MATI": 0, "TARDA": 1, "NIT": 2, "12H": 3}
WORK_MODE_ORDER = {"NORMAL": 0, "PEONADA": 1}
PRESENTIALITY_ORDER = {"PRESENCIAL": 0, "NO_PRESENCIAL": 1}

# Família TC/RM: ja no és una llista hardcoded. Es deriva del nom del slot
# (vegeu src.domain.schedule_format.slot_metric_family): conté "TC" → TC,
# conté "RM" → RM. Així el solver funciona amb qualsevol nom del catàleg.

METRIC_TARGET_CALENDARS = ["Entre setmana"]

# Fitxers de CONFIGURACIÓ que hereta una sessió NOVA de l'anterior. No
# depenen de l'any (els anuals — festius, calendari base — es generen de
# nou). Les màquines fixes, les rodes i les llistes de màquines/llocs hi
# van perquè, sense elles, una sessió nova obliga a reintroduir-ho tot.
CARRY_FORWARD_SESSION_FILES = [
    Path("data/professionals.csv"),
    Path("data/eligibility.csv"),
    Path("data/blocked_shifts.csv"),
    Path("data/slot_catalog.csv"),
    Path("data/maquines.csv"),
    Path("data/llocs.csv"),
    Path("data/weekday/weekly_slot_templates.csv"),
    Path("data/weekday/fixed_machines.csv"),
    Path("data/weekday/wheel_slots.csv"),
    Path("data/absences/assignments.csv"),
    Path("data/comite/assignments.csv"),
    Path("data/weekday/unavailability.csv"),
    Path("data/planning_rules.csv"),
    Path("data/metrics/extraordinary_activity_cap.txt"),
]

ABSENCE_TYPES = [
    "vacances",
    "baixa",
    "permis",
    "assumptes_propis",
    "maternitat_paternitat",
    "formacio",
    "vaga",
    "altres_absencies",
]

# Un comitè (data/comite/assignments.csv) NO genera indisponibilitat: força el
# facultatiu a tenir una màquina de la mateixa ÀREA aquell dia. El "tipus de
# comitè" (comite_type) és una ÀREA LLIURE definida per l'usuari al catàleg —
# el programa no en predefineix cap valor.

# Weekday codes used by the comitè recurrent pattern (matching python's weekday()).
WEEKDAY_CODES = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"]

# Cap facultatiu real és exempt de la quota setmanal. El sentinel virtual
# "NONE" sí que se n'exclou (no és una persona). Els slots de revisió
# (REVISA*) no compten com a màquina, fet que cobreix els casos previs.
QUOTA_EXEMPT_PROFESSIONALS = {"NONE"}

# Activitat que el solver NO ha pogut cobrir (cap facultatiu disponible, o
# el substitut ràpid no ha trobat candidat). Surt al calendari amb aquest
# "professional" i es marca en VERMELL a l'app, al PDF i a l'Excel: potser
# és una màquina a tancar aquell dia. No és una persona: queda fora de
# mètriques, equitat i llistes de facultatius.
UNCOVERED_PROFESSIONAL = "SENSE_COBRIR"

# Slots que compten per a la quota setmanal de màquines: qualsevol slot del
# catàleg que NO sigui de revisió (REVISA*) ni de guàrdia. Es deriva en
# temps d'execució (vegeu src.solver.constraints), sense llista hardcoded.

# NOTA: les antigues constants WEEKLY_MACHINE_QUOTA_HARD,
# WEEKLY_PRESENTIAL_QUOTA_HARD i WEEKLY_MACHINE_SOFT_TARGET s'han
# eliminat. Els valors actuals dels targets per setmana es defineixen
# a PlanningRules (data/planning_rules.csv, editable des de l'UI a
# l'apartat Equilibri).

# Objective function weights (CP-SAT minimization).
# Magnitudes ordered by priority (higher = wins ties): manual metric targets and
# stability dominate everything else; weekly equity (presential/TC-RM spread,
# telework) beats fine balancing (family_imbalance, review_spread).
# Spread terms are scaled by 100 (capacity normalization), so spread weights
# look smaller than they really are vs raw integer counts.
# Ordre acordat amb l'usuari (7 que manen + resta a sota):
#  1 canvis manuals (stability) · 2 franges presencials · 3 targets
#  pres/no-pres (editables + planning_rules) · 4 peonades ≤3/mes ·
#  5 resta a TLD · 6 comitè mateixa localització · 7 guàrdia matí.
SOLVER_WEIGHTS = {
    # Deixar una activitat SENSE COBRIR: l'últim recurs, per sobre de tota
    # la resta (abans la cobertura era dura i, si un dia faltava gent, el
    # model era INFEASIBLE i no sortia cap calendari). Només s'usa quan cap
    # facultatiu (ni el comodí) la pot fer; un no elegible encara té
    # preferència, com quan la cobertura era dura.
    "uncovered": 1_000_000_000,
    # DOBLE FEINA: un facultatiu assumeix més d'una activitat a la mateixa
    # franja (o més d'una presencial el mateix dia). Els llocs de feina
    # s'omplen sí o sí: si no hi ha prou gent, abans una doble feina que una
    # activitat sense cobrir — però mai si es pot evitar.
    "overload": 200_000_000,
    # Tram 2: si hi ha doble feina, activitats d'un altre LLOC i, per sota,
    # d'una altra ACTIVITAT. Per sobre dels objectius NP del mateix tram.
    "double_shift_other_place": 20_000_000,
    "double_shift_other_activity": 10_000_000,
    # Preassignacions FIXES (màquines fixes + canvis manuals): la tova
    # de més pes de totes — abans era dura i un xoc de fixos deixava el
    # model INFEASIBLE; ara es viola el mínim imprescindible.
    "fixed_assignment_violation": 40_000_000,
    # (L'elegibilitat ja no hi és: les exclusions allowed=0 són DURES —
    # vegeu `_add_eligibility_hard`.)
    # Dies de la setmana exclusivament no-presencials (per facultatiu).
    # TOVA però amb pes molt alt: el solver evita assignar slots PRES
    # al facultatiu en aquells dies, però pot infringir si és estrictament
    # necessari per cobrir el calendari. Les revisions queden fora (no
    # compten com a presencial ordinari). Pes 8M: per sobre de les regles
    # d'equilibri (6M) — un compromís de dia d'un facultatiu mana sobre el
    # repartiment de càrrega — i per sota d'elegibilitat (10M).
    "no_pres_weekday_violation": 8_000_000,
    # Dies de la setmana exclusivament presencials (per facultatiu). Mateix
    # pes i lògica que el cas simètric: penalitza NP en aquests dies,
    # revisions excloses.
    "pres_weekday_violation": 8_000_000,
    # 1 — preservar els canvis puntuals que fa l'usuari (en reajustar,
    #     mínim de canvis respecte al pla anterior).
    "stability": 5_000_000,
    # 2 — REGLES D'EQUILIBRI: assolir el target presencial (setmanal o
    # mensual segons el mode). Va DESPRÉS de l'elegibilitat (10M) i dels
    # dies NP/PRES per facultatiu (8M), i per sobre de la roda (5M) i els
    # comitès: si el repartiment de càrrega xoca amb un dia que un
    # facultatiu té marcat, mana el compromís personal del dia.
    # NOTA: l'overage presencial reutilitza aquest mateix pes a core.py.
    "weekly_presential_shortfall": 6_000_000,
    # 3 — acostar-se als targets de dies presencials i no-presencials:
    #     editables a Mètriques (per setmana) + planning_rules (màquines).
    "weekly_overage": 500_000,
    "weekly_shortfall": 500_000,
    # Roda d'assignació (TOVA): trencar un torn de la roda costa car però
    # mai fa el model infactible (cobertura i absències prevalen).
    "wheel_preference": 5_000_000,
    # 5 — TLD comodí: pes ALT (20× el valor inicial 5k) perquè el solver
    #     minimitzi agresivament l'ús de TLD al tier 4, després que el
    #     tier 2 hagi assolit el target NP (peonades emergeixen com a
    #     vàlvula sub-cap per absorbir overage). Així la jerarquia
    #     efectiva és:
    #       tier 2: assolir np_ord = target (peonades emergeixen com cal)
    #       tier 4: dels NP "extra" (sub-cap), convertir TLD→regular_peo
    #     Si poseu TLD al tier 2 directament, el solver es queda encallat
    #     en mínims locals i l'overage augmenta — el separar tiers manté
    #     l'optimitzaci'o ordenada.
    "tld_usage": 100_000,
    # Cada peonada (feina de més que el solver marca a un habitual quan ha
    # de passar de la seva part): per sota del comodí, perquè el sobrant el
    # facin primer els habituals (fins al sostre mensual), i prou perquè no
    # se'n marquin sense necessitat (abans eren gratuïtes i servien per
    # deixar el mateix facultatiu per sota de la seva part).
    "peonada": 30_000,
    # Equitat de PRESENCIALITATS per facultatiu, col·lapsant parells
    # vinculats (igual que fa la UI a Mètriques) i amb target individual
    # proporcional a la jornada. Es minimitza en DUES dimensions:
    #   · L1 (suma de desviacions |count_p − target_p|): dóna gradient a
    #     TOTS els facultatius, no només els extrems → millor convergència.
    #   · L∞ (màx desviació): evita que un facultatiu es quedi enrere.
    "presential_spread_l1": 200_000,
    "presential_spread_max": 400_000,
    # Equitat ACUMULADA (cross-month): si generes mes a mes dins un scope,
    # el solver veu els counts dels mesos previs i minimitza el spread
    # ACUMULAT. Pesos superiors als mensuals: el que importa al final és
    # l'acumulat (el mensual ja és prou bo amb el spread del mes).
    "presential_cum_spread_l1": 300_000,
    "presential_cum_spread_max": 600_000,
    # Equitat de MÀQUINES ORDINÀRIES (PRES + NO_PRES ORD, sense peonades).
    # Pesos alts (per sota dels targets setmanals): l'objectiu final de
    # l'usuari és que TOTS els facultatius tinguin el mateix nombre,
    # amb TLD i peonades com a vàlvula. El L∞ és el sostre dur (cap dev
    # > 1 si possible).
    "ordinary_spread_l1": 500_000,
    "ordinary_spread_max": 2_000_000,
    "ordinary_cum_spread_l1": 700_000,
    "ordinary_cum_spread_max": 2_500_000,
    # Equitats SECUNDÀRIES amb pes baix (només per a desempat). No
    # competeixen amb les principals.
    "tc_rm_balance": 10_000,         # desequilibri intra-facultatiu TC vs RM
    # Equitat de revisions lliures (spread max−min entre facultatius
    # actius). TOVA i de baixa prioritat (tram 4): el solver reparteix
    # les revisions quan no perjudica cap objectiu superior. Les
    # revisions són slots independents (no compten com a màquina), així
    # que aquest terme actua sobretot com a desempat sense fer trade-off
    # amb la cobertura ni l'equitat de màquines.
    "review_spread": 20_000,
    # Equitat de NITS (part segons la jornada, del mes i acumulada). Per
    # sota de l'equitat de presencials i per sobre de les revisions.
    "night_spread": 100_000,
    # 6 — comitè i màquina presencial a la mateixa localització.
    "comite_preferred_machine": 50_000,
    # 7 — guàrdia: prioritzar NO_PRESENCIAL (teletreball) el matí del dia
    # de guàrdia (la tarda i la nit ja queden bloquejades).
    "guard_morning_telework": 40_000,
}
