-- Resolve 21 Free can run this without filesystem access.
local r = {ok=true, project=project:GetName(), timelines={}, timeline_count=project:GetTimelineCount()}
for i=1,r.timeline_count do r.timelines[i]=project:GetTimelineByIndex(i):GetName() end
local t=project:GetCurrentTimeline()
if not t then return r end
local function setting(key)
  return num(try(t,"GetSetting",key)) or num(project:GetSetting(key))
end
r.timeline, r.uid = t:GetName(), try(t,"GetUniqueId")
r.start_frame=t:GetStartFrame()
r.duration_frames=t:GetEndFrame()-r.start_frame
r.fps=setting("timelineFrameRate")
r.resolution={setting("timelineResolutionWidth"),setting("timelineResolutionHeight")}
r.tracks,r.clips={},{}
r.markers=0
for k,_ in pairs(t:GetMarkers() or {}) do if k~="__flags" then r.markers=r.markers+1 end end
for _,spec in ipairs({{"video","V"},{"audio","A"},{"subtitle","S"}}) do
  local kind=spec[1]
  for i=1,t:GetTrackCount(kind) or 0 do
    local track=spec[2]..i
    local items
    if kind=="subtitle" then items=t:GetItemListInTrack(kind,i) or {}
    else items=clip_items(t,kind,i) end
    r.tracks[track]={name=t:GetTrackName(kind,i),count=#items,
                     enabled=t:GetIsTrackEnabled(kind,i),locked=t:GetIsTrackLocked(kind,i)}
    for _,it in ipairs(items) do
      local row={track=track,start_frame=it:GetStart()-r.start_frame,duration_frames=it:GetDuration(),
                 source=clip_path(try(it,"GetMediaPoolItem")),source_in_frame=try(it,"GetLeftOffset")}
      if kind=="subtitle" then row.text=it:GetName() end
      if #props>0 and kind=="video" then
        row.properties={}
        for _,key in ipairs(props) do row.properties[key]=try(it,"GetProperty",key) end
      end
      r.clips[#r.clips+1]=row
    end
  end
end
if pool then
  r.pool={}
  local function visit(folder)
    for _,it in ipairs(folder:GetClipList() or {}) do
      local path=clip_path(it)
      if path and path~="" then r.pool[#r.pool+1]=path end
    end
    for _,sub in ipairs(folder:GetSubFolderList() or {}) do visit(sub) end
  end
  visit(mp:GetRootFolder())
end
return r
