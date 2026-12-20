"""Actualització del codi: mai deixa l'app a mitges."""

import io
import shutil
import zipfile

import pytest

from src.services import app_update as au


def _zip(version="2.0.0", modules=("m1", "m2", "m3")):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("app.py", f"# app {version}\n")
        zf.writestr("VERSION", version + "\n")
        for m in modules:
            zf.writestr(f"src/services/{m}.py", f"# {m} {version}\n")
    return buf.getvalue()


def _install(root, version="1.0.0", modules=("m1", "m2")):
    (root / "src" / "services").mkdir(parents=True)
    (root / "app.py").write_text(f"# app {version}\n", encoding="utf-8")
    (root / "VERSION").write_text(version + "\n", encoding="utf-8")
    for m in modules:
        (root / "src" / "services" / f"{m}.py").write_text(f"# {m} {version}\n", encoding="utf-8")


def _state(root):
    return {
        str(p.relative_to(root)).replace("\\", "/"): p.read_text(encoding="utf-8")
        for p in sorted(root.rglob("*")) if p.is_file()
    }


def test_update_replaces_code_and_leaves_no_leftovers(tmp_path):
    _install(tmp_path)
    au.apply_update(tmp_path, _zip())
    assert au.current_version(tmp_path) == "2.0.0"
    assert (tmp_path / "src/services/m3.py").exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["VERSION", "app.py", "src"]


def test_a_copy_failing_halfway_leaves_the_old_app_intact(tmp_path, monkeypatch):
    # Disc ple o antivirus al 3r mòdul: abans quedava un src/ incomplet i la
    # còpia bona a src__bak_update, que el següent intent esborrava.
    _install(tmp_path)
    before = _state(tmp_path)
    real_copytree = shutil.copytree

    def flaky_copy(src, dst, *args, **kwargs):
        if str(src).endswith("m3.py"):
            raise OSError(28, "No space left on device")
        return shutil.copy2(src, dst, *args, **kwargs)

    def flaky_copytree(src, dst, *args, **kwargs):
        return real_copytree(src, dst, copy_function=flaky_copy)

    monkeypatch.setattr(shutil, "copytree", flaky_copytree)
    with pytest.raises(OSError):
        au.apply_update(tmp_path, _zip())
    assert _state(tmp_path) == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["VERSION", "app.py", "src"]

    monkeypatch.setattr(shutil, "copytree", real_copytree)
    au.apply_update(tmp_path, _zip())
    assert au.current_version(tmp_path) == "2.0.0"


def test_a_failure_after_the_swap_restores_src_app_and_version_together(tmp_path, monkeypatch):
    _install(tmp_path)
    before = _state(tmp_path)
    real_replace = au.os.replace

    def failing_replace(src, dst):
        if str(dst).endswith("VERSION"):
            raise PermissionError(13, "fitxer obert")
        return real_replace(src, dst)

    monkeypatch.setattr(au.os, "replace", failing_replace)
    with pytest.raises(PermissionError):
        au.apply_update(tmp_path, _zip())
    monkeypatch.setattr(au.os, "replace", real_replace)
    assert _state(tmp_path) == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["VERSION", "app.py", "src"]


def test_an_interrupted_update_with_only_the_backup_left_is_recovered(tmp_path):
    _install(tmp_path)
    (tmp_path / "src").rename(tmp_path / "src__bak_update")
    au.apply_update(tmp_path, _zip())
    assert au.current_version(tmp_path) == "2.0.0"
    assert not (tmp_path / "src__bak_update").exists()


@pytest.mark.parametrize("latest,current,newer", [
    ("1.11.0", "1.11.0-rc2", True),
    ("1.11.0-rc2", "1.11.0", False),
    ("1.11.0-rc3", "1.11.0-rc2", True),
    ("1.12.0", "1.11.1", True),
    ("1.10.0", "1.9.9", True),
    ("v1.11.1", "1.11.1", False),
    ("1.11.1", "0", True),
    ("", "1.0.0", False),
])
def test_version_order(latest, current, newer):
    assert au.is_newer(latest, current) is newer


def _zip_with_requirements(requirements: str) -> bytes:
    buf = io.BytesIO(_zip())
    with zipfile.ZipFile(buf, "a") as zf:
        zf.writestr("requirements.txt", requirements)
    return buf.getvalue()


def test_requirements_travel_with_the_update(tmp_path):
    # Abans només es copiaven app.py, src/ i VERSION: requirements.txt de
    # la instal·lació quedava el de la primera versió.
    _install(tmp_path)
    (tmp_path / "requirements.txt").write_text("vell\n", encoding="utf-8")
    pins = "# capçalera\npytest==" + pytest.__version__ + "\n"
    au.apply_update(tmp_path, _zip_with_requirements(pins))
    assert au.current_version(tmp_path) == "2.0.0"
    assert (tmp_path / "requirements.txt").read_text(encoding="utf-8") == pins


def test_an_update_that_needs_other_packages_is_not_applied(tmp_path):
    # El codi nou petaria en obrir-lo amb els paquets d'ara: no es toca res
    # i el missatge diu quins paquets i què cal fer.
    _install(tmp_path)
    before = _state(tmp_path)
    with pytest.raises(au.MissingPackagesError) as err:
        au.apply_update(tmp_path, _zip_with_requirements(
            "pytest==0.0.1\npaquet-que-no-existeix==1.0\n"))
    assert "pytest 0.0.1 (tens la" in str(err.value)
    assert "paquet-que-no-existeix 1.0 (no el tens)" in str(err.value)
    assert "Planner_portable.zip" in str(err.value)
    assert _state(tmp_path) == before
