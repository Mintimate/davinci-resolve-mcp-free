"""Test queue inspection and frame-accurate options on both transports."""
from unittest.mock import Mock

import pytest

from resolve_pilot import bridge, mcp_server as server
from resolve_pilot.rendering import RenderOptions
from resolve_pilot.studio_api import actions
from tests.conftest import needs_luajit


def test_bad_ranges_and_unrecognised_settings_fail_before_queueing():
    for invalid in ({"start_frame": 3, "end_frame": 3}, {"bitrate_kbps": -1},
                    {"end_frame": 0}, {"audio_bit_depht": 24}, {"start_frame": True}):
        with pytest.raises(ValueError):
            RenderOptions(**invalid)
    with pytest.raises(ValueError, match="seconds or frames"):
        server.queue_render(start_seconds=1, options=RenderOptions(end_frame=30))
    with pytest.raises(ValueError):
        server.start_render("  ")


@needs_luajit
def test_choose_codec_queue_and_start_exact_job(live_bridge, tmp_path):
    caps = server.render_capabilities("MP4", include_presets=True, channel="bridge")
    assert caps["ok"] and caps["codecs"]["H.265"] == "H265"
    assert "__flags" not in caps["formats"] and "H.264 Master" in caps["presets"]
    assert not server.render_capabilities("unknown", channel="bridge")["ok"]
    assert not server.queue_render(options=RenderOptions(end_frame=50000), channel="bridge")["ok"]
    server.queue_render(channel="bridge", custom_name="other")
    options = RenderOptions(start_frame=0, end_frame=24, single_clip=True, profile="Main10",
                            bitrate_kbps=200000, multi_pass=False, export_subtitles=False,
                            audio_codec="aac", audio_sample_rate=48000)
    r = server.queue_render(channel="bridge", target_dir=str(tmp_path), custom_name="cut",
                            keep_settings=True, format="mp4", codec="H265", options=options)
    job = r["job_id"]
    assert job == "job-2" and r["ok"] and not r["rendering"]
    assert not r["mismatched"] and "bitrate_kbps" in r["unverified"]
    assert r["settings"]["multi_pass"] is False and r["settings"]["profile"] == "Main10"
    assert r["settings"]["mode"] == "Single clip"
    assert r["settings"]["mark_in"] == 86400 and r["settings"]["mark_out"] == 86423
    assert r["settings"]["end_seconds"] == 1
    assert bridge.exec_lua("return mock.project.render_settings.VideoQuality").result == 200000
    assert not server.start_render(job, timeline="Other", channel="bridge")["ok"]
    assert not server.start_render(job, output="/different", channel="bridge")["ok"]
    assert not server.start_render("missing", channel="bridge")["ok"]
    occupied = tmp_path / "cut.mp4"
    occupied.write_bytes(b"original")
    assert not server.start_render(job, channel="bridge")["ok"]
    assert occupied.read_bytes() == b"original"
    occupied.unlink()
    bridge.exec_lua("function mock.project:StartRendering(id) "
                    "self.started_id=id; self.rendering=true; return true end")
    started = server.start_render(job, timeline="Main", output=str(occupied), channel="bridge")
    assert started["ok"] and started["started"] and started["rendering"]
    assert bridge.exec_lua("return mock.project.started_id").result == job
    assert not server.start_render(job, channel="bridge")["ok"]


def test_missing_timing_does_not_manufacture_an_in_point(monkeypatch):
    from resolve_pilot.rendering import job_settings
    project, timeline = Mock(), Mock(spec=["GetName"])
    project.GetSetting.return_value = "29.97 DF"
    monkeypatch.setattr(actions, "_current_project", lambda: project)
    monkeypatch.setattr(actions, "_current_timeline", lambda: timeline)
    result = actions.render_current_timeline(None, options={"end_frame": 5})
    assert not result["ok"] and "range" in result["error"]
    project.AddRenderJob.assert_not_called()
    row = job_settings({"MarkIn": 500, "MarkOut": 503}, None, None)
    assert row == {"mark_in":500, "mark_out":503}


def test_report_separates_unknowns_and_differences():
    from resolve_pilot.rendering import annotate
    row = {"timeline_start_frame": 100, "settings": {
        "mark_in": 101, "mark_out": 104, "frame_rate": "30", "mode": "Single clip"}}
    annotate(row, dict(start_frame=1, end_frame=6, frame_rate=30.0, single_clip=True, profile="Main10"))
    assert row["unverified"] == ["profile"] and row["mismatched"] == ["end_frame"]


def test_studio_settings_and_single_id(monkeypatch, tmp_path):
    p, t = Mock(), Mock()
    monkeypatch.setattr(actions, "_current_project", lambda: p)
    monkeypatch.setattr(actions, "_current_timeline", lambda: t)
    p.GetRenderFormats.return_value = {"MP4": "mp4"}
    p.GetRenderCodecs.return_value = {"H.265": "H265"}
    p.GetCurrentRenderFormatAndCodec.return_value = {"format": "mp4", "codec": "H265"}
    p.GetCurrentRenderMode.return_value = 1
    assert actions.render_capabilities()["codecs"]["H.265"] == "H265"
    t.GetName.return_value = "Main"
    t.GetStartFrame.return_value, t.GetEndFrame.return_value = 900, 1100
    t.GetSetting.return_value = "30"
    p.AddRenderJob.return_value = "mine"
    p.GetRenderJobList.return_value = [{"JobId": "mine", "TimelineName": "Main",
                                        "MarkIn": 930, "MarkOut": 959,
                                        "TargetDir": str(tmp_path), "OutputFilename": "a.mp4"}]
    out = actions.render_current_timeline(None, str(tmp_path), format="MP4", codec="H265",
                                          options={"start_frame": 30, "end_frame": 60,
                                                   "single_clip": True, "multi_pass": False})
    assert out["settings"]["start_seconds"] == 1 and out["settings"]["end_seconds"] == 2
    sent = p.SetRenderSettings.call_args_list[0].args[0]
    assert sent["MarkIn"] == 930 and sent["MarkOut"] == 959 and not sent["MultiPassEncode"]
    p.GetRenderJobStatus.side_effect = [{"JobStatus": "Ready"}, {"JobStatus": "Rendering"}]
    p.IsRenderingInProgress.return_value = False
    assert actions.start_render("mine", "Main", str(tmp_path / "a.mp4"))["rendering"]
    p.StartRendering.assert_called_once_with("mine")
