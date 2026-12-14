-- LX Max Tools: per-process bridge. Only known plugin IDs are accepted.
global LXMaxBridgeTimer
global LXMaxBridgeRoot
global LXMaxBridgeSession
global LXMaxBridgeUserRoot
global LXMaxBridgeBusy = false
global LXMaxBridgeRequestedUserRoot
global LXMaxBridgeSource
global LXRigPayload
global LXRigResponse
global LXRigResultPath
try
(
    local previousTimer = LXMaxBridgeTimer
    if previousTimer != undefined do
    (
        previousTimer.Stop()
        dotNet.removeAllEventHandlers previousTimer
        previousTimer.Dispose()
    )
) catch()
LXMaxBridgeSource = getSourceFileName()
LXMaxBridgeRoot = (dotNetClass "System.IO.Path").GetFullPath ((getFilenamePath LXMaxBridgeSource) + "..")
fileIn (LXMaxBridgeRoot + "\\bridge\\rig_context.ms") quiet:true
(
    local proc = (dotNetClass "System.Diagnostics.Process").GetCurrentProcess()
    local started = proc.StartTime
    local utc = started.ToUniversalTime()
    local ticks = utc.Ticks
    local birth = (dotNetClass "System.Convert").ToString ticks
    local userRoot = LXMaxBridgeRequestedUserRoot
    LXMaxBridgeRequestedUserRoot = undefined
    if userRoot == undefined do (
        local localData = (dotNetClass "System.Environment").GetEnvironmentVariable "LOCALAPPDATA"
        if localData == undefined do localData = (dotNetClass "System.Environment").GetFolderPath ((dotNetClass "System.Environment+SpecialFolder").LocalApplicationData)
        local ioPath = dotNetClass "System.IO.Path"
        if not (ioPath.IsPathRooted localData) or (ioPath.GetPathRoot localData).count < 3 do throw "LOCALAPPDATA must be an absolute directory"
        userRoot = (ioPath.GetFullPath localData) + "\\LXMaxTools"
    )
    local ioPath = dotNetClass "System.IO.Path"
    if not (ioPath.IsPathRooted userRoot) or (ioPath.GetPathRoot userRoot).count < 3 do throw "Invalid explicit Max session root"
    userRoot = ioPath.GetFullPath userRoot
    LXMaxBridgeUserRoot = userRoot
    LXMaxBridgeSession = userRoot + "\\sessions\\" + (proc.Id as string) + "-" + birth
)
(dotNetClass "System.IO.Directory").CreateDirectory LXMaxBridgeSession

