"""Frame-addressed assembly. The model sends one filename and receives a small diff."""
from __future__ import annotations

import math
import time
from collections import defaultdict
from fractions import Fraction
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from resolve_pilot import control, snapshot
from resolve_pilot.editorial.timeline_check import _same_file
from resolve_pilot.lua_snippets import library as lua


class _Spec(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Clip(_Spec):
    source: str = Field(min_length=1)
    track: str = Field(pattern=r"^[VA][1-9][0-9]*$")
    start_frame: int = Field(ge=0)
    duration_frames: int = Field(gt=0)
    source_in_frame: int = Field(default=0, ge=0)
    bin: str | None = None
    properties: dict[str, float | int | bool] = Field(default_factory=dict)


class Manifest(_Spec):
    project: str = Field(min_length=1)
    timeline: str = Field(min_length=1)
    fps: float | str
    resolution: list[int] | None = Field(default=None, min_length=2, max_length=2)
    track_names: dict[str, str] = Field(default_factory=dict)
    clips: list[Clip] = Field(min_length=1)


def load(path):
    src = Path(path).expanduser().resolve()
    try:
        plan = Manifest.model_validate_json(src.read_bytes())
    except ValidationError as error:
        first = error.errors(include_input=False, include_url=False)[0]
        raise ValueError(f"Manifest {first['loc']}: {first['msg']} ({error.error_count()} errors)") from None
    try:
        rate = float(Fraction(str(plan.fps)))
    except (ValueError, ZeroDivisionError, OverflowError):
        raise ValueError("Invalid manifest fps") from None
    if not math.isfinite(rate) or not 0 < rate <= 120:
        raise ValueError("Invalid manifest fps")
    if plan.resolution and min(plan.resolution) <= 0:
        raise ValueError("Invalid manifest resolution")
    if not plan.project.strip() or not plan.timeline.strip():
        raise ValueError("Project and timeline names are required")
    ends, rows, properties = {}, [], set()
    for i, c in sorted(enumerate(plan.clips), key=lambda row: row[1].start_frame):
        if c.start_frame < ends.get(c.track, 0):
            raise ValueError(f"Clip {i} overlaps on {c.track}")
        ends[c.track] = c.start_frame + c.duration_frames
        source = (src.parent / Path(c.source).expanduser()).resolve()
        if source.suffix.lower() in (".srt", ".ass", ".vtt", ".ssa"):
            raise ValueError(f"Clip {i} is a subtitle. Use add_subtitles")
        if not source.is_file():
            raise ValueError(f"Missing source for clip {i}")
        if c.properties and c.track[0] != "V":
            raise ValueError(f"Video properties on audio clip {i}")
        props = {p["key"]: p["value"] for p in lua.normalize_clip_properties(c.properties)}
        properties.update(props)
        index = int(c.track[1:])
        if index > 256:
            raise ValueError(f"Track number too large for clip {i}")
        rows.append(dict(index=i, track=c.track, kind="video" if c.track[0] == "V" else "audio",
                         number=index, start=c.start_frame, length=c.duration_frames,
                         source=str(source), src=c.source_in_frame,
                         bin=lua.normalize_bin(c.bin) or "", props=props))
    for track, name in plan.track_names.items():
        if track not in ends or not name.strip():
            raise ValueError(f"Invalid track name or unused track {track}")
    return dict(project=plan.project, timeline=plan.timeline, fps=rate,
                resolution=plan.resolution, names=plan.track_names, rows=rows,
                properties=sorted(properties), duration=max(ends.values()))


def _equal(a, b):
    if isinstance(a, (float, int)) and isinstance(b, (float, int)):
        return math.isclose(a, b, abs_tol=1e-5, rel_tol=1e-6)
    return a == b


def _check_target(plan, data):
    if data.get("project") != plan["project"] or data.get("timeline") != plan["timeline"]:
        return "Wrong project or current timeline"
    if data["timelines"].count(plan["timeline"]) != 1:
        return "Ambiguous timeline name"
    if abs((data.get("fps") or 0) - plan["fps"]) > 0.001:
        return "Timeline frame rate differs"
    if plan["resolution"] and data.get("resolution") != plan["resolution"]:
        return "Timeline resolution differs"
    return None


def compare(plan, data):
    """Compare the complete A/V plan, without echoing source paths or caption text."""
    err = _check_target(plan, data)
    if err:
        return dict(ok=False, error=err), []
    actual = defaultdict(list)
    for c in data.get("clips") or []:
        if c["track"][0] in "VA":
            actual[c["track"], c["start_frame"]].append(c)
    missing, differences = [], []
    for track, name in plan["names"].items():
        if track in data["tracks"] and data["tracks"][track]["name"] != name:
            differences.append(dict(track=track, reason="track_name"))
    matched = 0
    for row in plan["rows"]:
        k, start = row["track"], row["start"]
        where = dict(index=row["index"], track=k, start_frame=start)
        entries = actual.pop((k, start), [])
        if not entries:
            missing.append(row)
            if data["tracks"].get(k, {}).get("locked"):
                differences.append(dict(**where, reason="locked"))
            continue
        if len(entries) != 1:
            differences.append(dict(**where, reason="duplicate", count=len(entries)))
            continue
        item = entries[0]
        wrong = []
        if not _same_file(row["source"], item.get("source") or ""):
            wrong.append("source")
        if row["length"] != item["duration_frames"]:
            wrong.append("duration")
        if row["src"] != item.get("source_in_frame"):
            wrong.append("source_in")
        props = item.get("properties") or {}
        wrong.extend(k for k, v in row["props"].items() if not _equal(v, props.get(k)))
        if wrong:
            differences.append(dict(**where, reason="mismatch", fields=wrong))
        else:
            matched += 1
    for (track, start), items in actual.items():
        differences.append(dict(track=track, start_frame=start, reason="unexpected", count=len(items)))
    if not missing and data.get("duration_frames") != plan["duration"]:
        differences.append(dict(reason="timeline_length", actual=data.get("duration_frames")))
    examples = differences[:5] + [dict(index=c["index"], track=c["track"], start_frame=c["start"],
                                      reason="missing") for c in missing[:max(0, 5-len(differences))]]
    return dict(ok=not (missing or differences), planned=len(plan["rows"]), matched=matched,
                conflicts=len(differences), remaining=len(missing), examples=examples), missing


def _live(channel, writing):
    chosen = control.choose_channel(channel, studio_supported=not writing)
    if chosen == "manual":
        return None
    return chosen


def run(path, mode, channel, batch_size=48):
    plan = load(path)
    if mode == "preview":
        return dict(ok=True, written=False, planned=len(plan["rows"]), duration_frames=plan["duration"],
                    tracks=sorted({r["track"] for r in plan["rows"]}), fps=plan["fps"])
    if mode not in ("create", "resume", "verify") or not 1 <= batch_size <= 200:
        raise ValueError("Invalid mode or batch_size")
    chosen = _live(channel, mode != "verify")
    if not chosen:
        return dict(ok=None, channel="manual", written=False, error="A live connection is required")
    before = snapshot.read(chosen, plan["properties"])
    if not before.get("ok"):
        return before
    if mode == "create":
        if plan["project"] != before.get("project") or plan["timeline"] in before["timelines"]:
            return dict(ok=False, written=False, error="Wrong project or timeline already exists")
        pending = plan["rows"]
        uid = None
    else:
        result, pending = compare(plan, before)
        if mode == "verify" or result.get("error") or result["conflicts"] or not pending:
            return dict(result, channel=chosen, written=False)
        uid = before.get("uid")

    # Each short transaction rechecks identity and occupancy inside Resolve.
    # Stop between batches rather than leaving a background writer on client timeout.
    deadline = time.monotonic() + 25
    placed, scanned = 0, 0
    script = Path(__file__).with_name("assemble.lua").read_text(encoding="utf-8")
    while scanned < len(pending):
        rows = pending[scanned:scanned + batch_size]
        args = {k: plan[k] for k in ("project", "timeline", "fps", "resolution", "names")}
        args.update(create=mode == "create" and not scanned, rows=rows, uid=uid)
        code = (lua._PROJECT_PREAMBLE + lua._media_pool_fns()
                + "local spec = " + lua.to_lua(args) + "\n" + script)
        out = control.perform(code, None, chosen)
        if not out.get("ok"):
            return dict(out, confirmed_before_batch=placed, next="verify_timeline")
        placed += out["placed"]
        uid = out.get("uid")
        scanned += len(rows)
        if time.monotonic() >= deadline:
            break
    after = snapshot.read(chosen, plan["properties"])
    if not after.get("ok"):
        return after
    if uid and uid != after.get("uid"):
        return dict(ok=False, channel=chosen, error="Timeline changed during verification")
    result, missing = compare(plan, after)
    result.update(channel=chosen, placed=placed, written=True)
    if missing and not result["conflicts"] and scanned < len(pending):
        result.update(status="partial", next="resume")
    return result
