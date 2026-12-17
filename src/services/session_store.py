from __future__ import annotations

import filecmp
import io
import os
import shutil
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from src.domain.schemas import CSV_HEADERS


@dataclass(frozen=True)
class SessionFileSpec:
    """Single source of truth for a file in the session lifecycle.

    saved_as: "input" copied input/ "generated" copied output / None transient.
    on_new_session: "keep" left alone / "blank" reinit with blank_header / "delete" removed.
    stored_template: nom amb què es DESA dins la carpeta de sessió quan ha
        de ser diferent del del workspace. Es fa servir per als fitxers
        generats que depenen de l'any però que els generadors llegeixen i
        escriuen sempre amb el mateix nom: desats sense l'any, el 2026 i el
        2027 es trepitjaven la mateixa còpia dins la sessió.
    """
    path_template: str
    saved_as: str | None
    on_new_session: str = "keep"
    blank_header: str | None = None
    stored_template: str | None = None


_SESSION_FILE_REGISTRY: list[SessionFileSpec] = [
    # Festius i calendari base
    SessionFileSpec(
        "data/derived/public_holidays_{year}.csv",
        saved_as="input",
        on_new_session="blank",
        blank_header=CSV_HEADERS["data/derived/public_holidays_{year}.csv"],
    ),
    SessionFileSpec(
        "data/base_calendar_overrides_{year}.csv",
        saved_as="input",
        on_new_session="blank",
        blank_header=CSV_HEADERS["data/base_calendar_overrides_{year}.csv"],
    ),
    SessionFileSpec(
        "data/base_calendar_{year}.csv",
        saved_as="generated",
        on_new_session="delete",
    ),
    SessionFileSpec(
        "data/weekday/day_info.csv",
        saved_as="generated",
        on_new_session="delete",
        stored_template="data/weekday/day_info_{year}.csv",
    ),
    # Franges puntuals i calendaris de mòduls
    SessionFileSpec(
        "data/weekday/template_overrides_{year}.csv",
        saved_as="input",
        on_new_session="delete",
    ),
    SessionFileSpec(
        "data/weekday/calendar_slots.csv",
        saved_as="generated",
        on_new_session="delete",
        stored_template="data/weekday/calendar_slots_{year}.csv",
    ),
    # Indisponibilitats, guàrdies i reduccions
    SessionFileSpec(
        "data/guards/assignments.csv",
        saved_as="input",
        on_new_session="blank", blank_header=CSV_HEADERS["data/guards/assignments.csv"],
    ),
    SessionFileSpec(
        "data/absences/assignments.csv",
        saved_as="input",
        on_new_session="blank", blank_header=CSV_HEADERS["data/absences/assignments.csv"],
    ),
    SessionFileSpec(
        "data/weekday/unavailability.csv",
        saved_as="input",
        on_new_session="blank", blank_header=CSV_HEADERS["data/weekday/unavailability.csv"],
    ),
    # Assignacions manuals
    SessionFileSpec(
        "data/weekday/preassignments.csv",
        saved_as="input",
        on_new_session="blank", blank_header=CSV_HEADERS["data/weekday/preassignments.csv"],
    ),
    SessionFileSpec(
        "data/weekday/fixed_machines.csv",
        saved_as="input",
        on_new_session="blank", blank_header=CSV_HEADERS["data/weekday/fixed_machines.csv"],
    ),
    # Comitès
    SessionFileSpec(
        "data/comite/assignments.csv",
        saved_as="input",
        on_new_session="blank", blank_header=CSV_HEADERS["data/comite/assignments.csv"],
    ),
    # Objectius de mètriques: regles d'equilibri (pestanya Equilibri) i
    # sostre de peonades/mes. No hi eren: no viatjaven amb la sessió (ni amb
    # «Desar com a fitxer») i en canviar de sessió es quedaven les de l'altra.
    SessionFileSpec(
        "data/planning_rules.csv",
        saved_as="input",
    ),
    SessionFileSpec(
        "data/metrics/extraordinary_activity_cap.txt",
        saved_as="input",
    ),
    # Restriccions derivades
    SessionFileSpec(
        "data/derived/guard_constraints_{year}.csv",
        saved_as="generated",
        on_new_session="delete",
    ),
    SessionFileSpec(
        "data/derived/unavailability_from_absences_{year}.csv",
        saved_as="generated",
        on_new_session="delete",
    ),
    SessionFileSpec(
        "data/derived/unavailability_{year}.csv",
        saved_as="generated",
        on_new_session="delete",
    ),
    SessionFileSpec(
        "data/derived/unavailability_weekday_{year}.csv",
        saved_as="generated",
        on_new_session="delete",
    ),
    SessionFileSpec(
        "data/derived/preassignments_weekday_{year}.csv",
        saved_as="generated",
        on_new_session="delete",
    ),
    SessionFileSpec(
        "data/derived/guard_schedule_annotations_{year}.csv",
        saved_as="generated",
        on_new_session="delete",
    ),
    # Planning i mètriques
    SessionFileSpec(
        "outputs/schedule_weekday.csv",
        saved_as="generated",
        on_new_session="delete",
        stored_template="outputs/schedule_weekday_{year}.csv",
    ),
    SessionFileSpec(
        "outputs/metrics_weekday.csv",
        saved_as="generated",
        on_new_session="delete",
        stored_template="outputs/metrics_weekday_{year}.csv",
    ),
    SessionFileSpec(
        "outputs/schedule_weekday_before_reajust.csv",
        saved_as=None,
        on_new_session="delete",
    ),
    # Dades mestres
    SessionFileSpec(
        "data/professionals.csv",
        saved_as="input",
    ),
    SessionFileSpec(
        "data/eligibility.csv",
        saved_as="input",
    ),
    SessionFileSpec(
        "data/blocked_shifts.csv",
        saved_as="input",
        on_new_session="blank", blank_header=CSV_HEADERS["data/blocked_shifts.csv"],
    ),
    # Llistes de Màquines i Llocs: no hi eren, així que no es desaven mai
    # amb la sessió i es perdien en canviar-ne (o d'any).
    SessionFileSpec(
        "data/maquines.csv",
        saved_as="input",
    ),
    SessionFileSpec(
        "data/llocs.csv",
        saved_as="input",
    ),
    SessionFileSpec(
        "data/weekday/weekly_slot_templates.csv",
        saved_as="input",
        on_new_session="blank",
        blank_header=CSV_HEADERS["data/weekday/weekly_slot_templates.csv"],
    ),
    SessionFileSpec(
        "data/slot_catalog.csv",
        saved_as="input",
        on_new_session="blank",
        blank_header=CSV_HEADERS["data/slot_catalog.csv"],
    ),
    SessionFileSpec(
        "data/weekday/wheel_slots.csv",
        saved_as="input",
        on_new_session="blank",
        blank_header=CSV_HEADERS["data/weekday/wheel_slots.csv"],
    ),
]


