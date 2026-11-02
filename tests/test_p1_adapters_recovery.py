import hashlib
import json
import time

import pytest

from platform_app.worker.adapters import EvidenceStorage, LocatorAdapter
from platform_app.worker.engine import Engine
from scripts.recovery import restore, validate_backup
from test_engine import engine, fixture_site, el, step  # noqa: F401


def test_shared_locator_adapter_with_real_chromium(engine):  # noqa: F811
    for kind, value in [
        ("id", "title"),
        ("css", "#title"),
        ("xpath", "//h1[@id='title']"),
        ("text", "Test ready"),
    ]:
        element = el(value, kind, "text")
        assert LocatorAdapter(engine.page).locate(element).count() == 1
        engine.execute(step("ASSERT", {"kind": "text_equals", "expected": "Test ready"}, element), 1000)
        assert engine.probe(element)["success"]

    class MappedLocator:
        def locate(self, element):
            return engine.page.locator("#title")

    isolated = Engine(
        engine.page,
        engine.env,
        lambda: None,
        time.monotonic() + 10,
        lambda _: "",
        locator_adapter=MappedLocator(),
    )
    assert isolated.probe(el("would-not-match"))["success"]


def test_storage_boundary_rejects_escape_and_handles_real_write_failure(tmp_path):
    storage = EvidenceStorage(tmp_path / "evidence")
    for path in ["../outside", str(tmp_path / "outside"), "."]:
        with pytest.raises(ValueError):
            storage.resolve(path)
    blocked = tmp_path / "blocked"
    blocked.write_text("file, not directory", encoding="utf-8")
    with pytest.raises(OSError):
        EvidenceStorage(blocked).target("screenshots/1.png")
    target = storage.target("screenshots/1.png")
    target.write_bytes(b"private artifact")
    assert target.is_file() and target.is_relative_to(storage.root)


def backup_fixture(tmp_path):
    source = tmp_path / "backup"
    source.mkdir()
    (source / "database.sql").write_text("backup placeholder", encoding="utf-8")
    (source / "private-config.json").write_text(
        json.dumps({"database_url": "mysql+pymysql://invalid@127.0.0.1/gp_webautotest"}), encoding="utf-8"
    )
    manifest = {
        "version": 1,
        "files": {
            p.name: {"sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "bytes": p.stat().st_size}
            for p in source.iterdir()
        },
    }
    (source / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return source


def test_recovery_integrity_and_traversal_rejected_before_any_database_access(tmp_path):
    source = backup_fixture(tmp_path)
    assert validate_backup(source)["version"] == 1
    (source / "database.sql").write_text("tampered", encoding="utf-8")
    with pytest.raises(RuntimeError, match="校验失败"):
        validate_backup(source)
    manifest = json.loads((source / "manifest.json").read_text())
    manifest["files"]["../outside"] = {"sha256": "0" * 64, "bytes": 1}
    (source / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(RuntimeError):
        validate_backup(source)


def test_recovery_never_overwrites_platform_or_existing_test_database(tmp_path, monkeypatch):
    source = backup_fixture(tmp_path)
    monkeypatch.setattr("scripts.recovery.check_offline", lambda: None)
    for database in ["gp_webautotest", "gp_webautotest_test", "unknown_business_database"]:
        target = tmp_path / "target.json"
        target.write_text(json.dumps({"database_url": f"mysql+pymysql://invalid@127.0.0.1/{database}"}))
        with pytest.raises(RuntimeError, match="仅允许独立"):
            restore(source, target, tmp_path / "new-recovery" / "storage")
