"""Regression cases for long tracks and render receipts, without a live Resolve."""
from unittest.mock import Mock

import pytest

from resolve_pilot import bridge, mcp_server as server
from resolve_pilot.studio_api import actions
from tests.conftest import needs_luajit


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
