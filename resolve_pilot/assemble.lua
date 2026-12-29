-- Apply only missing, prevalidated manifest rows. No deletion or ripple.
local previous=mp:GetCurrentFolder()
local function verify(cond, reason)
  if not cond then error(reason,0) end
end
local function run()
  verify(project:GetName()==spec.project,"Project changed")
  verify(not project:IsRenderingInProgress(),"Rendering in progress")
  local n=0
  for i=1,project:GetTimelineCount() do
    if project:GetTimelineByIndex(i):GetName()==spec.timeline then n=n+1 end
  end
  local t=project:GetCurrentTimeline()
  if spec.create then
    verify(n==0,"Timeline already exists")
    t=mp:CreateEmptyTimeline(spec.timeline)
    verify(t and project:SetCurrentTimeline(t),"Could not create and select timeline")
    t=project:GetCurrentTimeline()
  else
    verify(n==1,"Timeline missing or ambiguous")
  end
  verify(t and t:GetName()==spec.timeline,"Wrong current timeline")
  local uid=try(t,"GetUniqueId")
  verify(not spec.uid or uid==spec.uid,"Timeline changed")
  local function setting(key)
    return num(try(t,"GetSetting",key)) or num(project:GetSetting(key))
  end
  local w,h="timelineResolutionWidth","timelineResolutionHeight"
  local rate="timelineFrameRate"
  if spec.create then
    local size=spec.resolution
    if math.abs((setting(rate) or 0)-spec.fps)>.001 or
       (size and (setting(w)~=size[1] or setting(h)~=size[2])) then
      t:SetSetting("useCustomSettings","1")
      t:SetSetting(rate,tostring(spec.fps))
      if size then t:SetSetting(w,tostring(size[1])); t:SetSetting(h,tostring(size[2])) end
    end
  end
  verify(math.abs((setting(rate) or 0)-spec.fps)<=.001,"Frame rate differs")
  if spec.resolution then
    verify(setting(w)==spec.resolution[1] and setting(h)==spec.resolution[2],"Resolution differs")
  end
  local first=t:GetStartFrame()
  local function ensure_track(kind,index)
    local count=t:GetTrackCount(kind)
    while count<index do
      verify(t:AddTrack(kind) and t:GetTrackCount(kind)>count,"Track creation failed")
      count=t:GetTrackCount(kind)
    end
  end
  if spec.create then
    for track,name in pairs(spec.names) do
      local kind=track:sub(1,1)=="V" and "video" or "audio"
      local index=tonumber(track:sub(2))
      ensure_track(kind,index)
      verify(t:SetTrackName(kind,index,name) and t:GetTrackName(kind,index)==name,"Track name refused")
    end
  end
  local seen={}
  for _,r in ipairs(spec.rows) do
    local kind,index=r.kind,r.number
    if not seen[r.track] then
      ensure_track(kind,index)
      verify(not t:GetIsTrackLocked(kind,index),"Track locked")
      local name=spec.names[r.track]
      local items=t:GetItemListInTrack(kind,index) or {}
      if name and t:GetTrackName(kind,index)~=name then
        verify(#items==0,"Track name changed")
        verify(t:SetTrackName(kind,index,name) and t:GetTrackName(kind,index)==name,"Track name refused")
      end
      seen[r.track]=items
    end
    for _,it in ipairs(seen[r.track]) do
      verify(it:GetEnd()<=first+r.start or it:GetStart()>=first+r.start+r.length,
             "Occupied at clip "..r.index)
    end
  end
  local batch={}
  for i,r in ipairs(spec.rows) do
    local folder=open_bin(r.bin)
    verify(folder,"Missing bin")
    local media
    if r.bin=="" then
      media=find_item(folder,function(m) return same_path(clip_path(m),r.source) end,true)
    end
    if not media then media=import_into(r.source,folder) end
    verify(media and same_path(clip_path(media),r.source),"Import failed at clip "..r.index)
    verify(media:GetClipProperty("Type")~="Subtitle","Use add_subtitles for subtitle files")
    local info=describe_mpi(media)
    local fps=info.fps or spec.fps
    local length=math.floor(r.length*fps/spec.fps+.5)
    verify(length>0 and math.floor(length*spec.fps/fps+.5)==r.length,
           "Source fps cannot represent duration at clip "..r.index)
    verify(not info.frames or r.src+length<=info.frames,"Source too short at clip "..r.index)
    batch[i]={mediaPoolItem=media,mediaType=r.kind=="video" and 1 or 2,trackIndex=r.number,
              startFrame=r.src,endFrame=r.src+length,recordFrame=first+r.start}
  end
  local current=project:GetCurrentTimeline()
  verify(current and current:GetName()==spec.timeline and (not uid or try(current,"GetUniqueId")==uid),
         "Timeline changed before append")
  local added=mp:AppendToTimeline(batch) or {}
  verify(#added==#batch,"Partial append")
  -- Match by location and source, since a returned list need not be in request order.
  local bytrack={}
  for _,r in ipairs(spec.rows) do
    if not bytrack[r.track] then
      local map={}
      for _,it in ipairs(t:GetItemListInTrack(r.kind,r.number) or {}) do
        local at=it:GetStart()-first
        if map[at]~=nil then map[at]=false else map[at]=it end
      end
      bytrack[r.track]=map
    end
    local it=bytrack[r.track][r.start]
    verify(it and it:GetDuration()==r.length and it:GetLeftOffset()==r.src and
           same_path(clip_path(it:GetMediaPoolItem()),r.source),"Placement mismatch at clip "..r.index)
    if r.props.ZoomGang~=nil then verify(it:SetProperty("ZoomGang",r.props.ZoomGang),"ZoomGang refused") end
    for key,v in pairs(r.props) do
      if key~="ZoomGang" then verify(it:SetProperty(key,v),"Property refused: "..key) end
    end
    for key,v in pairs(r.props) do
      local got=it:GetProperty(key)
      if type(v)=="boolean" and type(got)=="number" then got=got~=0 end
      verify(got==v or (type(v)=="number" and tonumber(got) and math.abs(tonumber(got)-v)<.00001),
             "Property mismatch: "..key)
    end
  end
  return {ok=true,placed=#added,uid=uid}
end
local ok,result=pcall(run)
if previous then mp:SetCurrentFolder(previous) end
if not ok then return {ok=false,error=tostring(result)} end
return result
