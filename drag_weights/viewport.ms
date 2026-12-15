-- Batched Skin calls and transient drawing. No material or wire-color changes.
global LXDragDraw, LXDragData, LXDragWatch, LXDragPoseDirty
if LXDragDraw != undefined do unregisterRedrawViewsCallback LXDragDraw
LXDragData = undefined
LXDragPoseDirty = false
fn LXDragRows skin ids =
(
    for i in ids collect
    (
        local row = #()
        for j = 1 to (skinOps.getVertexWeightCount skin i) do
        (
            local w = skinOps.getVertexWeight skin i j
            append row #(skinOps.getVertexWeightBoneID skin i j, w)
        )
        row
    )
)
fn LXDragWrite skin rows =
(
    -- Flat stream avoids constructing three pymxs wrappers per vertex per tick.
    local cursor = 1
    while cursor <= rows.count do
    (
        local index = rows[cursor]
        local n = rows[cursor+1]
        cursor += 2
        local ids = for j = cursor to (cursor+n-1) collect rows[j]
        cursor += n
        local values = for j = cursor to (cursor+n-1) collect rows[j]
        cursor += n
        skinOps.replaceVertexWeights skin index ids values
    )
    skinOps.invalidate skin 1
)
-- Max's Views > Show Transform Gizmo action. Table indices vary by plug-in set.
fn LXDragAxisAction =
(
    for i = 1 to actionMan.numActionTables do
    (
        local tbl = actionMan.getActionTable i
        if tbl.id == 0 do for j = 1 to tbl.numActionItems do
        (
            local item = tbl.getActionItem j
            if item.id == 40105 do return item
        )
    )
    undefined
)
fn LXDragMarkers coords =
(
    for i=1 to coords.count by 3 collect [coords[i],coords[i+1],coords[i+2]]
)
fn LXDragPositions obj ids countExpected =
(
    local m = snapshotAsMesh obj
    local result
    try
    (
        if m.numverts != countExpected do throw "Skin topology mismatch"
        result = for i in ids collect (getVert m i)
    )
    catch (delete m; throw())
    delete m
    result
)
fn LXDragStopWatch =
(
    deleteAllChangeHandlers id:#LXDragMapping
    LXDragPoseDirty = false
)
-- Camera projection and snapping use the active native viewport, in device pixels.
fn LXDragProject p =
(
    gw.setTransform (matrix3 1)
    -- Output coordinates use removeUIScaling. Keep native pixels here so the
    -- viewport HWND, SnapPoint and mapScreenToWorldRay all use the same units.
    gw.wTransPoint p removeUIScaling:false
)
fn LXDragSnap x y =
(
    if not snapMode.active then return undefined
    local g = (dotNetClass "Autodesk.Max.GlobalInterface").Instance
    local v = g.COREInterface.ActiveViewExp
    local pt = g.IPoint2NS.Create x y
    local outPt = g.IPoint2NS.Create 0 0
    local flags = (dotNetClass "Autodesk.Max.SnapFlags")
    local kind = if (snapMode.type as string) == "3D" then flags.In3d else flags.InPlane
    v.SnapPreview pt outPt undefined 0
    local hit = v.SnapPoint pt outPt undefined kind
    if snapMode.hit then (
        local p = snapMode.worldHitPoint
        if p != undefined then p else [hit.x,hit.y,hit.z]
    ) else undefined
)
fn LXDragWatch nodes =
(
    LXDragStopWatch()
    when transform nodes changes id:#LXDragMapping do (LXDragPoseDirty = true)
)
fn LXDragDraw =
(
    local data = LXDragData
    if data == undefined do return undefined
    gw.setTransform (matrix3 1)
    for item in data[1] do
    (
        gw.setColor #line item[3]
        gw.polyline #(item[1],item[2]) false
        gw.marker item[2] #diamond color:item[3]
        if item[4] != "" do gw.text item[2] item[4] color:item[3]
    )
    for item in data[2] do
    (
        local corners = item[1]
        gw.setColor #line item[2]
        for k = 1 to 4 do gw.polyline #(corners[k], corners[k+4]) false
        gw.polyline #(corners[1],corners[2],corners[3],corners[4]) true
        gw.polyline #(corners[5],corners[6],corners[7],corners[8]) true
        gw.marker item[3] #asterisk color:item[2]
        if item[4] != "" do gw.text item[3] item[4] color:item[2]
    )
    for p in data[3] do gw.marker p #circle color:(color 139 242 78)
    for p in data[4] do gw.marker p #hollowBox color:(color 255 156 55)
    gw.enlargeUpdateRect #whole
)
registerRedrawViewsCallback LXDragDraw
