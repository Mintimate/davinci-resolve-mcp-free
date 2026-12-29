"""Regression cases for long tracks and render receipts, without a live Resolve."""
from unittest.mock import Mock

import pytest

from resolve_pilot import bridge, control, mcp_server as server
from resolve_pilot.studio_api import actions
from tests.conftest import needs_luajit


@pytest.mark.parametrize("states", [[], ["Ready"], ["Complete", "Ready"], ["Failed"], ["Cancelled"]])
def test_legacy_call_still_reports_an_idle_queue(monkeypatch, states):
    jobs = [{"job_id": str(i), "status": status} for i, status in enumerate(states)]
    reply = dict(channel="bridge", ok=True, rendering=False, jobs=jobs)
    monkeypatch.setattr(control, "perform", lambda *args: dict(reply))
    assert server.render_status() == dict(reply, done=True)


def test_legacy_wait_keeps_polling_while_busy(monkeypatch):
    replies = iter([True, False])
    monkeypatch.setattr(control, "perform", lambda *args: {
        "channel": "bridge", "ok": True, "rendering": next(replies), "jobs": []})
    monkeypatch.setattr(server.time, "sleep", lambda _: None)
    assert server.render_status(1, "bridge")["done"] is True


def test_manual_receipt_never_claims_completion():
    result = server.render_status(channel="manual")
    assert "lua_code" in result and "done" not in result


def test_missing_job_id_does_not_fall_back_to_queue():
    with pytest.raises(ValueError):
        server.render_status(job_id="  ")


@needs_luajit
def test_clip_pages_use_track_indices_and_keep_subtitles(live_bridge):
    bridge.exec_lua('for i=1,309 do mock.place("subtitle",1,"Cue-"..i,72*i,60) end')
    params = dict(channel="bridge", include_clips=True, track_type="subtitle")
    first = server.get_resolve_state(**params)["current_timeline"]
    assert (first["clip_count"], first["returned"], first["next_offset"]) == (309, 200, 200)
    second = server.get_resolve_state(**params, offset=first["next_offset"])["current_timeline"]
    assert [x["index"] for x in first["clips"] + second["clips"]] == list(range(309))
    assert not second["truncated"] and "next_offset" not in second
    assert server.get_resolve_state(**params, offset=309)["current_timeline"]["returned"] == 0
    bridge.exec_lua("mock.add_transition()")
    video = server.get_resolve_state(channel="bridge", include_clips=True, offset=1, limit=1)
    assert video["current_timeline"]["clips"][0]["index"] == 1
    assert video["current_timeline"]["transition_count"] == 1


@needs_luajit
def test_queue_distinguishes_queued_and_started(live_bridge):
    bridge.exec_lua('mock.project.preset="Custom"; function mock.project:StartRendering() return false end')
    job = server.queue_render(channel="bridge", keep_settings=True, start=True)
    assert job["job_id"] and job["status"] == "Ready"
    assert not job["ok"] and not job["started"] and not job["rendering"]
    assert bridge.exec_lua("return mock.project.preset").result == "Custom"
    other = server.queue_render(channel="bridge")
    assert other["preset"] == "H.264 Master"
    with pytest.raises(ValueError):
        server.queue_render(keep_settings=True, preset="different")
    result = server.render_status(job_id=job["job_id"], channel="bridge")
    assert result["queue_idle"] and not result["done"] and result["succeeded"] is None
    assert [j["job_id"] for j in result["jobs"]] == [job["job_id"]]
    missing = server.render_status(job_id="absent", channel="bridge")
    assert not missing["ok"] and missing["status"] == "missing" and not missing["done"]


@pytest.mark.parametrize("state,success", [("Complete", True), ("Failed", False), ("Cancelled", False)])
def test_terminal_job_ignores_other_work(monkeypatch, state, success):
    monkeypatch.setattr(control, "perform", lambda *args: {
        "channel": "bridge", "ok": True, "rendering": True,
        "jobs": [{"job_id": "selected", "status": state}]})
    result = server.render_status(job_id="selected", wait_seconds=1)
    assert result["done"] and result["succeeded"] is success and result["ok"] is success


def test_studio_rejected_start_and_paging(monkeypatch):
    project, tl = Mock(), Mock()
    project.GetCurrentTimeline.return_value = tl
    project.GetTimelineCount.return_value = 0
    project.GetSetting.return_value = tl.GetSetting.return_value = "24"
    tl.GetStartFrame.return_value, tl.GetEndFrame.return_value = 100, 200
    tl.GetMarkers.return_value = {}
    project.GetRenderJobList.return_value = []
    project.AddRenderJob.return_value = "example"
    project.StartRendering.return_value = False
    project.GetRenderJobStatus.return_value = {"JobStatus": "Ready"}
    resolve = Mock()
    resolve.GetProjectManager.return_value.GetCurrentProject.return_value = project
    monkeypatch.setattr(actions, "get_resolve", lambda: resolve)
    monkeypatch.setattr(actions, "_current_project", lambda: project)
    monkeypatch.setattr(actions, "_current_timeline", lambda: tl)
    result = actions.render_current_timeline(None, start=True)
    project.LoadRenderPreset.assert_not_called()
    assert result["job_id"] == "example" and not result["rendering"] and not result["ok"]
    item = Mock()
    item.GetStart.return_value, item.GetDuration.return_value = 110, 5
    tl.GetItemListInTrack.return_value = [item] * 309
    page = actions.resolve_state(True, "subtitle", offset=200)["current_timeline"]
    assert page["returned"] == 109 and page["clips"][0]["index"] == 200
    assert not page["truncated"]