fn LXMaxBridgeEncode s = ((dotNetClass "System.Convert").ToBase64String ((dotNetClass "System.Text.Encoding").UTF8.GetBytes s))
fn LXMaxBridgeWrite path value =
(
    local io = dotNetClass "System.IO.File"
    local token = (dotNetClass "System.Guid").NewGuid()
    local tmp = path + "." + token.ToString() + ".tmp"
    io.WriteAllText tmp value (dotNetObject "System.Text.UTF8Encoding" false)
    if io.Exists path then
    (
        io.Replace tmp path (tmp + ".bak")
        io.Delete (tmp + ".bak")
    )
    else io.Move tmp path
)
fn LXMaxBridgeHeartbeat =
(
    local scene = maxFilePath + maxFileName
    if scene == "" do scene = "Untitled"
    local year = (((maxVersion())[1] / 1000) as integer) + 1998
    LXMaxBridgeWrite (LXMaxBridgeSession + "\\info") ("2\n" + (LXMaxBridgeEncode LXMaxBridgeRoot) + "\n" + (LXMaxBridgeEncode scene) + "\n" + (year as string))
)
fn LXMaxBridgeConnect =
(
    -- Reconnect only between safe idle points, never inside a brush/undo edit.
    if theHold.Holding() do return false
    local io = dotNetClass "System.IO.File"
    local pathClass = dotNetClass "System.IO.Path"
    local proc = (dotNetClass "System.Diagnostics.Process").GetCurrentProcess()
    local convert = dotNetClass "System.Convert"
    local started = proc.StartTime
    local utc = started.ToUniversalTime()
    local birth = convert.ToString utc.Ticks
    local requests = getFiles (LXMaxBridgeSession + "\\*.connect")
    for request in requests do
    (
        local targetBridge = undefined
        local previousBridge = pathClass.Combine LXMaxBridgeRoot "bridge\\LXMaxBridge.ms"
        local previousUserRoot = LXMaxBridgeUserRoot
        local switchStarted = false
        try
        (
            local lines = io.ReadAllLines request
            if lines.count != 6 or lines[1] != "LXCONNECT1" do throw "无效连接请求"
            if lines[2] != (proc.Id as string) or lines[3] != birth do throw "连接目标已变化"
            if (dotNetClass "System.DateTime").UtcNow.Ticks > (dotNetClass "System.Int64").Parse lines[4] do throw "连接请求已过期"
            local targetRoot = (dotNetClass "System.Text.Encoding").UTF8.GetString (convert.FromBase64String lines[5])
            if not (pathClass.IsPathRooted targetRoot) do throw "连接目录不是绝对路径"
            targetRoot = pathClass.GetFullPath targetRoot
            targetBridge = pathClass.Combine targetRoot "bridge\\LXMaxBridge.ms"
            if not (io.Exists (pathClass.Combine targetRoot ".lxtool\\manifest.json")) do throw "目标不是完整工具包"
            local stream = io.OpenRead targetBridge
            local sha = (dotNetClass "System.Security.Cryptography.SHA256").Create()
            local hash = undefined
            try (hash = (dotNetClass "System.BitConverter").ToString (sha.ComputeHash stream)) catch (stream.Close();sha.Dispose();throw())
            stream.Close();sha.Dispose()
            hash = substituteString (toLower hash) "-" ""
            if hash != lines[6] do throw "目标连接脚本摘要不符"
            LXMaxBridgeRequestedUserRoot = LXMaxBridgeUserRoot
            switchStarted = true
            fileIn targetBridge quiet:true
            io.Delete request
            -- The new bridge has already published a heartbeat for this PID.
            return true
        )
        catch
        (
            local errorText = getCurrentException() as string
            if switchStarted do
            (
                try
                (
                    LXMaxBridgeRequestedUserRoot = previousUserRoot
                    fileIn previousBridge quiet:true
                )
                catch (errorText += "\n恢复原连接失败：" + (getCurrentException() as string))
            )
            try (io.WriteAllText (request + ".result") errorText) catch()
            try (io.Delete request) catch()
        )
    )
    false
)
fn LXMaxBridgeRun id =
(
    local year = (((maxVersion())[1] / 1000) as integer) + 1998
    if year < 2023 or year > 2027 do throw "连接支持 3ds Max 2023–2027"
    if year < 2025 and (findItem #("rig-workbench", "ribbon", "retarget", "uv-overlap", "drag-weights") id) > 0 do
        throw "此工具窗口需要 PySide6（Max 2025及以上）；2023/2024连接及六款MAXScript工具可用"
    local script = case id of
    (
        "animation-bake": "动画烘焙工具.ms"
        "keyframe-formula": "自定义公式关键帧.ms"
        "material-split": "按材质ID拆分模型.ms"
        "parent-keep-world": "保持位移建立父子.ms"
        "pmx-import": "PMX导入.ms"
        "root-cleanup": "清理根骨骼.ms"
        "rig-workbench": "LX_RigSkin.ms"
        "drag-weights": "LX_DragWeights.ms"
        "ribbon": "LX_Ribbon.ms"
        "retarget": "LX_Retarget.ms"
        "uv-overlap": "LX_UVOverlap.ms"
        default: undefined
    )
    if script == undefined then throw "Unknown plugin ID"
    fileIn (LXMaxBridgeRoot + "\\" + script) quiet:true
)
fn LXMaxBridgeTick =
(
    if LXMaxBridgeBusy do return undefined
    if LXMaxBridgeConnect() do return undefined
    LXMaxBridgeBusy = true
    try
    (
        LXMaxBridgeHeartbeat()
        local requests = getFiles (LXMaxBridgeSession + "\\*.request")
        sort requests
        for request in requests do
        (
            local io = dotNetClass "System.IO.File"
            local working = request + ".working"
            if io.Exists request do
            (
                try
                (
                    io.Move request working
                    local lines = io.ReadAllLines working
                    local response = "OK"
                    try
                    (
                        if lines.count != 2 and lines.count != 3 do throw "Invalid request"
                        local expires = (dotNetClass "System.Int64").Parse lines[2]
                        if (dotNetClass "System.DateTime").UtcNow.Ticks > expires do throw "Request expired"
                        if lines[1] == "rig" then
                        (
                            if lines.count != 3 do throw "Missing rig payload"
                            LXRigPayload = lines[3]
                            LXRigResponse = undefined
                            LXRigResultPath = request + ".result"
                            undo off (python.ExecuteFile (LXMaxBridgeRoot + "\\bridge\\rig_entry.py"))
                            if LXRigResponse == undefined do throw "Rig bridge failed; see Max Python listener"
                            response = undefined
                        )
                        else LXMaxBridgeRun lines[1]
                    )
                    catch (response = "ERROR\n" + (LXMaxBridgeEncode (getCurrentException() as string)))
                    if response != undefined do LXMaxBridgeWrite (request + ".result") response
                    io.Delete working
                ) catch (format "LX Max bridge request failed: %\n" (getCurrentException()))
            )
        )
    ) catch
    (
        local errorText = getCurrentException() as string
        format "LX Max bridge: %\n" errorText
        try ((dotNetClass "System.IO.File").WriteAllText (LXMaxBridgeSession + "\\last-error.txt") errorText) catch()
    )
    LXMaxBridgeBusy = false
)
LXMaxBridgeHeartbeat()
LXMaxBridgeTimer = dotNetObject "System.Windows.Forms.Timer"
LXMaxBridgeTimer.Interval = 500
dotNet.addEventHandler LXMaxBridgeTimer "Tick" LXMaxBridgeTick
LXMaxBridgeTimer.Start()
format "LX Max Tools connected: %\n" LXMaxBridgeSession

-- An older v2 bridge can hand off to this build via its existing reconnect protocol.
global LXMaxAutoConnectRoot = LXMaxBridgeUserRoot
global LXMaxAutoConnectTimer
if LXMaxAutoConnectTimer == undefined do
(
    local dispatcher = LXMaxBridgeRoot + "\\bridge\\auto_connect.ms"
    if doesFileExist dispatcher do fileIn dispatcher quiet:true
)
