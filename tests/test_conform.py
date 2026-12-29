"""Assembly regression suite using the real Lua transport and synthetic files."""
import json

import pytest

from resolve_pilot import bridge, conform, mcp_server as server
from tests.conftest import needs_luajit


def manifest(tmp_path, count=4, **kwargs):
    f = tmp_path / "source \"[试].mov"
    f.write_bytes(b"mock")
    plan = {"timeline": "Tutorial", "project": "Test Project", "fps": "24/1",
            "track_names": {"V2": "Detail"}, "resolution": [1920, 1080],
            "clips": [{"source": f.name, "track": "V2", "start_frame": 24*i,
                       "duration_frames": 24, "bin": "Video/Proof", "source_in_frame": 25,
                       "properties": {"ZoomGang": False, "ZoomX": 1.25}}
                      for i in range(count)]}
    plan.update(kwargs)
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    return str(path), plan


def test_preview_needs_no_resolve_and_validates_before_writes(tmp_path):
    path, plan = manifest(tmp_path)
    out = server.build_timeline(path)
    assert out["planned"] == 4 and out["duration_frames"] == 96 and not out["written"]
    for field, wrong in (("track", "V0"), ("source", "no.file"), ("source", "subs.srt"),
                         ("start_frame", 24), ("source_in_frame", -1),
                         ("properties", {"ZoomX": 450}), ("duration_frames", True)):
        data = json.loads(json.dumps(plan))
        data["clips"][0][field] = wrong
        path, _ = manifest(tmp_path, **data)
        with pytest.raises(ValueError):
            server.build_timeline(path, mode="create")
    path, _ = manifest(tmp_path, fps="1/0")
    with pytest.raises(ValueError):
        server.build_timeline(path)


@needs_luajit
def test_large_batch_tracks_and_bounded_diffs(live_bridge, tmp_path):
    path, spec = manifest(tmp_path, 264)
    result = server.build_timeline(path, mode="create", batch_size=64, channel="bridge")
    assert result["ok"] and result["placed"] == result["matched"] == 264
    assert bridge.exec_lua("return mock.project.imports").result == 1
    assert server.verify_timeline(path, channel="bridge")["ok"]
    assert not server.build_timeline(path, mode="create", channel="bridge")["ok"]
    retry = server.build_timeline(path, mode="resume", channel="bridge")
    assert retry["ok"] and not retry["written"]
    local = tmp_path / "inventory.json"
    brief = server.inspect_timeline(str(local), include_pool=True, channel="bridge")
    assert brief["tracks"]["V2"]["name"] == "Detail" and brief["media_files"] == 1
    assert len(json.dumps(brief)) < 1500 and str(tmp_path) not in json.dumps(result)
    assert len(json.loads(local.read_text(encoding="utf-8"))["clips"]) == 264
    with pytest.raises(FileExistsError):
        server.inspect_timeline(str(local), channel="bridge")
    # The same basename in a different directory is a change of media.
    dest = tmp_path / "other"
    dest.mkdir()
    other, _ = manifest(dest, 264)
    conflict = server.build_timeline(other, mode="resume", channel="bridge")
    assert conflict["conflicts"] == 264 and len(conflict["examples"]) == 5
    assert "source" in conflict["examples"][0]["fields"] and not conflict["written"]
    assert bridge.exec_lua("return mock.project.imports").result == 1


@needs_luajit
def test_resume_after_partial_write_and_properties(live_bridge, tmp_path):
    path, spec = manifest(tmp_path)
    assert server.build_timeline(path, mode="create", channel="bridge")["ok"]
    bridge.exec_lua("table.remove(mock.project.current.tracks.video[2],2)")
    result = server.verify_timeline(path, channel="bridge")
    assert not result["ok"] and result["remaining"] == 1 and result["matched"] == 3
    out = server.build_timeline(path, mode="resume", channel="bridge")
    assert out["ok"] and out["placed"] == 1
    bridge.exec_lua("mock.project.current.tracks.video[2][1].props.ZoomX=2")
    mismatch = server.verify_timeline(path, channel="bridge")
    assert mismatch["examples"][0]["fields"] == ["ZoomX"]
    bridge.exec_lua("mock.project.current.tracks.video[2][1].left=0")
    assert "source_in" in server.verify_timeline(path, channel="bridge")["examples"][0]["fields"]
    bridge.exec_lua('mock.place("video",2,"obstacle",24,24)')
    out = server.build_timeline(path, mode="resume", channel="bridge")
    assert not out["written"] and out["conflicts"] == 2


@needs_luajit
def test_mixed_tracks_and_wrong_target(live_bridge, tmp_path):
    path, spec = manifest(tmp_path)
    spec["clips"].append({"source": spec["clips"][0]["source"], "track": "A1",
                          "start_frame": 0, "duration_frames": 96})
    path, _ = manifest(tmp_path, **spec)
    assert not server.build_timeline(path, mode="resume", channel="bridge")["ok"]
    out = server.build_timeline(path, mode="create", channel="bridge", batch_size=2)
    assert out["ok"] and out["matched"] == 5
    bridge.exec_lua("mock.project.current=mock.project.timelines[1]")
    assert not server.verify_timeline(path, channel="bridge")["ok"]
    assert not server.build_timeline(path, mode="resume", channel="bridge")["ok"]
    assert bridge.exec_lua("return mock.project.current:GetName()").result == "Main"


@needs_luajit
def test_interrupted_run_can_resume_with_track_names(live_bridge, tmp_path, monkeypatch):
    path, spec = manifest(tmp_path)
    spec["clips"][0]["track"] = "V3"
    path, _ = manifest(tmp_path, **spec)
    class Clock:
        calls = 0

        @classmethod
        def monotonic(cls):
            cls.calls += 1
            return cls.calls * 30
    monkeypatch.setattr(conform, "time", Clock)
    out = server.build_timeline(path, mode="create", batch_size=1, channel="bridge")
    assert out["remaining"] == 3 and out["next"] == "resume" and out["status"] == "partial"
    again = server.build_timeline(path, mode="resume", channel="bridge")
    assert again["ok"] and again["placed"] == 3 and again["matched"] == 4


def test_diff_refuses_empty_or_changed_metadata(tmp_path):
    path, _ = manifest(tmp_path)
    plan = conform.load(path)
    here = dict(project="Test Project", timeline="Tutorial", timelines=["Tutorial"],
                resolution=[1920, 1080], fps=24, tracks={}, clips=[])
    assert conform.compare(plan, here)[0]["remaining"] == 4
    assert "error" in conform.compare(plan, dict(here, fps=23.976))[0]
    assert "error" in conform.compare(plan, dict(here, timelines=["Tutorial"]*2))[0]
    assert "error" in conform.compare(plan, dict(here, resolution=[1080,1920]))[0]
