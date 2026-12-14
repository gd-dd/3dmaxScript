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
            if w > 0 do append row #(skinOps.getVertexWeightBoneID skin i j, w)
        )
        row
    )
)
fn LXDragWrite skin rows =
(
    for row in rows do skinOps.replaceVertexWeights skin row[1] row[2] row[3]
    skinOps.invalidate skin 1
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
fn LXDragTrackHandle node =
(
    deleteAllChangeHandlers id:#LXDragNativeMove
    -- Max can run a modal tracking loop during axis drags. Sample the final
    -- snapped transform here too, even when a Qt timer has not yet fired.
    when transform node changes id:#LXDragNativeMove handleAt:#redrawViews do
    (
        if theHold.holding() or mouse.buttonStates[1] do
            python.Execute "from drag_weights.window import native_preview; native_preview()"
    )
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