def _spec_path(spec: SessionFileSpec, year: int) -> Path:
    return Path(spec.path_template.format(year=year))


def _spec_stored_path(spec: SessionFileSpec, year: int) -> Path:
    """Camí RELATIU dins la carpeta de sessió."""
    template = spec.stored_template or spec.path_template
    return Path(template.format(year=year))


def stored_schedule_path(session_dir: Path, year: int) -> Path:
    """On es desa, dins la carpeta de sessió, el calendari generat d'un any."""
    spec = next(s for s in _SESSION_FILE_REGISTRY if s.path_template == "outputs/schedule_weekday.csv")
    return session_dir / _spec_stored_path(spec, year)


def _has_year_versions(session_dir: Path, spec: SessionFileSpec) -> bool:
    """La sessió ja té aquest fitxer desat amb l'any al nom (algun any)."""
    if not spec.stored_template:
        return False
    pattern = Path(spec.stored_template.format(year="[0-9][0-9][0-9][0-9]"))
    folder = session_dir / pattern.parent
    return folder.is_dir() and any(folder.glob(pattern.name))


def safe_session_name(title: str) -> str:
    """Nom de la carpeta d'una sessió a partir del títol del calendari."""
    return "".join(
        ch if ch.isalnum() or ch in {"_", "-"} else "_" for ch in str(title).strip()
    ).strip("_") or "Seccio"


