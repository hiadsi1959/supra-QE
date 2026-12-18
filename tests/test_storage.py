#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Déplacement des sorties vers un autre disque."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))

import supra_api  # noqa: E402
import supra_storage as SSTOR  # noqa: E402


@pytest.fixture
def client():
    supra_api.app.config["TESTING"] = True
    with supra_api.app.test_client() as c:
        yield c


@pytest.fixture(autouse=True)
def _reset_storage_job():
    SSTOR.reset_job()
    yield
    SSTOR.reset_job()


def _post(client, route, payload):
    return client.post(route, data=json.dumps(payload), content_type="application/json")


def test_dest_blocked_system_paths(tmp_path):
    src = tmp_path / "outputs"
    src.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    assert SSTOR.dest_blocked_reason(Path("/etc/passwd"), src, repo)
    assert SSTOR.dest_blocked_reason(Path("/usr/local"), src, repo)
    assert SSTOR.dest_blocked_reason(src, src, repo)
    nested = src / "inside"
    assert SSTOR.dest_blocked_reason(nested, src, repo)
    inside_repo = repo / "data"
    assert SSTOR.dest_blocked_reason(inside_repo, src, repo)


def test_update_config_preserves_other_keys(tmp_path):
    cfg = tmp_path / "config.env"
    cfg.write_text('export QE_BIN_DIR="/opt/qe/bin"\nexport SUPRA_OUTPUTS_DIR="/old"\n')
    SSTOR.update_config_outputs_dir(tmp_path, Path("/mnt/data/supra-outputs"))
    text = cfg.read_text()
    assert 'QE_BIN_DIR="/opt/qe/bin"' in text
    assert 'SUPRA_OUTPUTS_DIR="/mnt/data/supra-outputs"' in text
    assert text.count("SUPRA_OUTPUTS_DIR") == 1


def test_api_storage_disks(client):
    r = client.get("/api/storage/disks")
    assert r.status_code == 200
    data = r.get_json()
    assert data["ok"] is True
    assert "disks" in data
    assert "outputs" in data
    assert "relocate" in data


def test_api_relocate_rejects_etc(client, monkeypatch):
    monkeypatch.setattr(supra_api, "_qe_jobs_busy", lambda: False)
    r = _post(client, "/api/storage/relocate", {"dest": "/etc/supra-outputs"})
    assert r.status_code == 400, r.get_json()
    assert r.get_json()["ok"] is False


def test_api_relocate_copy_symlink(client, tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    src = repo / "outputs"
    src.mkdir(parents=True)
    (src / "Nb").mkdir()
    marker = src / "Nb" / "keep.txt"
    marker.write_text("checkpoint", encoding="utf-8")
    dest_root = tmp_path / "other"
    dest_root.mkdir()
    dest = dest_root / "supra-outputs"
    monkeypatch.setattr(supra_api, "REPO_ROOT", repo)
    monkeypatch.setattr(supra_api, "OUTPUTS_DIR", src)
    monkeypatch.setattr(supra_api, "_qe_jobs_busy", lambda: False)

    r = _post(client, "/api/storage/relocate", {
        "dest": str(dest),
        "allow_same_disk": True,
    })
    assert r.status_code == 202, r.get_json()
    deadline = time.time() + 15
    snap = {}
    while time.time() < deadline:
        snap = client.get("/api/storage/relocate").get_json()
        if snap.get("status") in ("done", "error"):
            break
        time.sleep(0.05)
    assert snap.get("status") == "done", snap
    assert (dest / "Nb" / "keep.txt").read_text(encoding="utf-8") == "checkpoint"
    link = repo / "outputs"
    assert link.is_symlink()
    assert (link / "Nb" / "keep.txt").read_text(encoding="utf-8") == "checkpoint"
    cfg = (repo / "config.env").read_text(encoding="utf-8")
    assert str(dest.resolve()) in cfg
    assert supra_api.OUTPUTS_DIR.resolve() == dest.resolve()
