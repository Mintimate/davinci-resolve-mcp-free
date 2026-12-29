"""Render options shared by the Lua, manual and Studio paths."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class RenderOptions(BaseModel):
    """Optional encoder settings and a timeline-relative frame range [start, end)."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    start_frame: int | None = Field(None, ge=0)
    end_frame: int | None = Field(None, gt=0)
    single_clip: bool | None = None
    bitrate_kbps: int | None = Field(None, ge=0)
    profile: str | None = Field(None, min_length=1)
    multi_pass: bool | None = None
    frame_rate: float | None = Field(None, gt=0)
    audio_codec: str | None = Field(None, min_length=1)
    audio_sample_rate: int | None = Field(None, gt=0)
    audio_bit_depth: int | None = Field(None, gt=0)
    export_subtitles: bool | None = None
    network_optimization: bool | None = None

    @model_validator(mode="after")
    def validate_range(self):
        if self.end_frame is not None and self.end_frame <= (self.start_frame or 0):
            raise ValueError("end_frame must be after start_frame")
        return self


KEYS = {
    "bitrate_kbps": "VideoQuality", "profile": "EncodingProfile",
    "multi_pass": "MultiPassEncode", "frame_rate": "FrameRate",
    "audio_codec": "AudioCodec", "audio_sample_rate": "AudioSampleRate",
    "audio_bit_depth": "AudioBitDepth", "export_subtitles": "ExportSubtitle",
    "network_optimization": "NetworkOptimization",
}


def prepare(options: dict | None, start_seconds: float | None, end_seconds: float | None):
    o = RenderOptions.model_validate(options or {})
    frames = o.start_frame is not None or o.end_frame is not None
    if frames and (start_seconds is not None or end_seconds is not None):
        raise ValueError("Use seconds or frames for a range, not both")
    settings = {KEYS[k]: v for k, v in o.model_dump(exclude_none=True).items() if k in KEYS}
    bounds = [o.start_frame or 0, o.end_frame] if frames else None
    return settings, bounds, o.single_clip


def job_settings(job: dict, first: int | None, fps: float | None) -> dict[str, Any]:
    """Fields absent from a host's receipt stay unknown."""
    import os
    row = {key: job[field] for key, field in KEYS.items() if field in job}
    for key, field in (("format", "VideoFormat"), ("codec", "VideoCodec"),
                       ("width", "FormatWidth"), ("height", "FormatHeight"),
                       ("audio", "IsExportAudio"), ("mode", "RenderMode"),
                       ("mark_in", "MarkIn"), ("mark_out", "MarkOut")):
        if field in job:
            row[key] = job[field]
    if first is not None and fps and "MarkIn" in job and "MarkOut" in job:
        row.update(start_seconds=(job["MarkIn"] - first) / fps,
                   end_seconds=(job["MarkOut"] + 1 - first) / fps)
    if job.get("OutputFilename"):
        row["output"] = os.path.join(job.get("TargetDir") or "", job["OutputFilename"])
    return row


def annotate(result, requested):
    """Keep requested encoder values distinct from queue metadata."""
    result["requested"] = requested
    actual = dict(result.get("settings") or {})
    mode = str(actual.get("mode", "")).lower()
    if mode in ("single clip", "individual clips", "1", "0"):
        actual["single_clip"] = mode in ("single clip", "1")
    first = result.pop("timeline_start_frame", None)
    if first is not None and "mark_in" in actual and "mark_out" in actual:
        actual.update(start_frame=actual["mark_in"] - first, end_frame=actual["mark_out"] + 1 - first)
    result["unverified"] = sorted(requested.keys() - actual.keys())
    mismatches = []
    for key in requested.keys() & actual.keys():
        wanted, got = requested[key], actual[key]
        if isinstance(wanted, (float, int)) and not isinstance(wanted, bool):
            try:
                got = float(got)
            except (TypeError, ValueError):
                pass
        if got != wanted:
            mismatches.append(key)
    result["mismatched"] = sorted(mismatches)
