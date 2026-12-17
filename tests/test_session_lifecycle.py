"""Cicle de vida de les sessions: carregar, canviar, eliminar i restaurar
no poden barrejar les dades d'una sessió (o d'un any) amb les d'una altra
ni perdre la feina feta des de l'últim «Generar»."""

import io
import shutil
import zipfile
from pathlib import Path

import pytest

from src.domain.schemas import CSV_HEADERS
from src.services import session_store
from test_app_smoke import _run_app_in

PROFS_HEADER = CSV_HEADERS["data/professionals.csv"]
RULES_HEADER = CSV_HEADERS["data/planning_rules.csv"]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _rows(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()[1:] if path.exists() else []


def _session(root: Path, name: str, year: int = 2026) -> Path:
    d = root / name
    _write(d / "session.txt", session_store.session_manifest(year, 1, name))
    return d


def _rules_row() -> str:
    return ",".join(["1"] * len(RULES_HEADER.strip().split(","))) + "\n"


def test_loading_a_session_replaces_what_the_previous_one_left(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    # Workspace amb la feina de la sessió A.
    _write(Path("data/professionals.csv"), PROFS_HEADER + "FA,Nom\n")
    _write(Path("data/weekday/template_overrides_2026.csv"), "day,franja,slot_id,op\n2026-03-02,MATI,TIPUS_A_1,add\n")
    _write(Path("outputs/schedule_weekday.csv"), "day,franja,slot_id,professional\n2026-03-02,MATI,TIPUS_A_1,FA\n")
    _write(Path("outputs/schedule_2026_03.csv"), "x\n")
    # La sessió B no s'ha generat mai i no té franges puntuals.
    b = _session(tmp_path / "sessions", "B")
    _write(b / "data/professionals.csv", PROFS_HEADER + "FC,Nom\n")

    session_store.load_session_folder(b, 2026, 1, tmp_path / "pdfs")

    assert _rows(Path("data/professionals.csv")) == ["FC,Nom"]
    assert not Path("data/weekday/template_overrides_2026.csv").exists()
    assert not Path("outputs/schedule_weekday.csv").exists()
    assert not Path("outputs/schedule_2026_03.csv").exists()


def test_a_session_saved_by_an_older_version_keeps_the_current_configuration(tmp_path, monkeypatch):
    # Les sessions antigues no desaven les regles d'equilibri: obrir-ne una
    # no pot buidar les regles (ni el catàleg, ni els facultatius...). Les
    # dades pròpies de la sessió que no hi són, en canvi, es buiden.
    monkeypatch.chdir(tmp_path)
    _write(Path("data/planning_rules.csv"), RULES_HEADER + _rules_row())
    _write(Path("data/professionals.csv"), PROFS_HEADER + "FA,Nom\n")
    _write(Path("data/guards/assignments.csv"), "day,professional_id,guard_kind,notes\n2026-01-13,FA,guardia,\n")
    _write(Path("data/absences/assignments.csv"),
           "absence_type,professional_id,start_day,end_day,notes\nvacances,FA,2026-01-12,2026-01-16,\n")
    old = _session(tmp_path / "sessions", "Antiga")
    _write(old / "data/professionals.csv", PROFS_HEADER + "FA,Nom\n")
    session_store.load_session_folder(old, 2026, 1, tmp_path / "pdfs")
    assert _rows(Path("data/planning_rules.csv")) == [_rules_row().strip()]
    assert _rows(Path("data/guards/assignments.csv")) == []
    assert _rows(Path("data/absences/assignments.csv")) == []


def test_changing_year_does_not_carry_the_other_years_calendar(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    a = _session(tmp_path / "sessions", "A", year=2026)
    _write(a / "outputs/schedule_weekday_2026.csv", "day\n2026-05-04\n")
    # Al workspace hi ha el calendari del 2026; es canvia a 2027 (mai generat).
    _write(Path("outputs/schedule_weekday.csv"), "day\n2026-05-04\n")
    session_store.load_session_folder(a, 2027, 1, tmp_path / "pdfs")
    assert not Path("outputs/schedule_weekday.csv").exists()
    session_store.load_session_folder(a, 2026, 1, tmp_path / "pdfs")
    assert _rows(Path("outputs/schedule_weekday.csv")) == ["2026-05-04"]


def test_legacy_calendar_without_year_only_loads_for_its_own_year(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    old = _session(tmp_path / "sessions", "Antiga", year=2026)
    _write(old / "outputs/schedule_weekday.csv", "day\n2026-05-04\n")
    session_store.load_session_folder(old, 2027, 1, tmp_path / "pdfs")
    assert not Path("outputs/schedule_weekday.csv").exists()
    session_store.load_session_folder(old, 2026, 1, tmp_path / "pdfs")
    assert _rows(Path("outputs/schedule_weekday.csv")) == ["2026-05-04"]


def test_legacy_calendar_is_ignored_once_the_session_has_dated_ones(tmp_path, monkeypatch):
    # session.txt pren l'any de l'àmbit en cada desat: una sessió antiga que
    # ja treballa amb anys (2026 desat amb l'any al nom) i ara és al 2027
    # no ha de carregar el fitxer antic sense any (del 2026) com a 2027.
    monkeypatch.chdir(tmp_path)
    old = _session(tmp_path / "sessions", "Antiga", year=2027)
    _write(old / "outputs/schedule_weekday.csv", "day\n2026-05-04\n")
    _write(old / "outputs/schedule_weekday_2026.csv", "day\n2026-05-04\n")
    session_store.load_session_folder(old, 2027, 1, tmp_path / "pdfs")
    assert not Path("outputs/schedule_weekday.csv").exists()


def test_balance_rules_and_peonada_cap_travel_with_the_session(tmp_path, monkeypatch):
    feina = tmp_path / "feina"
    monkeypatch.chdir(_mk(feina))
    _write(Path("data/planning_rules.csv"), RULES_HEADER + _rules_row())
    _write(Path("data/metrics/extraordinary_activity_cap.txt"), "4")
    sessio = _session(tmp_path / "sessions_feina", "Equip")
    session_store.save_session_folder(sessio, 2026, 1, "Equip", tmp_path / ".last", tmp_path / "pdfs")
    names = zipfile.ZipFile(session_store.export_session_file(sessio, tmp_path / "usb")).namelist()
    assert "data/planning_rules.csv" in names
    assert "data/metrics/extraordinary_activity_cap.txt" in names

    # A l'altre ordinador: s'obre el fitxer i es carrega.
    data = next((tmp_path / "usb").glob("*.zip")).read_bytes()
    casa_sessio = tmp_path / "sessions_casa" / "Equip"
    session_store.import_session_file(data, casa_sessio)
    monkeypatch.chdir(_mk(tmp_path / "casa"))
    session_store.load_session_folder(casa_sessio, 2026, 1, tmp_path / "pdfs")
    assert _rows(Path("data/planning_rules.csv")) == [_rules_row().strip()]
    assert Path("data/metrics/extraordinary_activity_cap.txt").read_text() == "4"


def _mk(d: Path) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    return d


def test_a_version_saved_halfway_is_not_offered(tmp_path, monkeypatch):
    sessio = _session(tmp_path, "Equip")
    _write(sessio / "data/professionals.csv", PROFS_HEADER + "FA,Nom\n")
    _write(sessio / "data/eligibility.csv", "x\n")

    def disc_ple(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(session_store.shutil, "copy2", disc_ple)
    monkeypatch.setattr(session_store.shutil, "copytree", disc_ple)
    with pytest.raises(OSError):
        session_store.create_session_snapshot(sessio)
    assert session_store.list_session_snapshots(sessio) == []


def test_a_failed_replace_from_file_keeps_the_old_session(tmp_path, monkeypatch):
    root = tmp_path / "sessions"
    vella = _session(root, "Equip")
    _write(vella / "data/professionals.csv", PROFS_HEADER + "FA,Vella\n")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("session.txt", session_store.session_manifest(2026, 1, "Equip"))
        zf.writestr("data/professionals.csv", PROFS_HEADER + "FZ,Nova\n")

    real_rename = Path.rename

    def rename(self, target):
        if self.name.startswith(".importacio_"):
            raise PermissionError(5, "Accés denegat (antivirus)")
        return real_rename(self, target)

    monkeypatch.setattr(Path, "rename", rename)
    with pytest.raises(session_store.SessionFileError):
        session_store.import_session_file(buf.getvalue(), vella, replace=True)
    assert session_store.list_session_folders(root) == [vella]
    assert _rows(vella / "data/professionals.csv") == ["FA,Vella"]


# ── Des de l'app ──────────────────────────────────────────────────────────
_SEED = """
from pathlib import Path
from src.domain.schemas import CSV_HEADERS
root = Path('Sessions_planificador')

def write(p, text):
    p = Path(p); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(text, encoding='utf-8')

def mk(name, profs, abs_pid):
    d = root / name
    write(d / 'session.txt', f'year=2026\\nmonth=1\\nsection={name}\\n')
    write(d / 'data/professionals.csv', CSV_HEADERS['data/professionals.csv']
          + ''.join(f'{p},Nom {p}\\n' for p in profs))
    write(d / 'data/absences/assignments.csv',
          'absence_type,professional_id,start_day,end_day,notes\\n'
          f'vacances,{abs_pid},2026-01-12,2026-01-16,\\n')
    write(d / '.carry_forward_seeded', 'x')
    return d
"""

_DELETE_SCRIPT = _SEED + """
import sys
from streamlit.testing.v1 import AppTest
from src.services import auto_shutdown

def fail(msg):
    print('ERROR:', msg, file=sys.stderr); sys.exit(1)

def rows(p):
    return Path(p).read_text(encoding='utf-8').splitlines()[1:]

def ids(p):
    # (l'app hi afegeix sola la fila NONE «Sin refuerzo»)
    return [r.split(',')[0] for r in rows(p) if not r.startswith('NONE,')]

mk('Alfa', ['FA', 'FB'], 'FA')
beta = mk('Beta', ['FC', 'FD'], 'FC')
write(root / '.last_session', 'Alfa')
write(root / '.year_scope_migrated', 'x')

at = AppTest.from_file('app.py', default_timeout=180)
at.run()
if Path(at.session_state['loaded_session_dir']).name != 'Alfa':
    fail('no ha arrencat amb Alfa')
at.button(key='delete_session_button').click().run()
at.button(key='delete_session_button_yes').click().run()
at.run()
if at.exception:
    fail(at.exception[0].value)
if Path(at.session_state['loaded_session_dir']).name != 'Beta':
    fail('la sessio que queda no s ha carregat')
if ids('data/professionals.csv') != ['FC', 'FD']:
    fail('workspace amb els facultatius de la sessio eliminada: %s' % rows('data/professionals.csv'))
at.button(key='sidebar_save_version').click().run()
if ids(beta / 'data/professionals.csv') != ['FC', 'FD']:
    fail('Beta trepitjada: %s' % rows(beta / 'data/professionals.csv'))
if not any('FC' in r for r in rows(beta / 'data/absences/assignments.csv')):
    fail('Beta ha perdut les absencies')

# Eliminar l'ultima: en tancar la finestra no ha de tornar.
at.button(key='delete_session_button').click().run()
at.button(key='delete_session_button_yes').click().run()
if beta.exists():
    fail('Beta no s ha eliminat')
if auto_shutdown._before_exit is not None:
    auto_shutdown._before_exit()
if beta.exists():
    fail('la sessio eliminada ha reaparegut en tancar la finestra')
print('OK')
"""


def test_deleting_a_session_never_overwrites_the_one_that_remains(tmp_path):
    res = _run_app_in(tmp_path, _DELETE_SCRIPT)
    assert res.returncode == 0, res.stderr[-3000:]


_RESTORE_SCRIPT = _SEED + """
import sys, time
from streamlit.testing.v1 import AppTest

def fail(msg):
    print('ERROR:', msg, file=sys.stderr); sys.exit(1)

alfa = mk('Alfa', ['FA', 'FB'], 'FA')
write(root / '.last_session', 'Alfa')
write(root / '.year_scope_migrated', 'x')
at = AppTest.from_file('app.py', default_timeout=180)
at.run()
at.button(key='sidebar_save_version').click().run()
v1 = sorted(p.name for p in (alfa / '_snapshots').iterdir())
time.sleep(1.1)
# Feina nova sense generar (l'autodesat l'escriu només al workspace).
write('data/absences/assignments.csv',
      'absence_type,professional_id,start_day,end_day,notes\\n'
      'vacances,FA,2026-01-12,2026-01-16,\\nbaixa,FB,2026-01-20,2026-01-23,\\n')
sel = [s for s in at.sidebar.selectbox if s.key and s.key.startswith('snapshot_selector_')][0]
sel.set_value(v1[0]).run()
[b for b in at.sidebar.button if b.key and b.key.startswith('restore_snapshot_button_')][0].click().run()
if at.exception:
    fail(at.exception[0].value)
nous = [p for p in (alfa / '_snapshots').iterdir() if p.name not in v1]
if len(nous) != 1:
    fail('no hi ha versio de seguretat: %s' % nous)
if 'FB' not in (nous[0] / 'data/absences/assignments.csv').read_text(encoding='utf-8'):
    fail('la versio de seguretat no conte la feina no desada')
print('OK')
"""


def test_restoring_a_version_keeps_the_unsaved_work_in_the_safety_version(tmp_path):
    res = _run_app_in(tmp_path, _RESTORE_SCRIPT)
    assert res.returncode == 0, res.stderr[-3000:]


_EMPTY_TITLE_SCRIPT = """
import sys
from pathlib import Path
from streamlit.testing.v1 import AppTest

root = Path('Sessions_planificador')
def mk(folder, section):
    d = root / folder
    (d / 'data').mkdir(parents=True, exist_ok=True)
    (d / 'session.txt').write_text(
        'year=2026\\nmonth=1\\nsection=' + section + '\\n', encoding='utf-8')
    (d / 'data' / 'professionals.csv').write_text(
        'professional_id,name,fallback\\nFA,FA,0\\n', encoding='utf-8')
    (d / '.carry_forward_seeded').write_text('x')
mk('Grup_2026', 'Grup 2026')
if @AMB_GRUP@:
    mk('Grup', 'Grup')
(root / '.last_session').write_text('Grup_2026')
(root / '.year_scope_migrated').write_text('x')

at = AppTest.from_file('app.py', default_timeout=120)
at.run()
if at.text_input(key='section_name_for_manifest').value != 'Grup 2026':
    print('ERROR: titol inicial', at.text_input(key='section_name_for_manifest').value, file=sys.stderr); sys.exit(1)
at.text_input(key='section_name_for_manifest').set_value('').run()
if at.exception:
    print('EXCEPCIO:', at.exception[0].value, file=sys.stderr); sys.exit(1)
titol = at.text_input(key='section_name_for_manifest').value
carpeta = Path(at.session_state['loaded_session_dir']).name
carpetes = sorted(p.name for p in root.iterdir() if p.is_dir())
esperades = ['Grup', 'Grup_2026'] if @AMB_GRUP@ else ['Grup_2026']
if titol != 'Grup 2026' or carpeta != 'Grup_2026' or carpetes != esperades:
    print('ERROR:', titol, carpeta, carpetes, file=sys.stderr); sys.exit(1)
print('OK')
"""


@pytest.mark.parametrize("amb_grup", [False, True])
def test_emptying_a_title_ending_in_a_year_restores_it(tmp_path, amb_grup):
    # «Grup 2026» buidat tornava com «Grup»: reanomenava la sessió sense
    # demanar-ho o, si «Grup» ja existia, l'app es rellançava sense parar.
    res = _run_app_in(tmp_path, _EMPTY_TITLE_SCRIPT.replace("@AMB_GRUP@", str(amb_grup)))
    assert res.returncode == 0, res.stderr[-3000:]


def test_loading_a_session_drops_a_pending_balance_proposal(tmp_path, monkeypatch):
    # Una proposta d'equilibri pendent és del calendari que hi havia: en
    # carregar una altra sessió o un altre any s'aplicava al nou.
    monkeypatch.chdir(tmp_path)
    _write(Path("outputs/schedule_weekday_proposta.csv"), "day\n2026-05-04\n")
    s = _session(tmp_path / "sessions", "Altra", year=2027)
    session_store.load_session_folder(s, 2027, 1, tmp_path / "pdfs")
    assert not Path("outputs/schedule_weekday_proposta.csv").exists()
