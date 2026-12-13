import io
import json
import tarfile

import pytest
from fastapi.testclient import TestClient

from backend.app import main
from backend.app.shared.infrastructure import metrics
from infra.backup import backup


def test_observation_uses_route_templates_and_rejects_public_metrics(monkeypatch):
    monkeypatch.setenv("DORMEOW_METRICS_PEER", "prometheus")
    client = TestClient(main.app)
    assert client.get("/metrics", headers={"X-Forwarded-For": "prometheus"}).status_code == 404
    user_id = "982e4ac1-69a2-44a3-908c-443aed26320a"
    assert client.get(f"/api/v1/users/{user_id}?private=synthetic").status_code == 401
    monkeypatch.setattr(metrics, "getaddrinfo", lambda *_: [(0, 0, 0, "", ("testclient", 0))])
    monkeypatch.setattr(main, "is_ready", lambda _: True)
    response = client.get("/metrics")
    assert response.status_code == 200
    assert 'route="/api/v1/users/{user_id}",status="401"' in response.text
    assert 'le="0.5"' in response.text
    assert "dormeow_ready 1.0" in response.text
    assert user_id not in response.text and "synthetic" not in response.text


def make_bundle(root, number):
    directory = root / f"20261213T000000{number:06d}Z-12345678"
    directory.mkdir()
    head = "a" * 64
    for name, members in (
        ("postgres.tar.gz", {"PG_VERSION": b"17", "global/pg_control": b"fixture"}),
        ("quote-journal.tar.gz", {"head": (head + "\n").encode(), "deletions.jsonl": b""}),
    ):
        with tarfile.open(directory / name, "w:gz") as archive:
            for path, data in members.items():
                info = tarfile.TarInfo(path)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
    manifest = {
        "schema": 1, "id": directory.name,
        "compose_project": "fixture",
        "databases": ["dormeow_auth", "dormeow_finance", "dormeow_quotes"],
        "deletion_journal_head": head,
        "files": {name: backup.digest(directory / name) for name in backup.FILES},
    }
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return directory


def test_backup_verification_and_rotation_preserve_only_seven_successful_sets(tmp_path):
    old = make_bundle(tmp_path, 0)
    for number in range(1, 8):
        make_bundle(tmp_path, number)
    damaged = make_bundle(tmp_path, 8)
    (damaged / "postgres.tar.gz").write_bytes(b"corrupt")
    unfinished = tmp_path / ".staging-interrupted"
    unfinished.mkdir()
    with pytest.raises(backup.BackupError, match="Checksum mismatch"):
        backup.verify(damaged)
    with pytest.raises(FileNotFoundError):
        backup.verify(unfinished)
    backup.rotate(tmp_path, "fixture")
    assert not old.exists()
    assert damaged.exists() and unfinished.exists()
    assert sum(backup.verify(path) is not None for path in tmp_path.iterdir()
               if path not in {damaged, unfinished}) == 7