def list_session_folders(root: Path) -> list[Path]:
    if not root.exists():
        return []
    # Les carpetes amb punt (p. ex. una importació a mig fer) no són sessions.
    return sorted(
        [p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")],
        key=lambda p: p.name.lower(),
    )


def read_session_metadata(session_dir: Path) -> dict[str, str]:
    manifest = session_dir / "session.txt"
    if not manifest.exists():
        return {}
    try:
        # errors="replace": un session.txt re-desat en ANSI amb accents no
        # pot deixar l'app inarrencable al boot per un UnicodeDecodeError.
        text = manifest.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    return _parse_manifest(text)


def _parse_manifest(text: str) -> dict[str, str]:
    data = {}
    for line in text.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        data[key.strip()] = value.strip()
    return data


def read_last_session_name(last_session_path: Path, session_root: Path) -> str:
    if not last_session_path.exists():
        return ""
    try:
        name = last_session_path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""
    if not name:
        return ""
    # Sense separadors de ruta: el nom ha de ser un FILL directe de
    # session_root (mai `..` ni subrutes — cap escapada de l'arbre).
    if any(sep in name for sep in ("/", "\\")) or name in {".", ".."}:
        return ""
    return name if (session_root / name).is_dir() else ""


def write_last_session_name(session_dir: Path, last_session_path: Path) -> None:
    last_session_path.parent.mkdir(parents=True, exist_ok=True)
    last_session_path.write_text(session_dir.name, encoding="utf-8")


def infer_section_year_from_session_name(session_name: str, default_year: int) -> tuple[str, int]:
    """(secció, any) a partir del nom de la carpeta de sessió.

    Les sessions NOVES es diuen només «{secció}» (l'any és un àmbit), així
    que el nom sencer és la secció i l'any és el per defecte. Es manté la
    lectura del format antic «{secció}_{any}» per a carpetes que l'usuari
    no hagi migrat: sense això, el títol del calendari es perdria."""
    name = str(session_name or "").strip()
    if "_" in name:
        section_part, year_part = name.rsplit("_", 1)
        # isascii(): `isdigit()` accepta dígits Unicode («²²²²») que després
        # farien petar int().
        if (
            year_part.isascii() and year_part.isdigit()
            and len(year_part) == 4 and section_part
        ):
            return section_part, int(year_part)
    return (name or "Seccio"), default_year


def csv_has_data_rows(path: Path) -> bool:
    if not path.exists() or path.stat().st_size == 0:
        return False
    try:
        for index, line in enumerate(path.read_text(encoding="utf-8").splitlines()):
            if index > 0 and line.strip().strip(","):
                return True
    except UnicodeDecodeError:
        return path.stat().st_size > 0
    return False


def copy_carry_forward_files_to_session(
    session_dir: Path,
    carry_forward_files: list[Path],
    overwrite_existing: bool = False,
    source_root: Path | None = None,
) -> int:
    copied = 0
    for relative_source in carry_forward_files:
        source = source_root / relative_source if source_root else relative_source
        if not source.exists() or source.stat().st_size == 0:
            continue
        target = session_dir / relative_source
        if target.exists() and not overwrite_existing and csv_has_data_rows(target):
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        copied += 1
    return copied


def mark_carry_forward_seeded(session_dir: Path, source_root: Path | None) -> None:
    source_label = str(source_root) if source_root else "workspace"
    (session_dir / ".carry_forward_seeded").write_text(
        f"source={source_label}\nseeded_at={datetime.now().isoformat(timespec='seconds')}\n",
        encoding="utf-8",
    )


def seed_carry_forward_files_if_needed(
    session_dir: Path,
    carry_forward_files: list[Path],
    source_root: Path | None = None,
) -> bool:
    marker = session_dir / ".carry_forward_seeded"
    if marker.exists():
        return False
    copied = copy_carry_forward_files_to_session(
        session_dir,
        carry_forward_files,
        overwrite_existing=False,
        source_root=source_root,
    )
    mark_carry_forward_seeded(session_dir, source_root)
    return copied > 0


def session_input_file_pairs(year: int, month: int) -> list[tuple[Path, Path]]:
    return [
        (_spec_path(s, year), _spec_stored_path(s, year))
        for s in _SESSION_FILE_REGISTRY
        if s.saved_as == "input"
    ]


def session_generated_file_pairs(year: int, month: int) -> list[tuple[Path, Path]]:
    return [
        (_spec_path(s, year), _spec_stored_path(s, year))
        for s in _SESSION_FILE_REGISTRY
        if s.saved_as == "generated"
    ]


def session_file_pairs(year: int, month: int) -> list[tuple[Path, Path]]:
    return session_input_file_pairs(year, month) + session_generated_file_pairs(year, month)


def copy_file_if_needed(source: Path, target: Path) -> bool:
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.resolve() == target.resolve():
        return False
    if target.exists() and source.stat().st_size == target.stat().st_size:
        try:
            if filecmp.cmp(source, target, shallow=False):
                return False
        except OSError:
            pass
    shutil.copy2(source, target)
    return True


def dynamic_session_file_pairs(year: int, pdf_output_dir: Path) -> list[tuple[Path, Path]]:
    pairs: list[tuple[Path, Path]] = []

    for pattern in [f"schedule_{year}_*.csv", f"metrics_weekday_{year}_*.csv"]:
        for source in Path("outputs").glob(pattern):
            if source.is_file():
                pairs.append((source, Path("outputs") / source.name))

    for pattern in [
        f"general_{year}_*.pdf",
        f"general_calendar_{year}_*.pdf",
        f"metrics_{year}_*.pdf",
        f"metrics_{year}_*.xlsx",
    ]:
        for source in pdf_output_dir.glob(pattern):
            if source.is_file():
                pairs.append((source, Path("exports") / source.name))

    for source_dir in pdf_output_dir.glob(f"individual_calendars_{year}_*"):
        if not source_dir.is_dir():
            continue
        for source in source_dir.rglob("*"):
            if source.is_file():
                relative_export = source.relative_to(pdf_output_dir)
                pairs.append((source, Path("exports") / relative_export))

    return pairs


def session_manifest(year: int, month: int, section_name: str, timestamp_label: str = "saved_at") -> str:
    return (
        f"year={year}\n"
        f"month={month}\n"
        f"section={section_name}\n"
        f"{timestamp_label}={datetime.now().isoformat(timespec='seconds')}\n"
    )


def save_session_folder(
    session_dir: Path,
    year: int,
    month: int,
    section_name: str,
    last_session_path: Path,
    pdf_output_dir: Path,
    include_generated: bool = True,
) -> int:
    session_dir.mkdir(parents=True, exist_ok=True)
    copied = 0
    pairs = session_input_file_pairs(year, month)
    if include_generated:
        pairs += session_generated_file_pairs(year, month) + dynamic_session_file_pairs(year, pdf_output_dir)
    for source, relative_target in pairs:
        if source.exists() and source.stat().st_size > 0:
            target = session_dir / relative_target
            if copy_file_if_needed(source, target):
                copied += 1

    (session_dir / "session.txt").write_text(session_manifest(year, month, section_name), encoding="utf-8")
    write_last_session_name(session_dir, last_session_path)
    return copied


def _blank_content(spec: SessionFileSpec, year: int) -> str | None:
    """Capçalera buida d'un fitxer de la sessió, si se'n coneix."""
    if spec.blank_header is not None:
        return spec.blank_header
    return CSV_HEADERS.get(spec.path_template)


def _clear_workspace_file(spec: SessionFileSpec, year: int) -> None:
    """Deixa al workspace la versió «sense dades» d'un fitxer que la sessió
    que es carrega no té: fora si és generat o propi de l'any (calendari,
    canvis puntuals...), capçalera buida si és una dada de la sessió
    (absències, guàrdies, franges, catàleg...).

    La configuració que una sessió nova mai buida (facultatius,
    elegibilitat, llistes de màquines i llocs, regles d'equilibri, sostre de
    peonades: `on_new_session="keep"`) es manté: si no hi és, la sessió es
    va desar amb una versió que encara no la desava, i buidar-la faria
    perdre les regles en obrir-la."""
    path = _spec_path(spec, year)
    if spec.saved_as == "generated" or spec.on_new_session == "delete":
        if path.is_file():
            path.unlink()
    elif spec.on_new_session == "blank" and spec.blank_header is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(spec.blank_header, encoding="utf-8")


def load_session_folder(session_dir: Path, year: int, month: int, pdf_output_dir: Path) -> int:
    """Carrega al workspace la sessió `session_dir` per a l'any `year`.

    SUBSTITUEIX el workspace: els fitxers que la sessió no té per a aquell
    any es buiden o s'esborren. Abans només se'n copiaven els que hi havia,
    i el que quedava de la sessió (o de l'any) anterior —el calendari
    generat, les franges puntuals, els facultatius— es barrejava amb la
    sessió nova i el següent desat l'hi deixava per sempre.

    Una proposta d'equilibri pendent sempre queda descartada: era la
    diferència contra el calendari que es deixa (d'una altra sessió o
    d'un altre any) i aplicar-la el substituïa pel d'aquell altre any."""
    from src.services.balance_proposal import discard_proposal
    discard_proposal()
    copied = 0
    try:
        meta_year = int(read_session_metadata(session_dir).get("year", year))
    except (TypeError, ValueError):
        meta_year = year
    for spec in _SESSION_FILE_REGISTRY:
        if spec.saved_as is None:
            continue
        current_path = _spec_path(spec, year)
        source = session_dir / _spec_stored_path(spec, year)
        if (
            not source.exists() and spec.stored_template and meta_year == year
            and not _has_year_versions(session_dir, spec)
        ):
            # Sessions antigues: el fitxer generat es desava sense l'any.
            # Només val per a l'any de la sessió i mentre la sessió no tingui
            # cap versió amb any: session.txt pren l'any de l'àmbit en cada
            # desat, i el fitxer antic (d'un altre any) entrava al calendari
            # nou i s'hi barrejava en generar.
            alt_source = session_dir / current_path
            source = alt_source if alt_source.exists() else source
        if source.exists() and source.stat().st_size > 0:
            if copy_file_if_needed(source, current_path):
                copied += 1
        else:
            _clear_workspace_file(spec, year)

    session_outputs_dir = session_dir / "outputs"
    for pattern in (f"schedule_{year}_*.csv", f"metrics_weekday_{year}_*.csv"):
        for leftover in Path("outputs").glob(pattern):
            if leftover.is_file() and not (session_outputs_dir / leftover.name).exists():
                leftover.unlink()
    if session_outputs_dir.exists():
        for source in session_outputs_dir.glob(f"schedule_{year}_*.csv"):
            target = Path("outputs") / source.name
            if copy_file_if_needed(source, target):
                copied += 1
        for source in session_outputs_dir.glob(f"metrics_weekday_{year}_*.csv"):
            target = Path("outputs") / source.name
            if copy_file_if_needed(source, target):
                copied += 1

    session_exports_dir = session_dir / "exports"
    if session_exports_dir.exists():
        for source in session_exports_dir.glob(f"general_{year}_*.pdf"):
            target = pdf_output_dir / source.name
            if copy_file_if_needed(source, target):
                copied += 1
        for source in session_exports_dir.glob(f"general_calendar_{year}_*.pdf"):
            target = pdf_output_dir / source.name
            if copy_file_if_needed(source, target):
                copied += 1
        for source in session_exports_dir.glob(f"metrics_{year}_*.pdf"):
            target = pdf_output_dir / source.name
            if copy_file_if_needed(source, target):
                copied += 1
        for source in session_exports_dir.glob(f"metrics_{year}_*.xlsx"):
            target = pdf_output_dir / source.name
            if copy_file_if_needed(source, target):
                copied += 1

        for source_dir in session_exports_dir.glob(f"individual_calendars_{year}_*"):
            if not source_dir.is_dir():
                continue
            for source in source_dir.rglob("*"):
                if not source.is_file():
                    continue
                rel = source.relative_to(session_exports_dir)
                target = pdf_output_dir / rel
                if copy_file_if_needed(source, target):
                    copied += 1
    return copied


SNAPSHOTS_DIRNAME = "_snapshots"


def migrate_year_suffixed_sessions(
    root: Path, last_session_path: Path | None = None,
) -> list[tuple[str, str]]:
    """Migració ÚNICA: les sessions ja no van per any.

    Fins ara la carpeta d'una sessió era «{secció}_{any}», així que
    canviar l'any a la barra lateral obria una sessió DIFERENT i la
    configuració (màquines fixes, rodes, llistes de màquines i llocs) no
    hi era. Ara l'any és només un àmbit dins de la MATEIXA sessió, que
    pot contenir tots els anys alhora.

    Aquesta funció renombra «{secció}_{any}» → «{secció}» quan el nom de
    destí està lliure. Si una secció té CARPETES DE DIVERSOS ANYS, es
    renombra la de l'any més alt i la resta es deixen INTACTES (no
    s'esborra ni es fusiona res mai): l'usuari les veurà a la llista i
    decidirà. Retorna la llista de (nom_antic, nom_nou) renombrats."""
    import re

    if not root.exists():
        return []
    # Marcador: la migració és d'UNA sola vegada. Sense ell s'executaria a
    # cada rerun de Streamlit i es menjaria sessions que l'usuari hagi
    # titulat amb un any a posta («TC 2026» → carpeta TC_2026 → TC).
    marcador = root / ".year_scope_migrated"
    if marcador.exists():
        return []
    # `.+?` (no cobdiciós) + anys plausibles: sense això «Seccio_2026_2027»
    # es migraria en dues passades i «Sala_1234» es prendria per un any.
    patro = re.compile(r"^(?P<base>.+?)_(?P<year>20\d{2})$")
    per_base: dict[str, list[tuple[int, Path]]] = {}
    try:
        contingut = list(root.iterdir())
    except OSError:
        return []
    for p in contingut:
        try:
            if not p.is_dir():
                continue
        except OSError:
            continue
        m = patro.match(p.name)
        if m:
            per_base.setdefault(m.group("base"), []).append(
                (int(m.group("year")), p)
            )

    renombrats: list[tuple[str, str]] = []
    for base, items in sorted(per_base.items()):
        desti = root / base
        if desti.exists():
            continue  # ja hi ha una sessió amb el nom definitiu
        # L'any més alt és el que porta la configuració més recent.
        _any, origen = max(items, key=lambda it: it[0])
        try:
            origen.rename(desti)
        except OSError:
            continue
        renombrats.append((origen.name, desti.name))
        if last_session_path is not None:
            try:
                if (
                    last_session_path.exists()
                    and last_session_path.read_text(
                        encoding="utf-8", errors="replace"
                    ).strip() in {p.name for _y, p in items}
                ):
                    # Apunta a QUALSEVOL any d'aquesta secció, no només al
                    # que s'ha renombrat: si apuntava a un any vell, en
                    # obrir s'obriria la sessió antiga en lloc de la migrada.
                    write_last_session_name(desti, last_session_path)
            except OSError:
                pass
    try:
        marcador.write_text("migrat\n", encoding="utf-8")
    except OSError:
        pass
    return renombrats


def migrate_legacy_session_roots(current_root: Path, legacy_roots: list[Path]) -> int:
    """Migració ÚNICA d'arrels de sessions antigues.

    Versions anteriors del portable guardaven les sessions a l'escriptori
    (Desktop/Sessions_planificador) o dins del paquet (dades/sessions,
    variable PLANNER_SESSION_ROOT del run.bat antic). Si l'arrel ACTUAL no
    té cap sessió i alguna arrel antiga sí, s'hi COPIEN (mai es mou ni
    s'esborra l'original — queda com a còpia de seguretat). Sense això,
    en actualitzar el programa l'usuari obre una app buida i creu que ha
    perdut les dades. Retorna el nombre de sessions migrades."""
    try:
        has_current = current_root.exists() and any(
            p.is_dir() and (p / "session.txt").exists()
            for p in current_root.iterdir()
        )
    except OSError:
        return 0
    if has_current:
        return 0
    migrated = 0
    for legacy in legacy_roots:
        try:
            if not legacy or not legacy.exists() or legacy.resolve() == current_root.resolve():
                continue
            for item in sorted(legacy.iterdir()):
                if not item.is_dir() or not (item / "session.txt").exists():
                    continue
                target = current_root / item.name
                if target.exists():
                    continue
                current_root.mkdir(parents=True, exist_ok=True)
                shutil.copytree(item, target)
                migrated += 1
            last = legacy / ".last_session"
            if migrated and last.exists() and not (current_root / ".last_session").exists():
                shutil.copy2(last, current_root / ".last_session")
        except OSError:
            continue
        if migrated:
            break  # la primera arrel antiga amb sessions guanya
    return migrated


def workspace_has_user_data(year: int) -> bool:
    """Return True if any input working file has non-header content. Used to
    detect autosaved state across app restarts."""
    for spec in _SESSION_FILE_REGISTRY:
        if spec.saved_as != "input":
            continue
        if csv_has_data_rows(_spec_path(spec, year)):
            return True
    return False


def _session_live_items(session_dir: Path):
    for item in session_dir.iterdir():
        # ".restore_staging": residu possible d'una restauració interrompuda.
        if item.name in {SNAPSHOTS_DIRNAME, ".restore_staging"}:
            continue
        yield item


def delete_session_folder(session_dir: Path) -> bool:
    """Elimina completament una sessió guardada i tots els seus snapshots.
    Retorna True si s'ha eliminat la carpeta."""
    if not session_dir.exists():
        return False
    shutil.rmtree(session_dir)
    return True


MAX_SNAPSHOTS = 15


def _prune_old_snapshots(snapshots_root: Path, keep: int = MAX_SNAPSHOTS) -> None:
    """Rotació: conserva només les `keep` versions més recents. Sense
    això les versions (que inclouen PDFs) creixen indefinidament al disc
    del portable."""
    snaps = sorted(
        (p for p in snapshots_root.iterdir() if p.is_dir()),
        key=lambda p: p.name,
    )
    for old in snaps[:-keep] if len(snaps) > keep else []:
        shutil.rmtree(old, ignore_errors=True)


def create_session_snapshot(session_dir: Path) -> Path | None:
    """Còpia recursiva de session_dir dins session_dir/_snapshots/<ts>/.
    Retorna la ruta de la versió, o None si session_dir no existeix.
    Conserva com a màxim MAX_SNAPSHOTS versions (les més recents)."""
    if not session_dir.exists():
        return None
    snapshots_root = session_dir / SNAPSHOTS_DIRNAME
    snapshots_root.mkdir(parents=True, exist_ok=True)
    _prune_old_snapshots(snapshots_root, keep=MAX_SNAPSHOTS - 1)
    base = datetime.now().strftime("%Y%m%d_%H%M%S")
    snapshot_path = snapshots_root / base
    suffix = 1
    while snapshot_path.exists():
        snapshot_path = snapshots_root / f"{base}_{suffix}"
        suffix += 1
    snapshot_path.mkdir(parents=True)
    try:
        for item in _session_live_items(session_dir):
            target = snapshot_path / item.name
            if item.is_dir():
                shutil.copytree(item, target)
            else:
                shutil.copy2(item, target)
    except BaseException:
        # Una versió a mitges no es pot oferir per restaurar.
        shutil.rmtree(snapshot_path, ignore_errors=True)
        raise
    return snapshot_path


def list_session_snapshots(session_dir: Path) -> list[Path]:
    snapshots_root = session_dir / SNAPSHOTS_DIRNAME
    if not snapshots_root.exists():
        return []
    return sorted(
        [p for p in snapshots_root.iterdir() if p.is_dir()],
        key=lambda p: p.name,
        reverse=True,
    )


def restore_session_snapshot(
    snapshot_dir: Path,
    session_dir: Path,
    year: int,
    month: int,
    pdf_output_dir: Path,
) -> int:
    """Substitueix el contingut viu de session_dir (preservant _snapshots/)
    pel de snapshot_dir, i refresca els fitxers de treball.

    ATOMICITAT: primer es fa un snapshot automàtic de seguretat de l'estat
    actual i es prepara TOTA la còpia en un directori d'staging; només
    llavors s'esborra l'estat viu i es mou l'staging al seu lloc. Un tall
    a mig procés mai deixa la sessió buida (com passaria amb el patró
    esborra-primer-copia-després)."""
    if not snapshot_dir.exists() or not session_dir.exists():
        return 0
    # Xarxa de seguretat: versió automàtica de l'estat que estem a punt
    # de substituir (recuperable des del desplegable de versions).
    create_session_snapshot(session_dir)
    staging = session_dir / ".restore_staging"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    try:
        for item in snapshot_dir.iterdir():
            target = staging / item.name
            if item.is_dir():
                shutil.copytree(item, target)
            else:
                shutil.copy2(item, target)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    # L'staging està complet: ara sí, substituïm l'estat viu.
    for item in list(_session_live_items(session_dir)):
        if item.name == staging.name:
            continue
        if item.is_dir():
            shutil.rmtree(item)
        else:
            item.unlink()
    for item in list(staging.iterdir()):
        shutil.move(str(item), str(session_dir / item.name))
    staging.rmdir()
    return load_session_folder(session_dir, year, month, pdf_output_dir)


# ── Sessió en un sol fitxer (per portar-la a un altre ordinador) ──────────
class SessionFileError(ValueError):
    """El fitxer no és una sessió del planificador (o no es pot obrir)."""


def export_session_file(session_dir: Path, target_dir: Path) -> Path:
    """Desa la sessió en un sol fitxer .zip a `target_dir`, per obrir-la en
    un altre ordinador amb «Obrir una sessió desada en fitxer». Hi va tot
    menys les versions guardades (són còpies locals i ocupen molt). Si ja hi
    ha un fitxer del mateix dia, se substitueix."""
    target_dir = Path(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d")
    target = target_dir / f"Planificador_{session_dir.name}_{stamp}.zip"
    tmp = target.with_name(target.name + ".tmp")
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for item in _session_live_items(session_dir):
                files = [item] if item.is_file() else sorted(p for p in item.rglob("*") if p.is_file())
                for path in files:
                    zf.write(path, path.relative_to(session_dir).as_posix())
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return target


def _session_zip(data: bytes) -> zipfile.ZipFile:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise SessionFileError("El fitxer no és un .zip vàlid.") from exc
    names = zf.namelist()
    if "session.txt" not in names:
        zf.close()
        raise SessionFileError(
            "El fitxer no és una sessió del planificador (hi falta session.txt)."
        )
    for name in names:
        parts = Path(name).parts
        if name.startswith(("/", "\\")) or ":" in name or ".." in parts:
            zf.close()
            raise SessionFileError(f"El fitxer conté una ruta no permesa: {name}")
    return zf


def read_session_file_manifest(data: bytes) -> dict[str, str]:
    """Dades de la sessió (secció, any, data de desat) d'un fitxer .zip."""
    with _session_zip(data) as zf:
        return _parse_manifest(zf.read("session.txt").decode("utf-8", errors="replace"))


def import_session_file(data: bytes, session_dir: Path, replace: bool = False) -> Path:
    """Obre una sessió desada en fitxer a la carpeta `session_dir`. Si ja hi
    és i `replace`, abans se'n desa una versió (recuperable des de Versions
    de la sessió) i se'n substitueix el contingut; les versions es conserven.
    Sense `replace`, una carpeta existent és un error."""
    session_dir = Path(session_dir)
    if session_dir.exists() and not replace:
        raise SessionFileError(f"Ja existeix una sessió «{session_dir.name}».")
    staging = session_dir.parent / f".importacio_{session_dir.name}"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    try:
        with _session_zip(data) as zf:
            for name in zf.namelist():
                first = name.split("/", 1)[0]
                if first in {SNAPSHOTS_DIRNAME, ".restore_staging"} or name.endswith("/"):
                    continue
                target = staging / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(zf.read(name))
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    if session_dir.exists():
        create_session_snapshot(session_dir)
        # La sessió vella s'aparta SENCERA d'un sol cop: si algun fitxer és
        # obert (un PDF, l'Excel), el rename falla i no es toca res. Esborrar
        # fitxer a fitxer la podia deixar mig buida.
        old = session_dir.parent / f".substituida_{session_dir.name}"
        if old.exists():
            # Residu d'una substitució interrompuda: s'aparta amb un altre
            # nom (mai s'esborra: pot ser l'única còpia d'aquella sessió).
            old.rename(old.with_name(f"{old.name}_{datetime.now():%Y%m%d_%H%M%S}"))
        try:
            session_dir.rename(old)
        except OSError as exc:
            shutil.rmtree(staging, ignore_errors=True)
            raise SessionFileError(
                f"No es pot substituir «{session_dir.name}»: tanca els fitxers "
                f"oberts de la sessió (PDF, Excel) i torna-ho a provar. ({exc})"
            ) from exc
        try:
            staging.rename(session_dir)
        except OSError as exc:
            # La sessió vella torna al seu lloc: no pot desaparèixer.
            old.rename(session_dir)
            shutil.rmtree(staging, ignore_errors=True)
            raise SessionFileError(
                f"No s'ha pogut substituir «{session_dir.name}» (la sessió "
                f"anterior es manté). Torna-ho a provar. ({exc})"
            ) from exc
        if (old / SNAPSHOTS_DIRNAME).exists():
            shutil.move(str(old / SNAPSHOTS_DIRNAME), str(session_dir / SNAPSHOTS_DIRNAME))
        shutil.rmtree(old, ignore_errors=True)
    else:
        staging.rename(session_dir)
    return session_dir


def blank_session_files(year: int) -> dict[str, str]:
    return {
        spec.path_template.format(year=year): spec.blank_header
        for spec in _SESSION_FILE_REGISTRY
        if spec.blank_header is not None
    }


def reset_current_workspace_for_new_session(year: int, include_master_data: bool = False) -> None:
    """Buida el workspace per a una sessió nova. Les dades mestres
    (facultatius, elegibilitat, llistes, regles) es conserven perquè una
    sessió nova les hereta; amb `include_master_data` també es buiden (en
    eliminar l'última sessió, que no n'ha de deixar cap rastre)."""
    for relative_path, content in blank_session_files(year).items():
        path = Path(relative_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    if include_master_data:
        for spec in _SESSION_FILE_REGISTRY:
            if spec.saved_as == "input" and spec.blank_header is None:
                path = _spec_path(spec, year)
                content = _blank_content(spec, year)
                if content is not None:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(content, encoding="utf-8")
                elif path.is_file():
                    path.unlink()

    files_to_remove: list[Path] = [
        _spec_path(spec, year)
        for spec in _SESSION_FILE_REGISTRY
        if spec.on_new_session == "delete"
    ]
    files_to_remove.extend(Path("outputs").glob(f"schedule_{year}_*.csv"))
    files_to_remove.extend(Path("outputs").glob(f"metrics_weekday_{year}_*.csv"))

    for path in files_to_remove:
        if path.exists() and path.is_file():
            path.unlink()


def create_empty_session_folder(
    session_dir: Path,
    year: int,
    section_name: str,
    carry_forward_files: list[Path],
    carry_forward_source: Path | None = None,
) -> None:
    session_dir.mkdir(parents=True, exist_ok=True)
    for relative_path, content in blank_session_files(year).items():
        path = session_dir / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    copy_carry_forward_files_to_session(
        session_dir,
        carry_forward_files,
        overwrite_existing=True,
        source_root=carry_forward_source,
    )
    mark_carry_forward_seeded(session_dir, carry_forward_source)

    (session_dir / "session.txt").write_text(
        session_manifest(year, 1, section_name, timestamp_label="created_at"),
        encoding="utf-8",
    )
