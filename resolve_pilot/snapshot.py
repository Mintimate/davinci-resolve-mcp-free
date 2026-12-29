"""Timeline readback for conforming and local dependency reports."""
from __future__ import annotations

import json
from pathlib import Path

from resolve_pilot import control
from resolve_pilot.lua_snippets import library as lua


def _studio(properties, include_pool):
    from resolve_pilot.studio_api import actions as api

    p = api._current_project()
    t = p.GetCurrentTimeline()
    out = dict(ok=True, project=p.GetName(), timeline_count=p.GetTimelineCount(),
               timelines=[p.GetTimelineByIndex(i + 1).GetName() for i in range(p.GetTimelineCount())])
    if not t:
        return out
    start = t.GetStartFrame()
    tracks, clips = {}, []
    for kind, prefix in (("video", "V"), ("audio", "A"), ("subtitle", "S")):
        for index in range(1, (t.GetTrackCount(kind) or 0) + 1):
            track = prefix + str(index)
            items = t.GetItemListInTrack(kind, index) or []
            if kind != "subtitle":
                items = [item for item in items if not api._is_transition(item)]
            tracks[track] = dict(name=t.GetTrackName(kind, index), count=len(items),
                                 enabled=t.GetIsTrackEnabled(kind, index),
                                 locked=t.GetIsTrackLocked(kind, index))
            for item in items:
                mpi = api._call(item, "GetMediaPoolItem")
                row = dict(track=track, start_frame=item.GetStart() - start,
                           duration_frames=item.GetDuration(), source=api._clip_path(mpi),
                           source_in_frame=api._call(item, "GetLeftOffset"))
                if kind == "subtitle":
                    row["text"] = item.GetName()
                if properties and kind == "video":
                    row["properties"] = {k: item.GetProperty(k) for k in properties}
                clips.append(row)

    def setting(key):
        return api._call(t, "GetSetting", key) or p.GetSetting(key)

    out.update(timeline=t.GetName(), uid=api._call(t, "GetUniqueId"),
               start_frame=start, duration_frames=t.GetEndFrame() - start,
               fps=api._numeric(setting("timelineFrameRate")),
               resolution=[api._numeric(setting("timelineResolution" + k)) for k in ("Width", "Height")],
               tracks=tracks, clips=clips, markers=len(t.GetMarkers() or {}))
    if include_pool:
        def walk(folder):
            for item in folder.GetClipList() or []:
                source = api._clip_path(item)
                if source:
                    yield source
            for sub in folder.GetSubFolderList() or []:
                yield from walk(sub)
        out["pool"] = list(walk(p.GetMediaPool().GetRootFolder()))
    return out


def read(channel, properties=(), include_pool=False):
    """Raw data stays inside the server unless a local report is explicitly requested."""
    code = (lua._PROJECT_PREAMBLE + lua._CLIP_ITEMS + lua._media_pool_fns()
            + "local props, pool = " + lua.to_lua(list(properties)) + ", " + lua.to_lua(include_pool) + "\n"
            + Path(__file__).with_name("snapshot.lua").read_text(encoding="utf-8"))
    return control.perform(code, lambda: _studio(properties, include_pool), channel)


def sources(data):
    pool = data.get("pool") or []
    return sorted(set(pool) | {c["source"] for c in data.get("clips", []) if c.get("source")})


def summarize(data):
    if not data.get("ok"):
        return data
    result = {k: v for k, v in data.items() if k not in ("clips", "pool", "timelines")}
    paths = sources(data)
    missing = sum(not Path(p).is_file() for p in paths)
    result.update(media_files=len(paths), unresolved_paths=missing, clips_total=len(data.get("clips", [])))
    return result


def save(data, path):
    target = Path(path).expanduser().absolute()
    if target.suffix.lower() != ".json":
        raise ValueError("Use a new .json report file")
    with target.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, separators=(",", ":"))
    return str(target)
