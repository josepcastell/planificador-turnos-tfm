"""Auto-actualització del codi de l'app (`app.py`, `src/`, `VERSION` i
`requirements.txt`).

El botó de la barra lateral consulta l'última versió publicada al GitHub,
i si n'hi ha una de nova, baixa `app_update.zip` de la release i el reemplaça
en local. NO toca les dades (`data/`, `dades/`) ni el Python del portable.

Per aplicar el codi nou cal **tancar i tornar a obrir** l'app (Python carrega
el codi a memòria a l'inici).

Els paquets de Python no s'instal·len des d'aquí: amb l'app oberta, Windows
té bloquejats els fitxers dels paquets carregats i a la xarxa de la feina
pip pot no arribar a internet. Si la versió nova en necessita d'altres, NO
s'aplica (el codi nou petaria en obrir-lo) i es diu què cal fer.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import tempfile
import urllib.request
import zipfile
from pathlib import Path

OWNER = "josepcastell"
REPO = "planificador-turnos-tfm"
_API_LATEST = f"https://api.github.com/repos/{OWNER}/{REPO}/releases/latest"
_ASSET_URL = f"https://github.com/{OWNER}/{REPO}/releases/latest/download/app_update.zip"
_UA = {"User-Agent": "planner-updater"}
_PIN_RE = re.compile(r"^\s*([A-Za-z0-9_.\-]+)\s*==\s*([^\s;#]+)")


class MissingPackagesError(RuntimeError):
    """La versió nova necessita paquets que aquest Python no té."""


def missing_packages(requirements_text: str) -> list[str]:
    """Paquets fixats (`nom==versió`) que no hi són o tenen una altra versió."""
    from importlib import metadata
    out = []
    for line in requirements_text.splitlines():
        m = _PIN_RE.match(line)
        if not m:
            continue
        name, want = m.groups()
        try:
            have = metadata.version(name)
        except metadata.PackageNotFoundError:
            have = None
        if have != want:
            out.append(f"{name} {want} ({'tens la ' + have if have else 'no el tens'})")
    return out


def current_version(app_root) -> str:
    f = Path(app_root) / "VERSION"
    try:
        return f.read_text(encoding="utf-8").strip() if f.exists() else "0"
    except Exception:
        return "0"


def latest_version(timeout: int = 10) -> str:
    """Tag de l'última release (sense la 'v' inicial). Pot llançar excepció
    (sense connexió, sense releases…)."""
    req = urllib.request.Request(
        _API_LATEST, headers={**_UA, "Accept": "application/vnd.github+json"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    tag = str(data.get("tag_name") or "").strip()
    return tag[1:] if tag[:1].lower() == "v" else tag


_VERSION_RE = re.compile(r"^\s*v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(.*)$", re.IGNORECASE)


def _vtuple(v: str) -> tuple:
    """major.minor.patch i, al final, si és definitiva: «1.11.0» és més nova
    que «1.11.0-rc2» (abans es concatenaven els dígits: «0-rc2» → 2)."""
    m = _VERSION_RE.match(str(v))
    if not m:
        return (0, 0, 0, 0, 0)
    major, minor, patch = (int(g or 0) for g in m.groups()[:3])
    suffix = m.group(4).strip()
    if not suffix:
        return (major, minor, patch, 1, 0)
    digits = "".join(ch for ch in suffix if ch.isdigit())
    return (major, minor, patch, 0, int(digits) if digits else 0)


def is_newer(latest: str, current: str) -> bool:
    if not latest:
        return False
    return _vtuple(latest) > _vtuple(current)


def download_update(timeout: int = 120) -> bytes:
    """Baixa el zip d'actualització (app.py + src/ + VERSION)."""
    req = urllib.request.Request(_ASSET_URL, headers=_UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _zip_root(extract_dir: Path) -> Path:
    """Arrel dins del zip extret on hi ha app.py (per si està anidat un nivell)."""
    if (extract_dir / "app.py").exists():
        return extract_dir
    for sub in extract_dir.iterdir():
        if sub.is_dir() and (sub / "app.py").exists():
            return sub
    return extract_dir


def apply_update(app_root, zip_bytes: bytes) -> None:
    """Reemplaça `src/`, `app.py` i `VERSION` a `app_root` amb el contingut del
    zip. NO toca `data/`, `dades/`, `outputs/`. Fa un *backup-swap* de `src/`
    per no deixar l'app trencada si alguna còpia falla."""
    app_root = Path(app_root)
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile as exc:
        raise ValueError("El fitxer baixat no és un zip vàlid.") from exc

    names = zf.namelist()
    if not any(n == "app.py" or n.endswith("/app.py") for n in names):
        raise ValueError("El paquet d'actualització no és vàlid (falta app.py).")

    with tempfile.TemporaryDirectory() as tmp:
        zf.extractall(tmp)
        root = _zip_root(Path(tmp))
        new_src = root / "src"
        if not new_src.is_dir():
            raise ValueError("El paquet d'actualització no conté la carpeta src/.")
        reqs = root / "requirements.txt"
        missing = missing_packages(reqs.read_text(encoding="utf-8")) if reqs.exists() else []
        if missing:
            raise MissingPackagesError(
                "La versió nova necessita paquets de Python que aquest programa "
                f"no té: {', '.join(missing)}. No s'ha canviat res. Per tenir-la: "
                "desa la sessió amb «Desar com a fitxer…», baixa i descomprimeix "
                "Planner_portable.zip de la pàgina de GitHub i obre-hi la sessió "
                "amb «Obrir una sessió desada en fitxer»."
            )

        _swap_in(app_root, root)


def _swap_in(app_root: Path, root: Path) -> None:
    """Posa el codi nou al seu lloc sense deixar mai l'app a mitges: primer
    es copia tot al costat (src__new_update, *.new_update) i, només quan la
    còpia és sencera, es canvia amb renames. Si res falla, es torna a
    l'estat anterior. Abans el src/ nou es copiava sobre el lloc: si la
    còpia fallava a mitges, l'app quedava amb un src/ incomplet i la còpia
    bona a src__bak_update, que el següent intent esborrava."""
    dst_src = app_root / "src"
    staged_src = app_root / "src__new_update"
    backup = app_root / "src__bak_update"
    files = [n for n in ("app.py", "requirements.txt", "VERSION") if (root / n).exists()]

    # Restes d'un intent anterior interromput: si src/ no hi és, el backup
    # és l'única còpia bona i es restaura; si hi és, el backup sobra.
    if backup.exists():
        if dst_src.exists():
            shutil.rmtree(backup)
        else:
            backup.rename(dst_src)
    for leftover in [staged_src, *(app_root / f"{n}.new_update" for n in files)]:
        if leftover.is_dir():
            shutil.rmtree(leftover)
        elif leftover.exists():
            leftover.unlink()

    # 1) Còpia al costat (l'app encara no s'ha tocat).
    try:
        shutil.copytree(root / "src", staged_src)
        for n in files:
            shutil.copy2(root / n, app_root / f"{n}.new_update")
    except Exception:
        shutil.rmtree(staged_src, ignore_errors=True)
        for n in files:
            (app_root / f"{n}.new_update").unlink(missing_ok=True)
        raise

    # 2) Canvi amb renames, guardant el que hi havia per poder desfer-ho.
    replaced: list[str] = []
    try:
        if dst_src.exists():
            dst_src.rename(backup)
        staged_src.rename(dst_src)
        for n in files:
            if (app_root / n).exists():
                shutil.copy2(app_root / n, app_root / f"{n}.bak_update")
            os.replace(app_root / f"{n}.new_update", app_root / n)
            replaced.append(n)
    except Exception:
        for n in replaced:
            bak = app_root / f"{n}.bak_update"
            if bak.exists():
                os.replace(bak, app_root / n)
        if backup.exists():
            if dst_src.exists():
                shutil.rmtree(dst_src, ignore_errors=True)
            backup.rename(dst_src)
        shutil.rmtree(staged_src, ignore_errors=True)
        for n in files:
            (app_root / f"{n}.new_update").unlink(missing_ok=True)
        raise
    finally:
        for n in files:
            (app_root / f"{n}.bak_update").unlink(missing_ok=True)
    shutil.rmtree(backup, ignore_errors=True)
