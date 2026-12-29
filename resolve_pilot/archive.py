"""Export recovery files and a private source inventory without copying media."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from resolve_pilot import control, snapshot
from resolve_pilot.lua_snippets import library as lua


def _studio(project, timeline, drp, drt, save_first):
    from resolve_pilot.studio_api import get_resolve
    resolve = get_resolve()
    manager = resolve.GetProjectManager()
    p = manager.GetCurrentProject()
    t = p and p.GetCurrentTimeline()
    if not t or p.GetName() != project or t.GetName() != timeline or p.IsRenderingInProgress():
        return dict(ok=False, error="Target changed or busy")
    if save_first and not manager.SaveProject():
        return dict(ok=False, error="Save refused")
    if not manager.ExportProject(project, drp, False):
        return dict(ok=False, error="DRP export refused")
    if not t.Export(drt, resolve.EXPORT_DRT):
        return dict(ok=False, error="DRT export refused")
    return dict(ok=True)


def _export(project, timeline, drp, drt, save_first, chosen):
    code = lua._TIMELINE_PREAMBLE + f"""
local pm = resolve:GetProjectManager()
if project:GetName() ~= {lua.to_lua(project)} or timeline:GetName() ~= {lua.to_lua(timeline)}
   or project:IsRenderingInProgress() then return {{ok=false,error="Target changed or busy"}} end
if {lua.to_lua(save_first)} and not pm:SaveProject() then return {{ok=false,error="Save refused"}} end
if not pm:ExportProject(project:GetName(), {lua.to_lua(drp)}, false) then
  return {{ok=false,error="DRP export refused"}}
end
if not timeline:Export({lua.to_lua(drt)}, resolve.EXPORT_DRT) then
  return {{ok=false,error="DRT export refused"}}
end
return {{ok=true}}
"""
    return control.perform(code, lambda: _studio(project, timeline, str(drp), str(drt), save_first),
                           chosen, timeout=120)


def _entry(source):
    path = Path(source)
    try:
        if path.is_absolute() and path.is_file():
            st = path.stat()
            return dict(path=source, bytes=st.st_size, mtime_ns=st.st_mtime_ns)
    except OSError:
        pass
    return dict(path=source, unresolved=True)


def archive(project, timeline, directory, save_first, channel):
    target = Path(directory).expanduser()
    if not target.is_absolute():
        raise ValueError("Choose a new absolute output directory")
    chosen = control.choose_channel(channel)
    if chosen == "manual":
        return dict(ok=None, channel=chosen, written=False, error="Archive export needs a live connection")
    data = snapshot.read(chosen, include_pool=True)
    if not data.get("ok") or data.get("project") != project or data.get("timeline") != timeline:
        return dict(ok=False, channel=chosen, written=False, error="Check the current project and timeline")
    if data["timelines"].count(timeline) != 1:
        return dict(ok=False, channel=chosen, written=False, error="Ambiguous timeline name")
    target.mkdir()
    drp, drt = target / "project.drp", target / "timeline.drt"
    result = _export(project, timeline, drp, drt, save_first, chosen)
    if not result.get("ok"):
        return dict(result, complete=False, directory=str(target))
    for path in (drp, drt):
        if path.is_symlink() or not path.is_file() or not path.stat().st_size:
            return dict(ok=False, channel=chosen, complete=False, error=f"Missing export: {path.name}")
    after = snapshot.read(chosen, include_pool=True)
    if (not after.get("ok") or snapshot.sources(data) != snapshot.sources(after)
            or any(data.get(k) != after.get(k) for k in
                   ("project", "uid", "timeline", "timelines", "tracks", "fps", "resolution",
                    "start_frame", "duration_frames", "clips"))):
        return dict(ok=False, channel=chosen, complete=False, error="Source changed during export")
    media = [_entry(path) for path in snapshot.sources(data)]
    missing = sum(bool(m.get("unresolved")) for m in media)
    inventory = dict(version=1, project=project, timeline=timeline, timelines=data["timelines"],
                     tracks=data["tracks"], media=media, media_copied=False, save_first=save_first)
    with (target / "dependencies.json").open("x", encoding="utf-8") as out:
        json.dump(inventory, out, ensure_ascii=False, indent=2)
    with (target / "restore.md").open("x", encoding="utf-8") as out:
        out.write("# Restore a working copy\n\n"
                  "Check SHA256SUMS and any separate media package. Import project.drp under a new "
                  "name, or import timeline.drt into a scratch project for the active timeline only. "
                  "Relink sources from dependencies.json. These exports contain no copied source media. "
                  "Check offline files, image sequences, proxies, fonts, plug-ins and Fusion assets. "
                  "Compare track counts, first and last frames and audio before retiring an older backup.\n")
    with (target / "SHA256SUMS").open("x", encoding="utf-8") as sums:
        for name in ("project.drp", "timeline.drt", "dependencies.json", "restore.md"):
            with (target / name).open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            sums.write(f"{digest}  {name}\n")
    return dict(ok=not missing, channel=chosen, exports_verified=True, directory=str(target),
                media_copied=False, media_files=len(media), unresolved_paths=missing)
