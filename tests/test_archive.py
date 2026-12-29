from __future__ import annotations

import hashlib
import json
from unittest.mock import Mock

import pytest

from resolve_pilot import archive, bridge, mcp_server as server
from tests.conftest import needs_luajit


@needs_luajit
def test_archive_exports_hashes_and_inventory(live_bridge, tmp_path):
    target = tmp_path / "backup"
    clip = tmp_path / "voice [二].wav"
    clip.write_bytes(b"stand-in")
    server.import_media([str(clip)], channel="bridge")
    bridge.exec_lua("mock.project.current.tracks.video[1]={}")
    result = server.archive_project("Test Project", "Main", str(target), True, channel="bridge")
    assert result["ok"] and result["media_files"] == 1 and not result["media_copied"]
    inventory = json.loads((target / "dependencies.json").read_text(encoding="utf-8"))
    assert inventory["media"][0]["path"] == str(clip)
    assert inventory["media"][0]["bytes"] == clip.stat().st_size
    assert inventory["save_first"] and bridge.exec_lua("return mock.project.saved").result == 1
    sums = (target / "SHA256SUMS").read_text().splitlines()
    assert len(sums) == 4
    for row in sums:
        digest, name = row.split("  ")
        assert hashlib.sha256((target / name).read_bytes()).hexdigest() == digest
    with pytest.raises(FileExistsError):
        server.archive_project("Test Project", "Main", str(target), channel="bridge")


@needs_luajit
def test_archive_missing_source_and_missing_export_are_distinct(live_bridge, tmp_path):
    target = tmp_path / "one"
    assert not server.archive_project("Other", "Main", str(target), channel="bridge")["ok"]
    assert not target.exists()
    result = server.archive_project("Test Project", "Main", str(target), channel="bridge")
    assert not result["ok"] and result["exports_verified"] and result["unresolved_paths"] == 2
    assert not bridge.exec_lua("return mock.project.saved").result
    bridge.exec_lua("mock.export_lies=true")
    another = tmp_path / "two"
    bad = server.archive_project("Test Project", "Main", str(another), channel="bridge")
    assert not bad["ok"] and "timeline.drt" in bad["error"]
    assert not (another / "SHA256SUMS").exists()
    bridge.exec_lua("mock.save_fails=true")
    refused = server.archive_project("Test Project", "Main", str(tmp_path/"three"), True, "bridge")
    assert not refused["ok"] and "Save refused" in refused["error"]


def test_archive_manual_does_not_create_files(tmp_path):
    dest = tmp_path / "backup"
    out = server.archive_project("Demo", "Main", str(dest), channel="manual")
    assert not dest.exists() and out["ok"] is None


def test_studio_target_guard(monkeypatch):
    from resolve_pilot import studio_api
    r = Mock()
    monkeypatch.setattr(studio_api, "get_resolve", lambda: r)
    manager = r.GetProjectManager.return_value
    p = manager.GetCurrentProject.return_value
    p.GetName.return_value = "Demo"
    p.IsRenderingInProgress.return_value = False
    t = p.GetCurrentTimeline.return_value
    t.GetName.return_value = "Main"
    assert not archive._studio("Demo", "Unexpected", "a", "b", False)["ok"]
    manager.ExportProject.assert_not_called()
    assert archive._studio("Demo", "Main", "a", "b", False)["ok"]
    manager.SaveProject.assert_not_called()
    manager.ExportProject.assert_called_once_with("Demo", "a", False)
    t.Export.assert_called_once_with("b", r.EXPORT_DRT)
