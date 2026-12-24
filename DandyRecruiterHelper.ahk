#Requires AutoHotkey v2.0
#SingleInstance Force
#MaxThreadsPerHotkey 1

; DandyRecruiterAHK 1.2.0 - optional Windows helper for DandyRecruiter.
; Copyright (c) 2026 Dandy. All rights reserved.
; Stable Windows companion for the separately installed addon.
; Pair with DandyRecruiter 1.6.4 for verified invites and announcements.
; The addon owns eligibility and preventive pacing; this helper has no limiter.
; Prior tagged helper versions remain available on GitHub.
; Source and version history: https://github.com/nutiler/dandyrecruiterapps
;
; EASY SETUP
; 1. Install AutoHotkey v2 from https://www.autohotkey.com/.
; 2. Exit all other helper copies, then double-click your chosen download.
; 3. Setup lets you choose a Step key/button and WoW Recruit next key.
;    Choose Left and F8 for the Left Arrow workflow. Existing controls are kept.
;    Defaults are Up and F8. Matching DandyRecruiter builds provide F8.
;    For a custom key, bind the SAME key to Recruit next in WoW under
;    Key Bindings > Dandy Suite > DandyRecruiter. Older builds also support
;    an action button containing /dandyrecruit queued.
; 4. Save, focus the recruiter client, close chat/copy input and press
;    Ctrl+Alt+your Step key/button to arm that client. Esc disarms it.
; 5. A floating button appears for the active armed client. Left-click it once
;    for each separate action, or use the Step key: Recruit next, Ctrl+C,
;    Done copying, Enter (open chat), Ctrl+V, Enter (send).
;    For invites and ads, Done copying requests and reads the addon's receipt.
;    Scans, reloads and verified Guild Purge notices still use Enter there.
;    Inspect the line before the final click. Holding never repeats; clicks
;    during a running step are discarded. The tray can hide/show the button.
; A copied waiting status is not an invite or command: the next tap sends
; Escape only, then another tap retries Recruit next when ready.
; A missing/empty copy discards the unfinished command and stays armed at step one.
; The next physical tap retries Recruit next; timeout recovery sends no key.
; Fresh unrecognized copied text still stops without sending Escape. Close
; unfinished input yourself, then re-arm. Attempt counts are retained.
; Reopen Setup from the AutoHotkey tray icon. Saving disarms every client;
; close unfinished chat/copy input manually before arming again.
;
; Auto-detects _forever_ installations on any drive. Each client owns its state.
; Alt-Tab retires pre-chat work; the next tap requests a fresh action. Losing
; focus while native chat could be open stops for manual cleanup and re-arming.
; Ordinary gaps between taps do not reset the current foreground cycle.
; Mouse movement does not affect steps. Taps while a main mouse button is held
; send nothing. Releasing ordinary mouse input discards an unfinished cycle
; without sending keys; the next physical tap starts at Recruit next.
; Pressing the WoW Recruit next key separately during a helper cycle stops the
; remaining helper input. Close unfinished WoW input, then re-arm.
; Close any unfinished native chat/copy input before starting that fresh cycle.
; The addon owns recruitment pacing and its cooldown display. This helper
; shows final invite attempts per armed client, not confirmed invitations.
; A completed cycle stays armed at step one. The attempt count continues.
; Brief input settling gives WoW time to update before the next separate tap.
; Transient clipboard reads retry without sending another copy key.
; When stopped, clear unfinished game input before clicking the floating
; button to re-arm. Re-arming itself sends no game action.
; The addon supplies the highlighted /ginvite First Last, /who or exact /reload command.
; Opt-in announcement copies have a scoped fresh marker. Only this helper
; removes that marker before pasting the native channel command. Plain public
; chat commands are never accepted from the clipboard. Start with Recruit next
; and let the helper copy the selected line. Manual copy is for pasting by hand.
; Announcement copies expire after two minutes, and finished tokens cannot
; replay through a wait.
; Older addon builds without keyboard /who fallback need Scan next/Wingman
; to obtain Ready players first. Native server/addon cooldowns still apply.
; Exit from the tray menu to stop. Setup saves controls for this
; Windows user; no account settings, game data or executable are bundled.
; Guild Purge: in WoW bind Ctrl+Shift+F9 to Review next guild kick under
; Dandy Suite > DandyRecruiter. Disarm recruiting for that WoW client.
; In Guild Purge, build a queue and tap Ctrl+Alt+Shift+Step to arm purge mode.
; Tap Step separately to open the native roster, select the reviewed member,
; open Remove, and accept the named native confirmation. Esc disarms.
; Guild Purge sets the native Zone sort before navigating to a member.
; When a guild notice is due, the same separate taps review and submit it.
; This optional helper is not required by the addon. Its separate taps are
; not a guarantee of approval by Blizzard or CurseForge.

; The Apps ZIP adds Guild Discord Relay and Guild Sync to the tray.
; Use Guild Sync without WoW. Close a sync-only window before opening
; Guild Discord Relay with WoW running for both features.
helperBuild := "stable-1.2.0 announcement-flow input-guard guild-relay"
settings := {stepKey: "Up", actionKey: "F8"}
inviteMacroKey := "{F8}"
foreverExe := ""
cycles := Map()
nativePurgeSubmitted := Map()
stepOwner := 0
stepHeld := false
clickOwner := 0
clickHeld := false
clickRearm := false
clickIgnored := false
clickPanel := 0
clickPanelButton := 0
clickPanelHeading := 0
clickPanelStatus := 0
clickPanelState := 0
clickPanelVisible := false
clickPanelEnabled := true
registeredHotkeys := []
reconfiguring := false
hotkeysReady := false
restartRequired := false
settingsPath := A_AppData "\DandyRecruiterAHK\settings.ini"
setupWindow := 0
setupStep := 0
setupAction := 0
setupNotice := 0
SetKeyDelay(25, 35)
InitializeHelper()

SupportedKeys(includeMouse := false) {
    keys := ["Up", "Down", "Left", "Right", "Home", "End", "PgUp", "PgDn", "Insert"]
    if !includeMouse
        keys.Push("Delete")
    Loop 24
        keys.Push("F" A_Index)
    Loop 10
        keys.Push("Numpad" (A_Index - 1))
    for _, key in ["NumpadAdd", "NumpadSub", "NumpadMult", "NumpadDiv"]
        keys.Push(key)
    if !includeMouse
        keys.Push("NumpadDot")
    Loop 26
        keys.Push(Chr(64 + A_Index))
    Loop 10
        keys.Push((A_Index - 1) "")
    if includeMouse {
        for _, key in ["MButton", "XButton1", "XButton2"]
            keys.Push(key)
    }
    return keys
}

NormalizeKey(key, includeMouse := false) {
    if Type(key) != "String"
        throw ValueError("Choose a key from the list.")
    for _, allowed in SupportedKeys(includeMouse) {
        if StrLower(key) == StrLower(allowed)
            return allowed
    }
    throw ValueError("That key is not supported. Choose a key from the list.")
}

NormalizeConfig(stepKey, actionKey) {
    result := {stepKey: NormalizeKey(stepKey, true), actionKey: NormalizeKey(actionKey)}
    if result.stepKey == result.actionKey
        throw ValueError("Choose different Step and Recruit next keys.")
    return result
}

HotkeyPlan(config) {
    checked := NormalizeConfig(config.stepKey, config.actionKey)
    key := checked.stepKey
    plan := [
        {context: "forever", predicate: IsForeverActive, key: "^!" key, callback: ToggleCycle},
        {context: "forever", predicate: IsForeverActive, key: "$^!+" key, callback: PurgeStep},
        {context: "armed", predicate: InArmedWindow, key: "~*!Tab", callback: PauseActive},
        {context: "armed", predicate: InArmedWindow, key: "~$Esc", callback: DisarmActive},
        {context: "step", predicate: CanMarkStep, key: "$*" key, callback: MarkStepDown},
        {context: "tracked", predicate: HasCycles, key: "~$*" key, callback: IgnoreStep},
        {context: "tracked", predicate: HasCycles, key: "~$*" key " Up", callback: ReleaseStep},
        {context: "click", predicate: CanMarkClick, key: "$*LButton", callback: MarkClickDown},
        {context: "click-release", predicate: HasClickPress, key: "$*LButton Up", callback: ReleaseClick},
        {context: "armed", predicate: InArmedWindow, key: "~$*LButton", callback: InterruptForMouse},
        {context: "armed", predicate: InArmedWindow, key: "~$*RButton", callback: InterruptForMouse},
        {context: "armed", predicate: InArmedWindow, key: "~$*" checked.actionKey, callback: InterruptForAction}
    ]
    return plan
}

SetHotkeyPlan(plan, enabled) {
    failures := []
    try {
        for _, item in plan {
            if enabled {
                HotIf(item.predicate)
                Hotkey(item.key, item.callback, "On")
            } else {
                ; Rollback must visit the entire plan: later entries may exist
                ; even when an earlier registration failed partway through.
                try {
                    HotIf(item.predicate)
                    Hotkey(item.key, "Off")
                } catch TargetError {
                    ; A not-yet-created variant is already inactive.
                    continue
                } catch as problem {
                    failures.Push(problem)
                }
            }
        }
    } finally {
        HotIf()
    }
    if failures.Length
        throw failures[1]
}

ReplaceHotkeys(config) {
    global registeredHotkeys, hotkeysReady, restartRequired
    if restartRequired
        throw Error("Controls require a restart. Exit and restart the helper before using it.")
    next := HotkeyPlan(config)
    previous := registeredHotkeys
    hotkeysReady := false
    try {
        SetHotkeyPlan(previous, false)
        SetHotkeyPlan(next, true)
    } catch as problem {
        ; Every variant stays ineligible unless cleanup and restoration finish.
        cleanupFailed := false
        for _, plan in [next, previous] {
            try SetHotkeyPlan(plan, false)
            catch
                cleanupFailed := true
        }
        if cleanupFailed {
            restartRequired := true
            registeredHotkeys := []
            throw Error("Controls stopped because a hotkey could not be disabled. Exit and restart the helper before using it.")
        }
        try {
            SetHotkeyPlan(previous, true)
            registeredHotkeys := previous
            hotkeysReady := previous.Length > 0
        } catch {
            restartRequired := true
            registeredHotkeys := []
            hotkeysReady := false
            throw Error("Hotkeys could not be restored. Exit and restart the helper before using it.")
        }
        throw problem
    }
    registeredHotkeys := next
    hotkeysReady := true
}

ReadSettings() {
    global settingsPath
    defaults := NormalizeConfig("Up", "F8")
    if !FileExist(settingsPath)
        return {config: defaults, setup: true, notice: "Choose your controls, then bind the same Recruit next key in WoW."}
    try {
        if IniRead(settingsPath, "Helper", "schema", "") != "1"
            throw ValueError("Unknown settings format")
        checked := NormalizeConfig(IniRead(settingsPath, "Helper", "stepKey", ""), IniRead(settingsPath, "Helper", "actionKey", ""))
        return {config: checked, setup: false, notice: ""}
    } catch {
        return {config: defaults, setup: true, notice: "Saved controls could not be read. Defaults are active until you Save valid choices."}
    }
}

WriteSettings(config) {
    global settingsPath
    config := NormalizeConfig(config.stepKey, config.actionKey)
    SplitPath(settingsPath, , &folder)
    DirCreate(folder)
    temporary := settingsPath "." DllCall("GetCurrentProcessId", "UInt") "." A_TickCount ".tmp"
    try {
        ; Preserve unknown local fields instead of rebuilding the user's INI.
        if FileExist(settingsPath)
            FileCopy(settingsPath, temporary, false)
        IniWrite("1", temporary, "Helper", "schema")
        IniWrite(config.stepKey, temporary, "Helper", "stepKey")
        IniWrite(config.actionKey, temporary, "Helper", "actionKey")
        FileMove(temporary, settingsPath, true)
    } catch as problem {
        try FileDelete(temporary)
        throw problem
    }
}

ApplySettings(stepKey, actionKey) {
    global settings, inviteMacroKey, reconfiguring, hotkeysReady, restartRequired
    if restartRequired
        throw Error("Controls require a restart. Exit and restart the helper before using it.")
    checked := NormalizeConfig(stepKey, actionKey)
    previous := settings
    reconfiguring := true
    try {
        DisarmAll()
        ReplaceHotkeys(checked)
        try WriteSettings(checked)
        catch as problem {
            try ReplaceHotkeys(previous)
            catch {
                ; Even a clean inner rollback can restore the NEW plan. It
                ; cannot be used with the still-OLD settings/action key.
                restartRequired := true
                hotkeysReady := false
                throw Error("Settings could not be restored. Exit and restart the helper before using it.")
            }
            throw problem
        }
        settings := checked
        inviteMacroKey := "{" checked.actionKey "}"
    } finally {
        reconfiguring := false
    }
}

OtherRecruiterHelperRunning() {
    previous := A_DetectHiddenWindows
    DetectHiddenWindows(true)
    try {
        for _, window in WinGetList("ahk_class AutoHotkey") {
            if window == A_ScriptHwnd
                continue
            try title := WinGetTitle("ahk_id " window)
            catch
                continue
            if RegExMatch(title, "i)(?:^|\\)DandyRecruiterHelper(?:-[0-9]+\.[0-9]+\.[0-9]+(?:-local)?)?(?: \([0-9]+\))?\.ahk - AutoHotkey v")
                return true
        }
    } finally DetectHiddenWindows(previous)
    return false
}

InitializeHelper() {
    global settings, inviteMacroKey, helperBuild
    if OtherRecruiterHelperRunning() {
        MsgBox("Another DandyRecruiter helper is running. Exit it from its tray icon, then launch this copy again.", "DandyRecruiter Helper", "Icon!")
        ExitApp()
    }
    loaded := ReadSettings()
    settings := loaded.config
    inviteMacroKey := "{" settings.actionKey "}"
    try ReplaceHotkeys(settings)
    catch as problem {
        MsgBox("Controls could not start. No helper input is enabled.`n" problem.Message, "DandyRecruiter Helper", "Icon!")
        ExitApp()
    }
    A_IconTip := "DandyRecruiter Helper - " helperBuild " - Setup in tray menu"
    A_TrayMenu.Delete()
    A_TrayMenu.Add("Setup...", ShowSetup)
    A_TrayMenu.Default := "Setup..."
    A_TrayMenu.Add("Show click button", ToggleClickPanel)
    A_TrayMenu.Check("Show click button")
    A_TrayMenu.Add("Disarm all clients", DisarmAllNotice)
    A_TrayMenu.Add("Guild Discord Relay...", OpenGuildDiscordRelay)
    A_TrayMenu.Add("Guild Sync...", OpenGuildDiscordRelay)
    A_TrayMenu.Add()
    A_TrayMenu.Add("Exit", ExitHelper)
    if loaded.setup
        ShowSetup(loaded.notice)
}

OpenGuildDiscordRelay(itemName := "", *) {
    static workerPid := 0
    title := "DandyRecruiter Guild Discord Relay"
    relayWindow := WinExist(title " ahk_class TkTopLevel")
    if relayWindow {
        try {
            WinActivate("ahk_id " relayWindow)
            return
        }
    }
    if workerPid && ProcessExist(workerPid) {
        MsgBox("The relay is already running. Open its existing window or wait for it to finish starting.", title, "Iconi")
        return
    }
    worker := A_ScriptDir "\guild_relay_app.py"
    if !FileExist(worker) {
        MsgBox("For Guild Discord Relay and Guild Sync, extract the Apps ZIP and keep guild_relay_app.py beside this helper.", title, "Icon!")
        return
    }
    ; The shared window supports standalone Discord sync without any game access.
    syncOnly := itemName == "Guild Sync..."
    if !syncOnly {
        try wowWindow := GuildRelayWoWWindow()
        catch ValueError as problem {
            MsgBox(problem.Message, title, "Icon!")
            return
        }
    }
    python := FindGuildRelayPython()
    if !IsObject(python) {
        MsgBox("Install Python 3.10 or later with Tkinter, then open the relay from the tray again.", title, "Icon!")
        return
    }
    ; Pass only the local window and helper process IDs. The relay owns its
    ; configuration, credential prompt, and lifetime independently of recruiting.
    command := '"' python.path '"' python.flags ' "' worker '"'
    if !syncOnly {
        helperPid := DllCall("GetCurrentProcessId", "UInt")
        command .= " --wow-hwnd " wowWindow " --helper-pid " helperPid
    }
    try Run(command, A_ScriptDir, "", &workerPid)
    catch {
        workerPid := 0
        MsgBox("The relay could not start. Check that Python 3.10 or later with Tkinter is installed.", title, "Icon!")
    }
}

GuildRelayWoWWindow() {
    active := WinActive("A")
    if IsForeverWindow(active)
        return active
    found := 0
    for _, window in WinGetList() {
        if !IsForeverWindow(window)
            continue
        if found
            throw ValueError("More than one WoW Forever window is open. Focus the relay client or leave only that client open, then try again.")
        found := window
    }
    if !found
        throw ValueError("Open WoW Forever and log into the relay character before opening the relay.")
    return found
}

FindGuildRelayPython() {
    localFolder := EnvGet("LOCALAPPDATA")
    launcherFolders := [A_WinDir]
    if localFolder != ""
        launcherFolders.Push(localFolder "\Programs\Python\Launcher", localFolder "\Microsoft\WindowsApps")
    pathFolders := []
    for _, rawFolder in StrSplit(EnvGet("PATH"), ";") {
        folder := Trim(rawFolder, '"' Chr(9) " ")
        if RegExMatch(folder, "i)^(?:[a-z]:\\|\\\\)") {
            pathFolders.Push(folder)
            launcherFolders.Push(folder)
        }
    }
    for _, folder in launcherFolders {
        candidate := folder "\pyw.exe"
        if FileExist(candidate)
            return {path: candidate, flags: " -3"}
    }
    roots := [A_ProgramFiles]
    if localFolder != ""
        roots.InsertAt(1, localFolder "\Programs\Python")
    newest := 0
    executable := ""
    for _, folder in roots {
        Loop Files folder "\Python3*", "D" {
            if !RegExMatch(A_LoopFileName, "^Python3(\d+)(?:[-.].*)?$", &version)
                continue
            minor := Integer(version[1])
            candidate := A_LoopFileFullPath "\pythonw.exe"
            if minor >= 10 && minor > newest && FileExist(candidate) {
                newest := minor
                executable := candidate
            }
        }
    }
    if executable != ""
        return {path: executable, flags: ""}
    if localFolder != "" {
        ; Package-specific aliases work even without WindowsApps on PATH.
        Loop Files localFolder "\Microsoft\WindowsApps\PythonSoftwareFoundation.Python.3.*_*", "D" {
            candidate := A_LoopFileFullPath "\pythonw.exe"
            if RegExMatch(A_LoopFileName, "^PythonSoftwareFoundation\.Python\.3\.(\d+)_", &version)
                && Integer(version[1]) >= 10 && FileExist(candidate)
                return {path: candidate, flags: ""}
        }
    }
    for _, folder in pathFolders {
        if RegExMatch(RTrim(folder, "\"), "i)\\Microsoft\\WindowsApps$")
            continue
        candidate := folder "\pythonw.exe"
        if FileExist(candidate)
            return {path: candidate, flags: ""}
    }
    return 0
}

ShowSetup(notice := "", *) {
    global setupWindow, setupStep, setupAction, setupNotice, settings, helperBuild
    if !IsObject(setupWindow) {
        setupWindow := Gui("", "DandyRecruiter Helper - Setup - " helperBuild)
        setupWindow.SetFont("s10", "Segoe UI")
        setupWindow.AddText("w480", "Choose one key or side mouse button to advance each separate step.")
        setupWindow.AddText("xm y+16", "Step key / button")
        setupStep := setupWindow.AddDropDownList("xm y+5 w230", SupportedKeys(true))
        setupWindow.AddText("xm y+16", "WoW Recruit next key")
        setupAction := setupWindow.AddDropDownList("xm y+5 w230", SupportedKeys())
        setupWindow.AddText("xm y+16 w480", "Matching DandyRecruiter builds provide F8 automatically. For another key, bind that same key in WoW: Key Bindings > Dandy Suite > DandyRecruiter. Older builds also support /dandyrecruit queued.")
        setupWindow.AddText("xm y+12 w480", "Ctrl+Alt+your Step key/button arms or resets a stopped recruiter. Close unfinished input first. Esc disarms active cycles; stopped cycles retain counts. Tap and release once per step.")
        setupWindow.AddText("xm y+14 w480", "Recruitment pacing and cooldowns are controlled by DandyRecruiter in WoW.")
        setupWindow.AddText("xm y+12 w480", "Guild Purge: bind Ctrl+Shift+F9 to Review next guild kick in WoW. Disarm recruiting, then tap Ctrl+Alt+Shift+your Step key/button with the purge queue open. Review the named native confirmation before the final tap.")
        setupNotice := setupWindow.AddText("xm y+12 w480", "")
        setupWindow.AddButton("xm y+16 w110 Default", "Save").OnEvent("Click", SaveSetup)
        setupWindow.AddButton("x+10 w110", "Cancel").OnEvent("Click", HideSetup)
        setupWindow.OnEvent("Close", HideSetup)
        setupWindow.OnEvent("Escape", HideSetup)
    }
    SelectChoice(setupStep, SupportedKeys(true), settings.stepKey)
    SelectChoice(setupAction, SupportedKeys(), settings.actionKey)
    ; Tray callbacks pass their menu item name; only startup supplies a notice.
    setupNotice.Text := Type(notice) == "String" && notice != "Setup..." ? notice : "Saving disarms all clients. Close unfinished chat/copy input manually before re-arming."
    setupWindow.Show("AutoSize")
}

SelectChoice(control, choices, value) {
    for index, key in choices {
        if key == value {
            control.Choose(index)
            return
        }
    }
}

SaveSetup(*) {
    global setupWindow, setupStep, setupAction, setupNotice
    try ApplySettings(setupStep.Text, setupAction.Text)
    catch as problem {
        setupNotice.Text := "Not saved: " problem.Message
        return
    }
    setupWindow.Hide()
    ToolTip("Controls saved. Focus WoW and arm with " ArmLabel() ".`nThe helper is unarmed.")
    SetTimer(HideIdleTip, -3500)
}

HideSetup(*) {
    global setupWindow
    if IsObject(setupWindow)
        setupWindow.Hide()
}

; Only describe the helper's validated command. Never inspect the clipboard
; to guess a destination or change which inputs are allowed.
IsRecruitGuildDraft(state) {
    return !state.purge && state.step >= 3 && state.step <= 6
        && state.commandKind == "announcement" && InStr(state.copied, "/guild ", true) == 1
}

ClickPanelLabel(state) {
    if state.halted
        return "Click to re-arm"
    if state.mousePaused || GetKeyState("RButton", "P")
        return "Release mouse buttons"
    if state.recoverFocus
        return "Finish waiting step"
    if state.purgeNotice {
        labels := ["1/6  Prepare guild notice", "2/6  Copy guild notice", "3/6  Done copying",
            "4/6  Open WoW chat", "5/6  Paste guild notice", "6/6  Post reviewed guild notice"]
        return labels[state.step]
    }
    if state.purge
        return "Guild Purge: next step"
    if IsRecruitGuildDraft(state) {
        labels := ["", "", "3/6  Finish copying guild message", "4/6  Open chat for guild message",
            "5/6  Paste guild message", "6/6  Send to guild chat"]
        return labels[state.step]
    }
    labels := ["1/6  Recruit next", "2/6  Copy command", "3/6  Done copying",
        "4/6  Open chat", "5/6  Paste command", state.commandKind == "scan" ? "6/6  Send scan"
            : state.commandKind == "reload" ? "6/6  Reload UI"
            : state.commandKind == "announcement" ? "6/6  Post ad" : "6/6  Send invite"]
    return labels[state.step]
}

ShowStatusTip(text) {
    tip := ToolTip(text)
    if !tip
        return
    try {
        ; Apply colors to this script's tooltip. The OS still positions it and owns its input.
        if DllCall("UxTheme\SetWindowTheme", "Ptr", tip, "WStr", "", "WStr", "", "Int") != 0
            return
        margins := Buffer(16, 0)
        horizontal := Round(12 * A_ScreenDPI / 96), vertical := Round(8 * A_ScreenDPI / 96)
        NumPut("Int", horizontal, "Int", vertical, "Int", horizontal, "Int", vertical, margins)
        title := "DandyRecruiter"
        SendMessage(0x413, 0x2B2118, 0, , tip) ; TTM_SETTIPBKCOLOR
        SendMessage(0x414, 0xF4EFE9, 0, , tip) ; TTM_SETTIPTEXTCOLOR
        SendMessage(0x418, 0, Round(350 * A_ScreenDPI / 96), , tip) ; TTM_SETMAXTIPWIDTH
        SendMessage(0x41A, 0, margins.Ptr, , tip) ; TTM_SETMARGIN
        SendMessage(0x421, 0, StrPtr(title), , tip) ; TTM_SETTITLEW
        SendMessage(0x41D, 0, 0, , tip) ; TTM_UPDATE
    }
}

PresentStep(state, text) {
    global clickPanel, clickPanelButton, clickPanelHeading, clickPanelStatus, clickPanelState, clickPanelVisible, clickPanelEnabled
    if !IsCurrent(state)
        return
    if !clickPanelEnabled {
        ShowStatusTip(text)
        return
    }
    try {
        if !IsObject(clickPanel) {
            ; Keep WoW's native text input focused while the helper is clicked.
            clickPanel := Gui("+AlwaysOnTop +ToolWindow +E0x08000000 -MinimizeBox -MaximizeBox", "DandyRecruiter")
            clickPanel.BackColor := "18212B"
            try {
                ; Windows 11 can match the native title bar to the panel.
                DllCall("Dwmapi\DwmSetWindowAttribute", "Ptr", clickPanel.Hwnd, "UInt", 35, "UInt*", 0x2B2118, "UInt", 4, "Int")
                DllCall("Dwmapi\DwmSetWindowAttribute", "Ptr", clickPanel.Hwnd, "UInt", 36, "UInt*", 0xF4EFE9, "UInt", 4, "Int")
            }
            clickPanel.MarginX := 14
            clickPanel.MarginY := 12
            clickPanel.SetFont("s11 Bold", "Segoe UI")
            clickPanelHeading := clickPanel.AddText("w298 r1 BackgroundTrans", "")
            clickPanel.SetFont("s10 Norm cE9EFF4", "Segoe UI")
            clickPanelStatus := clickPanel.AddText("xm y+6 w298 r8 BackgroundTrans", "")
            clickPanel.SetFont("s10 Bold c202731", "Segoe UI")
            clickPanelButton := clickPanel.AddButton("xm y+10 w298 h36 -Tabstop", "")
            clickPanel.OnEvent("Close", HideClickPanelNotice)
            ; Raw physical Down/Up handlers own stepping. No GUI Click callback
            ; can advance the same physical release a second time.
        }
        action := ClickPanelLabel(state)
        heading := state.halted ? "Stopped" : action == "Release mouse buttons" ? "Paused"
            : state.recoverFocus ? "Waiting" : "Ready"
        if clickPanelHeading.Text != heading {
            clickPanelHeading.SetFont("c" (state.halted ? "FFA498" : heading == "Ready" ? "9FDCA8" : "FFD18A"))
            clickPanelHeading.Text := heading
        }
        clickPanelButton.Text := action
        clickPanelStatus.Text := state.halted && InStr(text, "STOPPED: ", true) == 1 ? SubStr(text, 10) : text
        if !clickPanelVisible || !IsObject(clickPanelState) || clickPanelState != state {
            clickPanel.Show("Hide AutoSize")
            WinGetPos(, , &panelWidth, &panelHeight, clickPanel.Hwnd)
            WinGetClientPos(&x, &y, &width, &height, "ahk_id " state.window)
            clickPanel.Show("NA x" (x + Max(0, width - panelWidth - 20)) " y" (y + Max(0, height - panelHeight - 20)))
        }
        clickPanelState := state
        clickPanelVisible := true
        ToolTip()
    } catch {
        clickPanelEnabled := false
        try A_TrayMenu.Uncheck("Show click button")
        HideClickPanel()
        if IsObject(clickPanel)
            try clickPanel.Destroy()
        clickPanel := 0
        clickPanelButton := 0
        clickPanelHeading := 0
        clickPanelStatus := 0
        ShowStatusTip(text)
    }
}

NeedsClickPanel(state) {
    global clickPanelEnabled, clickPanelVisible, clickPanelState
    return clickPanelEnabled && (!clickPanelVisible || !IsObject(clickPanelState) || clickPanelState != state)
}

HideClickPanel() {
    global clickPanel, clickPanelState, clickPanelVisible
    CancelClickPress()
    if clickPanelVisible && IsObject(clickPanel)
        clickPanel.Hide()
    clickPanelState := 0
    clickPanelVisible := false
}

HideClickPanelNotice(*) {
    global clickPanelEnabled
    clickPanelEnabled := false
    A_TrayMenu.Uncheck("Show click button")
    HideClickPanel()
}

ToggleClickPanel(*) {
    global clickPanelEnabled
    clickPanelEnabled := !clickPanelEnabled
    if clickPanelEnabled
        A_TrayMenu.Check("Show click button")
    else {
        A_TrayMenu.Uncheck("Show click button")
        HideClickPanel()
    }
    state := ActiveCycle()
    if IsObject(state)
        ShowStep(state)
}

IsClickPanelPointer(*) {
    global clickPanel, clickPanelButton, clickPanelVisible
    if !clickPanelVisible || !IsObject(clickPanel) || !IsObject(clickPanelButton)
        return false
    try {
        MouseGetPos(, , &window, &control, 2)
        return window == clickPanel.Hwnd && control == clickPanelButton.Hwnd
    }
    return false
}

CanMarkClick(*) {
    global clickPanelState
    state := ActiveCycle()
    return InArmedWindow() && IsObject(state) && IsCurrent(state)
        && IsObject(clickPanelState) && clickPanelState == state && IsClickPanelPointer()
}

HasClickPress(*) {
    global clickHeld
    return clickHeld
}

CancelClickPress(state := 0) {
    global clickOwner, clickRearm, clickIgnored
    if !IsObject(state) || (IsObject(clickOwner) && clickOwner == state) {
        clickOwner := 0
        clickRearm := false
        clickIgnored := false
    }
}

IsOwnedClickHold(state) {
    global clickOwner, clickHeld
    return clickHeld && IsObject(clickOwner) && clickOwner == state && IsCurrent(state)
        && GetKeyState("LButton", "P") && !GetKeyState("RButton", "P") && IsClickPanelPointer()
}

MarkClickDown(*) {
    global clickHeld, clickOwner, clickRearm, clickIgnored, stepOwner, stepHeld
    if clickHeld
        return
    clickHeld := true
    CancelClickPress()
    state := ActiveCycle()
    if !IsObject(state) || !CanMarkClick() || HasModifiers()
        || IsObject(stepOwner) || stepHeld || GetKeyState("RButton", "P")
        return
    if state.busy {
        ; Recognize the owned mouse hold for the running transaction, but
        ; discard this extra click instead of queuing another step.
        clickOwner := state
        clickIgnored := true
        return
    }
    ; Recognize this owned press before reconciling physical mouse state.
    clickOwner := state
    ReconcileCycle(state)
    if state.mousePaused {
        CancelClickPress(state)
        return
    }
    clickRearm := state.halted
    if !state.halted
        state.paused := false
}

ReleaseClick(*) {
    global clickHeld, clickOwner, clickRearm, clickIgnored
    state := clickOwner
    rearm := clickRearm
    ignored := clickIgnored
    CancelClickPress()
    clickHeld := false
    if ignored || !IsObject(state) || !IsCurrent(state) || !IsClickPanelPointer()
        || state.busy || HasModifiers() || MouseButtonsDown()
        return
    if rearm {
        RearmCycle(state)
        return
    }
    ReconcileCycle(state)
    RunStep(state)
}

ReconcileClickPress() {
    global clickHeld, clickIgnored, clickOwner
    ; A busy release callback may suppress another release of that hotkey.
    ; Retire only the explicitly ignored press when its physical button is up.
    if clickHeld && !GetKeyState("LButton", "P") && (clickIgnored || !IsObject(clickOwner)) {
        CancelClickPress()
        clickHeld := false
    }
}

DisarmAll(*) {
    global cycles, stepOwner, stepHeld
    states := []
    for _, state in cycles
        states.Push(state)
    for _, state in states
        Disarm(state)
    stepOwner := 0
    stepHeld := false
    HideClickPanel()
    SetTimer(WatchFocus, 0)
    ToolTip()
}

DisarmAllNotice(*) {
    DisarmAll()
    ToolTip("All recruiter clients are disarmed. Close unfinished chat/copy input manually.")
    SetTimer(HideIdleTip, -3500)
}

ExitHelper(*) {
    DisarmAll()
    ExitApp()
}

ArmLabel(purge := false) {
    global settings
    return "Ctrl+Alt+" (purge ? "Shift+" : "") settings.stepKey
}

IsForeverActive(*) {
    global reconfiguring, hotkeysReady
    return !reconfiguring && hotkeysReady && IsForeverWindow(WinActive("A"))
}

CanMarkStep(*) {
    return InArmedWindow() && !HasModifiers()
}

PauseActive(*) {
    PauseCycle(ActiveCycle())
}

DisarmActive(*) {
    state := ActiveCycle()
    ; Physical Escape still reaches WoW, but must not erase a stopped
    ; client's attempt count before its explicit reset/re-arm chord.
    if IsObject(state) && state.halted
        return
    Disarm(state)
}

IsForeverWindow(hwnd) {
    global foreverExe
    if !hwnd
        return false
    try return IsForeverPath(WinGetProcessPath("ahk_id " hwnd), foreverExe)
    catch
        return false
}

IsForeverPath(path, configuredPath := "") {
    if Type(path) != "String" || Type(configuredPath) != "String"
        return false
    normalized := StrLower(StrReplace(path, "/", "\"))
    if !RegExMatch(normalized, '^(?:[a-z]:\\|\\\\[^\\]+\\[^\\]+\\)(?:[^\\]+\\)*_forever_\\(?:wow|wowclassic)\.exe$')
        return false
    return configuredPath == "" || normalized == StrLower(StrReplace(configuredPath, "/", "\"))
}

InArmedWindow(*) {
    global reconfiguring, hotkeysReady
    return !reconfiguring && hotkeysReady && IsObject(ActiveCycle())
}

HasCycles(*) {
    global cycles, reconfiguring, hotkeysReady
    return !reconfiguring && hotkeysReady && cycles.Count > 0
}

ActiveCycle() {
    global cycles
    hwnd := WinActive("A")
    return cycles.Has(hwnd) ? cycles[hwnd] : 0
}

HasModifiers() {
    return GetKeyState("Ctrl", "P") || GetKeyState("Alt", "P") || GetKeyState("Shift", "P")
        || GetKeyState("LWin", "P") || GetKeyState("RWin", "P")
}

OwnsCycle(state) {
    global cycles
    return IsObject(state) && cycles.Has(state.window) && cycles[state.window] == state
}

IsTrackedWindow(state) {
    try return WinGetPID("ahk_id " state.window) == state.pid
    catch
        return false
}

IsCurrent(state) {
    return OwnsCycle(state) && IsTrackedWindow(state) && WinActive("ahk_id " state.window)
}

CanSend(state) => IsCurrent(state) && !state.halted && !state.paused && !state.mousePaused && !HasModifiers() && (!MouseButtonsDown() || (state.busy && IsOwnedClickHold(state)))

ResetCommandPhase(state, keepReadyAt := false) {
    changed := state.step != 1 || state.copied != "" || state.commandKind != ""
        || state.recoverFocus || state.waitingStatus || state.purgeNotice
        || (state.HasOwnProp("announcementCopy") && state.announcementCopy != "")
    state.step := 1
    state.copied := ""
    state.commandKind := ""
    state.copySequence := 0
    state.verifiedCommand := ""
    state.announcementCopy := ""
    state.announcementId := ""
    state.announcementReadAt := 0
    state.recoverFocus := false
    state.waitingStatus := false
    state.purgeNotice := false
    state.purgeNoticeTarget := 0
    if state.purge
        ResetNativePurgeReview(state)
    state.restartPending := false
    if !keepReadyAt
        state.readyAt := 0
    return changed
}

ReconcileCycle(state) {
    if !OwnsCycle(state) || state.busy
        return false
    if state.halted
        return ClearHaltedPhase(state)
    if state.HasOwnProp("restartPending") && state.restartPending {
        ResetCommandPhase(state)
        return true
    }
    return ReconcileMouse(state)
}

ClearHaltedPhase(state) {
    if !OwnsCycle(state) || !state.halted || state.busy
        return false
    changed := ResetCommandPhase(state) || state.mousePaused || state.mouseReset || state.mouseUnsafe
    state.mousePaused := false
    state.mouseReset := false
    state.mouseUnsafe := false
    return changed
}

HaltCycle(state, reason) {
    global stepOwner
    if !OwnsCycle(state)
        return
    if IsObject(stepOwner) && stepOwner == state
        stepOwner := 0
    state.halted := true
    state.haltReason := reason
    state.paused := true
    CancelClickPress(state)
    ClearHaltedPhase(state)
    ShowStep(state)
}

MouseButtonsDown() {
    return GetKeyState("LButton", "P") || GetKeyState("RButton", "P")
}

PauseForMouse(state) {
    global stepOwner
    if !OwnsCycle(state)
        return
    if IsObject(stepOwner) && stepOwner == state
        stepOwner := 0
    state.mousePaused := true
    if state.purge
        ResetNativePurgeReview(state)
    CancelClickPress(state)
    state.paused := true
    ; An input callback may still need its original step/kind to count a
    ; final Enter already injected. Reconcile only after that callback ends.
    if state.busy || state.step > 1 || state.copied != "" || state.recoverFocus
        state.mouseReset := true
}

InterruptForMouse(*) {
    state := ActiveCycle()
    if !IsObject(state) || !IsCurrent(state)
        return
    PauseForMouse(state)
    ShowStep(state)
}

InterruptForAction(*) {
    state := ActiveCycle()
    if !IsObject(state) || !IsCurrent(state) || state.halted
        return
    if state.step != 1 || state.busy || state.recoverFocus {
        ; The native key passes through. The hook ignores this helper's own SendEvent.
        HaltCycle(state, "Recruit next was pressed separately during a helper cycle.")
    }
}

ReconcileMouse(state) {
    if !OwnsCycle(state)
        return false
    if state.halted
        return ClearHaltedPhase(state)
    if IsOwnedClickHold(state)
        return false
    if MouseButtonsDown() {
        if IsCurrent(state)
            PauseForMouse(state)
        return false
    }
    if state.busy || !state.mousePaused
        return false
    if state.mouseReset {
        ; Ordinary mouse input abandons this command. Releasing a mouse
        ; button sends nothing; a new physical step must prepare fresh input.
        ResetCommandPhase(state)
    }
    state.mousePaused := false
    state.paused := false
    state.mouseReset := false
    state.mouseUnsafe := false
    return true
}

RearmCycle(state) {
    if !OwnsCycle(state) || !state.halted || state.busy || !IsCurrent(state)
        return false
    ClearHaltedPhase(state)
    state.halted := false
    state.haltReason := ""
    state.paused := false
    state.lastStepAt := A_TickCount
    ShowStep(state)
    return true
}

PurgeStep(*) => ToggleInputMode(true)

ToggleCycle(*) => ToggleInputMode(false)

ToggleInputMode(purge) {
    global cycles, stepOwner, stepHeld, settings
    static arming := false
    if arming
        return
    hwnd := WinActive("A")
    if !IsForeverWindow(hwnd)
        return
    armKey := settings.stepKey
    arming := true
    try {
        stepOwner := 0
        CancelClickPress()
        stepHeld := GetKeyState(armKey, "P")
        if cycles.Has(hwnd) {
            previous := cycles[hwnd]
            wasTracked := IsTrackedWindow(previous)
            if wasTracked && previous.purge != purge {
                Disarm(previous, "Previous mode disarmed. Close any unfinished WoW input, then press " ArmLabel(purge) " again.")
                return
            }
            if wasTracked && previous.halted {
                RearmCycle(previous)
                return
            }
            Disarm(previous)
            if wasTracked
                return
        }
        state := {
            window: hwnd, pid: WinGetPID("ahk_id " hwnd), step: 1, purge: purge,
            busy: false, copied: "", commandKind: "", copySequence: 0, verifiedCommand: "",
            paused: false, recoverFocus: false, waitingStatus: false,
            nativePurgeStage: 0, nativePurgeTarget: 0, nativePurgeRequested: false, nativePurgeSignalSeen: false,
            purgeNotice: false, purgeNoticeTarget: 0,
            announcementCopy: "", announcementId: "", announcementReadAt: 0,
            announcementUsed: Map(), announcementOrder: [],
            mousePaused: false, mouseReset: false, mouseUnsafe: false,
            halted: false, haltReason: "",
            inviteAttempts: 0, lastStepAt: A_TickCount, readyAt: 0, restartPending: false, sendingStep: 0, foreground: true
        }
        cycles[hwnd] := state
        SetTimer(WatchFocus, 75)
        ShowStep(state)
    } catch as problem {
        if cycles.Has(hwnd)
            Disarm(cycles[hwnd])
        throw problem
    } finally {
        try {
            ; Keep this callback alive until the full physical chord is up.
            ; MaxThreadsPerHotkey and the guard reject held-key repeats and
            ; fast next-step taps while Control or Alt is still held, including
            ; after a Setup change creates a new hotkey variant.
            KeyWait(armKey)
            KeyWait("Control")
            KeyWait("Alt")
            if purge
                KeyWait("Shift")
        } catch as problem {
            if cycles.Has(hwnd)
                Disarm(cycles[hwnd])
            throw problem
        } finally {
            arming := false
        }
    }
}

WatchFocus() {
    global cycles, stepOwner, stepHeld, settings
    if !IsObject(stepOwner) && !GetKeyState(settings.stepKey, "P")
        stepHeld := false
    ReconcileClickPress()
    closed := []
    for hwnd, state in cycles {
        if !IsTrackedWindow(state) {
            closed.Push(state)
        } else {
            phaseChanged := ReconcileCycle(state)
            active := WinActive("ahk_id " hwnd)
            returned := active && (!state.HasOwnProp("foreground") || !state.foreground)
            state.foreground := !!active
            if !active
                PauseCycle(state)
            else if state.halted {
                if !state.busy && (returned || phaseChanged || NeedsClickPanel(state))
                    ShowStep(state)
            } else if state.paused && !state.busy && !state.mousePaused && !MouseButtonsDown() && !GetKeyState("Alt", "P") {
                state.paused := false
                ShowStep(state)
            } else if phaseChanged && !state.busy && !state.paused {
                ShowStep(state)
            }
        }
    }
    for _, state in closed
        Disarm(state)
    if !InArmedWindow() {
        HideClickPanel()
        ToolTip()
    }
}

PauseCycle(state) {
    global stepOwner
    if !OwnsCycle(state)
        return
    if IsObject(stepOwner) && stepOwner == state
        stepOwner := 0
    CancelClickPress(state)
    if state.purge
        ResetNativePurgeReview(state)
    if !state.halted && (state.step > 1 || state.recoverFocus) {
        sendingChat := state.HasOwnProp("sendingStep") && state.sendingStep >= 4
        finalSent := state.HasOwnProp("sendingStep") && state.sendingStep == 6
        if state.purgeNotice && !finalSent {
            HaltCycle(state, "WoW lost focus while reviewing the guild notice.")
            return
        }
        if (state.step >= 5 || sendingChat) && !finalSent {
            HaltCycle(state, "WoW lost focus while chat input could be open.")
            return
        }
        if state.busy
            state.restartPending := true
        else
            ResetCommandPhase(state)
    }
    if !state.paused {
        state.paused := true
        if !InArmedWindow()
            ToolTip()
    }
}

IgnoreStep(*) {
    global stepOwner, stepHeld
    stepOwner := 0
    stepHeld := true
}

Disarm(state, reason := "") {
    global cycles, stepOwner
    if !OwnsCycle(state)
        return
    if IsObject(stepOwner) && stepOwner == state
        stepOwner := 0
    CancelClickPress(state)
    cycles.Delete(state.window)
    if !HasCycles()
        SetTimer(WatchFocus, 0)
    if !InArmedWindow() {
        HideClickPanel()
        ToolTip(reason)
        if reason != ""
            SetTimer(HideIdleTip, -3500)
    }
}

HideIdleTip() {
    if !InArmedWindow()
        ToolTip()
}

MarkStepDown(*) {
    global stepOwner, stepHeld
    if stepHeld
        return
    stepHeld := true
    state := ActiveCycle()
    if !IsObject(state) || !IsCurrent(state) || state.busy
        return
    ReconcileCycle(state)
    if state.halted {
        ShowStep(state)
        return
    }
    if state.mousePaused || MouseButtonsDown() {
        ShowStep(state)
        return
    }
    state.paused := false
    stepOwner := state
}

ReleaseStep(*) {
    global stepOwner, stepHeld
    state := stepOwner
    stepOwner := 0
    stepHeld := false
    if !IsObject(state)
        return
    RunStep(state)
}

RunStep(state) {
    ReconcileCycle(state)
    if !CanSend(state) || HasModifiers() || state.busy
        return

    state.lastStepAt := A_TickCount
    state.busy := true
    try {
        if state.purge && !state.purgeNotice
            AdvanceNativePurge(state)
        else
            Advance(state)
    }
    catch {
        if OwnsCycle(state)
            HaltCycle(state, "Windows could not complete this input step.")
    } finally {
        state.busy := false
        ReconcileCycle(state)
    }
}

SendStepInput(state, keys) {
    if !CanSend(state)
        return false
    state.sendingStep := state.step
    try SendEvent(keys)
    finally state.sendingStep := 0
    state.readyAt := A_TickCount + 150
    if CanSend(state)
        return true
    if IsCurrent(state) && (state.mousePaused || MouseButtonsDown()) {
        PauseForMouse(state)
        ; The input was injected before the mouse interruption. Preserve
        ; its final-attempt accounting, then stop before advancing stages.
        return true
    }
    if OwnsCycle(state) {
        if state.step == 4 || state.step == 5 {
            HaltCycle(state, HasModifiers() ? "A modifier key interrupted chat input." : "WoW lost focus during chat input.")
        } else {
            state.restartPending := true
            state.paused := true
        }
    }
    ; The key was already injected. Retain final-attempt telemetry even if
    ; a callback retired this cycle; this never means an invite succeeded.
    return true
}

WaitForInput(state) {
    if !CanSend(state)
        return false
    if state.HasOwnProp("readyAt") && state.readyAt > A_TickCount
        Sleep(Min(150, state.readyAt - A_TickCount))
    return CanSend(state)
}

ResetNativePurgeReview(state) {
    state.nativePurgeStage := 0
    state.nativePurgeTarget := 0
}

WithNativePurgeDpi(action, args*) {
    ; WoW publishes coordinates in framebuffer pixels, including on high-DPI displays.
    previous := DllCall("User32\SetThreadDpiAwarenessContext", "Ptr", -4, "Ptr")
    if !previous
        return false
    try return action(args*)
    finally DllCall("User32\SetThreadDpiAwarenessContext", "Ptr", previous, "Ptr")
}

NativePurgeClientRect(hwnd) {
    rect := Buffer(16, 0)
    origin := Buffer(8, 0)
    if !DllCall("User32\GetClientRect", "Ptr", hwnd, "Ptr", rect, "Int")
        || !DllCall("User32\ClientToScreen", "Ptr", hwnd, "Ptr", origin, "Int")
        return false
    width := NumGet(rect, 8, "Int"), height := NumGet(rect, 12, "Int")
    if width < 128 || height < 3
        return false
    return {left: NumGet(origin, 0, "Int"), top: NumGet(origin, 4, "Int"), width: width, height: height}
}

NativePurgePointOwned(hwnd, x, y) {
    point := (x & 0xFFFFFFFF) | ((y & 0xFFFFFFFF) << 32)
    hit := DllCall("User32\WindowFromPoint", "Int64", point, "Ptr")
    return hit && DllCall("User32\GetAncestor", "Ptr", hit, "UInt", 2, "Ptr") == hwnd
}

SameNativePurgeClient(first, second) {
    return first.left == second.left && first.top == second.top
        && first.width == second.width && first.height == second.height
}

ReadNativePurgeScanline(x, y) {
    screen := DllCall("User32\GetDC", "Ptr", 0, "Ptr")
    if !screen
        return false
    dc := 0, bitmap := 0, previous := 0
    try {
        dc := DllCall("Gdi32\CreateCompatibleDC", "Ptr", screen, "Ptr")
        if !dc
            return false
        header := Buffer(40, 0)
        NumPut("UInt", 40, "Int", 128, "Int", -1, "UShort", 1, "UShort", 32, header)
        pixels := 0
        bitmap := DllCall("Gdi32\CreateDIBSection", "Ptr", dc, "Ptr", header, "UInt", 0,
            "Ptr*", &pixels, "Ptr", 0, "UInt", 0, "Ptr")
        if !bitmap || !pixels
            return false
        previous := DllCall("Gdi32\SelectObject", "Ptr", dc, "Ptr", bitmap, "Ptr")
        if !previous || previous == -1
            return false
        ; Read one frame atomically, so a heartbeat cannot split the scanline.
        if !DllCall("Gdi32\BitBlt", "Ptr", dc, "Int", 0, "Int", 0, "Int", 128, "Int", 1,
            "Ptr", screen, "Int", x, "Int", y, "UInt", 0x40CC0020, "Int")
            return false
        bytes := []
        Loop 16 {
            value := 0
            offset := (A_Index - 1) * 32
            Loop 8 {
                color := NumGet(pixels + offset + (A_Index - 1) * 4, "UInt") & 0xFFFFFF
                red := color >> 16, green := (color >> 8) & 255, blue := color & 255
                if red <= 28 && green <= 28 && blue <= 28
                    bit := 0
                else if red >= 227 && green >= 227 && blue >= 227
                    bit := 1
                else
                    return false
                value := (value << 1) | bit
            }
            bytes.Push(value)
        }
        return bytes
    } finally {
        if previous && previous != -1
            DllCall("Gdi32\SelectObject", "Ptr", dc, "Ptr", previous)
        if bitmap
            DllCall("Gdi32\DeleteObject", "Ptr", bitmap)
        if dc
            DllCall("Gdi32\DeleteDC", "Ptr", dc)
        DllCall("User32\ReleaseDC", "Ptr", 0, "Ptr", screen)
    }
}

DecodeNativePurgePacket(bytes) {
    if !IsObject(bytes) || bytes.Length != 16 || bytes[1] != 0xD4 || bytes[2] != 0xA7
        || bytes[3] != 0x2B || bytes[4] > 16
        return false
    checksum := 0
    Loop 15
        checksum := (checksum + bytes[A_Index]) & 255
    if checksum != bytes[16]
        return false
    ; Signature, state, heartbeat, target, client x/y, argument, checksum.
    target := (bytes[6] << 24) | (bytes[7] << 16) | (bytes[8] << 8) | bytes[9]
    packet := {phase: bytes[4], heartbeat: bytes[5], target: target,
        x: (bytes[10] << 8) | bytes[11], y: (bytes[12] << 8) | bytes[13],
        argument: (bytes[14] << 8) | bytes[15]}
    ; Both Remove and Yes require a fresh roster level of 1-59 from the patched addon.
    ; Old addons send 0 here. Never click through an unverified removal.
    if (packet.phase == 5 || packet.phase == 6)
        && (!packet.target || !packet.x || !packet.y || packet.argument < 0x6001 || packet.argument > 0x603B)
        return false
    if packet.phase >= 11 && packet.phase <= 15 {
        if packet.x || packet.y || packet.argument || (packet.phase == 11 ? packet.target != 0 : packet.target == 0)
            return false
    }
    if packet.phase == 16 && (!packet.target || !packet.x || !packet.y || !(packet.argument & 0x7FFF))
        return false
    return packet
}

SampleNativePurge(state) {
    if !CanSend(state)
        return false
    client := NativePurgeClientRect(state.window)
    if !IsObject(client) || !NativePurgePointOwned(state.window, client.left, client.top + 1)
        || !NativePurgePointOwned(state.window, client.left + 127, client.top + 1)
        return false
    packet := DecodeNativePurgePacket(ReadNativePurgeScanline(client.left, client.top + 1))
    if !IsObject(packet) || !CanSend(state)
        return false
    packet.client := client
    packet.captured := A_TickCount
    state.nativePurgeSignalSeen := true
    return packet
}

SameNativePurgeAction(first, second) {
    return first.phase == second.phase && first.target == second.target && first.x == second.x
        && first.y == second.y && first.argument == second.argument
        && SameNativePurgeClient(first.client, second.client)
}

ReadStableNativePurge(state, expected := false) {
    first := false
    deadline := A_TickCount + 340
    while CanSend(state) && A_TickCount < deadline {
        packet := WithNativePurgeDpi(SampleNativePurge, state)
        ; A gap or changed control during the final cursor check cancels Yes.
        if IsObject(expected) && (!IsObject(packet) || !SameNativePurgeAction(expected, packet))
            return false
        if state.nativePurgeStage == 5 && (!IsObject(packet) || packet.phase != 6
            || packet.target != state.nativePurgeTarget)
            ResetNativePurgeReview(state)
        if IsObject(packet) {
            if IsObject(first) && SameNativePurgeAction(first, packet) {
                if first.heartbeat != packet.heartbeat
                    return packet
            } else {
                first := packet
            }
        } else {
            first := false
        }
        Sleep(16)
    }
    return false
}

NativePurgeSubmissionKey(state, target) {
    return state.pid ":" state.window ":" target
}

SendNativePurgeControl(state, packet, submit := false) {
    global nativePurgeSubmitted
    if !CanSend(state) || A_TickCount - packet.captured > 120 || GetKeyState("MButton", "P")
        || GetKeyState("XButton1", "P") || GetKeyState("XButton2", "P")
        return false
    client := NativePurgeClientRect(state.window)
    if !IsObject(client) || !SameNativePurgeClient(packet.client, client)
        || packet.x >= client.width || packet.y >= client.height
        return false
    x := client.left + packet.x, y := client.top + packet.y
    if !NativePurgePointOwned(state.window, x, y) || !DllCall("User32\SetCursorPos", "Int", x, "Int", y, "Int")
        return false
    key := NativePurgeSubmissionKey(state, packet.target)
    reusedReview := !submit && (packet.phase == 4 || packet.phase == 5) && nativePurgeSubmitted.Has(key)
    if packet.phase == 4 || packet.phase == 5 || packet.phase == 16 || submit {
        ; Let WoW process the cursor move, then recheck the control before sending input.
        Sleep(65)
        settled := ReadStableNativePurge(state, submit ? packet : false)
        if !IsObject(settled) || !SameNativePurgeAction(packet, settled)
            return false
    }
    cursor := Buffer(8, 0)
    if !CanSend(state) || !DllCall("User32\GetCursorPos", "Ptr", cursor, "Int")
        || NumGet(cursor, 0, "Int") != x || NumGet(cursor, 4, "Int") != y
        || !NativePurgePointOwned(state.window, x, y)
        return false
    if submit {
        if nativePurgeSubmitted.Has(key)
            return false
        ; An uncertain click must never be replayed, even after disarming.
        nativePurgeSubmitted[key] := true
    }
    input := "{Click}"
    if packet.phase == 16
        input := packet.argument & 0x8000 ? "{WheelUp}" : "{WheelDown}"
    SendEvent(input)
    ; WoW never republishes phase 4 or 5 after that review exposes its Yes dialog.
    ; A verified pre-confirmation click can retire the lock from a previous review with this hash.
    if reusedReview
        nativePurgeSubmitted.Delete(key)
    state.readyAt := A_TickCount + 150
    return true
}

ScrollNativePurge(state, packet) {
    target := packet.target
    direction := packet.argument & 0x8000
    client := packet.client
    deadline := A_TickCount + 5000
    Loop 12 {
        if A_TickCount >= deadline
            break
        gap := packet.argument & 0x7FFF
        if !WithNativePurgeDpi(SendNativePurgeControl, state, packet) || !WaitForInput(state)
            return "Roster scrolling stopped because the WoW control could not be verified."
        packet := ReadStableNativePurge(state)
        if !IsObject(packet) || !SameNativePurgeClient(client, packet.client) || packet.target != target
            return "Roster scrolling stopped because WoW's roster signal changed."
        if packet.phase == 4
            return "The reviewed member is in view. A separate tap selects the row."
        if packet.phase != 16
            return "WoW's roster state changed. Tap for the next verified step."
        if (packet.argument & 0x8000) != direction || (packet.argument & 0x7FFF) >= gap
            return "The roster stopped moving toward the reviewed member. Check the roster before tapping again."
    }
    return "Roster scrolling paused. Tap to continue toward the reviewed member."
}

SortNativePurgeRoster(state, packet) {
    target := packet.target
    if !target || packet.phase != 10
        return "The native Zone header could not be verified."
    Loop 2 {
        if !WithNativePurgeDpi(SendNativePurgeControl, state, packet)
            return "Zone sorting paused because the native header could not be verified."
        if A_Index == 2 || !WaitForInput(state)
            break
        packet := ReadStableNativePurge(state)
        if !IsObject(packet) || packet.phase != 10 || packet.target != target
            break
    }
    return "Adjusted the native Zone sort. Tap for the next verified roster step."
}

SortNativePurgeAfterNavigation(state, target, message) {
    if !target || !WaitForInput(state)
        return message
    packet := ReadStableNativePurge(state)
    if IsObject(packet) && packet.phase == 10 && packet.target == target
        return SortNativePurgeRoster(state, packet)
    return message
}

AdvanceNativePurge(state) {
    global nativePurgeSubmitted
    if !WaitForInput(state) {
        ResetNativePurgeReview(state)
        return
    }
    packet := ReadStableNativePurge(state)
    ; Only an uninterrupted, named Yes may reuse the previous review.
    ; The submitted map survives every reset and prevents a second click.
    if !IsObject(packet) || packet.phase != 6 || !packet.target
        ResetNativePurgeReview(state)
    if !IsObject(packet) {
        if !state.nativePurgeRequested && !state.nativePurgeSignalSeen && CanSend(state) {
            state.nativePurgeRequested := true
            SendStepInput(state, "^+{F9}")
            ShowStep(state, "Requested the next queued member. Tap after WoW shows the purge controls.")
        } else {
            ShowStep(state, "Waiting for a fresh native roster signal. No click was sent.")
        }
        return
    }
    phase := packet.phase
    if phase == 11 {
        ResetNativePurgeReview(state)
        state.nativePurgeRequested := true
        if SendStepInput(state, "^+{F9}") && CanSend(state) {
            state.purgeNotice := true
            state.step := 2
            ShowStep(state, "Guild notice ready for review. The final tap posts it.")
        }
        return
    }
    if phase == 9 {
        ResetNativePurgeReview(state)
        state.nativePurgeRequested := true
        SendStepInput(state, "^+{F9}")
        ShowStep(state, "Requested the next queued member.")
        return
    }
    if phase == 7 || phase == 0 {
        ShowStep(state, phase == 7 ? "Waiting for WoW to confirm or unblock the reviewed member."
            : "No verified native roster action is ready.")
        return
    }
    if phase == 1 {
        ResetNativePurgeReview(state)
        if SendStepInput(state, "{j}")
            ShowStep(state, SortNativePurgeAfterNavigation(state, packet.target,
                "Opened Guild & Communities. Tap for the next verified control."))
        return
    }
    if phase == 10 {
        ResetNativePurgeReview(state)
        ShowStep(state, SortNativePurgeRoster(state, packet))
        return
    }
    if phase == 3 {
        ShowStep(state, "Update the WoW addon and reload to enable verified roster wheel scrolling.")
        return
    }
    if phase == 16 {
        ResetNativePurgeReview(state)
        ShowStep(state, ScrollNativePurge(state, packet))
        return
    }
    if phase == 2 || phase == 8 {
        ResetNativePurgeReview(state)
        if WithNativePurgeDpi(SendNativePurgeControl, state, packet) {
            message := phase == 2 ? "Selected the guild roster." : "Enabled the offline roster view."
            ShowStep(state, SortNativePurgeAfterNavigation(state, packet.target, message))
        } else {
            ShowStep(state, "The native roster control could not be verified. No click was sent.")
        }
        return
    }
    if !packet.target {
        ShowStep(state, "No fresh removal is available for this target. Check the WoW roster.")
        return
    }
    previousSubmission := nativePurgeSubmitted.Has(NativePurgeSubmissionKey(state, packet.target))
    if phase == 6 && previousSubmission {
        ResetNativePurgeReview(state)
        ShowStep(state, "Yes was already clicked for this review. Waiting for WoW to update the roster.")
        return
    }
    if state.nativePurgeTarget != packet.target
        ResetNativePurgeReview(state)
    if phase == 4 {
        if WithNativePurgeDpi(SendNativePurgeControl, state, packet) {
            state.nativePurgeTarget := packet.target
            state.nativePurgeStage := 4
            detail := ReadStableNativePurge(state)
            if IsObject(detail) && detail.phase == 5 && detail.target == packet.target
                ShowStep(state, "WoW opened the reviewed member. Check the name before the next tap.")
            else
                ShowStep(state, "WoW did not confirm the row selection. A fresh tap can review the current roster row.")
        } else {
            ShowStep(state, "The native roster row could not be verified. No click was sent.")
        }
    } else if phase == 5 {
        if WithNativePurgeDpi(SendNativePurgeControl, state, packet) {
            state.nativePurgeTarget := packet.target
            confirmation := ReadStableNativePurge(state)
            if IsObject(confirmation) && confirmation.phase == 6 && confirmation.target == packet.target {
                state.nativePurgeStage := 5
                ShowStep(state, "Verified WoW's named confirmation. Review it, then tap again for Yes.")
            } else {
                state.nativePurgeStage := 4
                ShowStep(state, "Remove clicked. Wait for WoW's named confirmation before the next tap.")
            }
        } else {
            ShowStep(state, "The native Remove control could not be verified. No click was sent.")
        }
    } else if phase == 6 {
        if state.nativePurgeStage != 5 {
            ; Changing focus retires the earlier review. A fresh, exact native
            ; popup can be reviewed again, with a separate tap required for Yes.
            state.nativePurgeTarget := packet.target
            state.nativePurgeStage := 5
            ShowStep(state, "Review this named confirmation in WoW. A separate tap clicks Yes.")
            return
        }
        ; Consume review before the OS boundary, including a failed verification.
        ResetNativePurgeReview(state)
        if WithNativePurgeDpi(SendNativePurgeControl, state, packet, true) {
            state.nativePurgeTarget := packet.target
            state.nativePurgeStage := 6
            ShowStep(state, "Clicked Yes once. Waiting for WoW's roster confirmation.")
        } else {
            ShowStep(state, "WoW's named Yes control could not be verified. No retry was sent.")
        }
    }
}

Advance(state) {
    global inviteMacroKey
    if Type(state.step) != "Integer" || state.step < 1 || state.step > 6 {
        HaltCycle(state, "The helper lost its place in the input sequence.")
        return
    }
    if state.purge && (!state.purgeNotice || state.step == 1) {
        HaltCycle(state, "The guild notice was not requested from the native purge queue.")
        return
    }
    if !WaitForInput(state)
        return
    if state.purgeNotice && !PurgeNoticeInputReady(state) {
        if CanSend(state)
            ShowStep(state, "Waiting for WoW to verify this guild notice step. No input was sent.")
        return
    }
    needsProof := !state.purge && (state.commandKind == "invite" || state.commandKind == "announcement")
    if needsProof && state.step >= 4 && (!state.HasOwnProp("verifiedCommand")
        || !(state.verifiedCommand == state.copied) || state.copied == "") {
        HaltCycle(state, "The reviewed command changed. No further input was sent.")
        return
    }
    if state.commandKind == "announcement" {
        native := "", expired := false, id := ""
        kind := state.HasOwnProp("announcementCopy") ? CommandKind(state.announcementCopy, &native, &expired, &id) : ""
        expired := expired || !state.HasOwnProp("announcementReadAt") || A_TickCount < state.announcementReadAt
            || A_TickCount - state.announcementReadAt > 120000
        used := state.HasOwnProp("announcementUsed") && state.announcementUsed.Has(id)
        if expired || used {
            if state.step >= 5
                HaltCycle(state, "The announcement expired or was already finished while chat input could be open.")
            else {
                ResetCommandPhase(state)
                ShowStep(state, "The announcement was retired. The next tap requests a fresh action; no cleanup key was sent.")
            }
            return
        }
        if kind != "announcement" || native != state.copied || !state.HasOwnProp("announcementId")
            || id != state.announcementId || (state.purgeNotice && !AllowedPurgeNotice(native)) {
            HaltCycle(state, "The owned announcement copy changed. No further input was sent.")
            return
        }
    }
    if state.recoverFocus && !state.waitingStatus {
        HaltCycle(state, "The current input focus could not be confirmed.")
        return
    }
    if state.recoverFocus {
        ; Only a fresh owned waiting marker authorizes this separate Escape.
        ; Unknown focus never uses Escape as an automatic recovery attempt.
        if !SendStepInput(state, "{Esc}")
            return
        ResetCommandPhase(state, true)
        ShowStep(state, "Escape sent. The next tap requests a fresh command.")
        return
    }

    switch state.step {
        case 1:
            if !SendStepInput(state, inviteMacroKey)
                return
        case 2:
            beforeCopy := ClipboardSequence()
            if !CanSend(state)
                return
            if !SendStepInput(state, "^c")
                return
            copyResult := ReadNewCommand(state, beforeCopy)
            if copyResult != "copied" {
                if !CanSend(state)
                    return
                switch copyResult {
                    case "timeout", "empty", "retired":
                        if state.purgeNotice {
                            HaltCycle(state, "No fresh owned guild notice could be copied.")
                            return
                        }
                        ResetCommandPhase(state)
                        ShowStep(state, copyResult == "retired"
                            ? "The announcement expired or was already finished. Tap again for a fresh action; nothing was pasted or sent."
                            : "No fresh copy yet. Tap again to request a fresh action. No command was pasted or sent.")
                    case "plain-announcement":
                        HaltCycle(state, state.purgeNotice ? "Copied text was not an owned guild notice."
                            : "Copied a plain chat command. For helper ads, start with Recruit next and skip Manual copy.")
                    case "invalid-announcement":
                        HaltCycle(state, "The announcement copy could not be read. Use the matching DandyRecruiter addon and start a fresh Recruit next step.")
                    case "invalid":
                        HaltCycle(state, state.purgeNotice ? "Copied text was not an approved purge notice."
                            : "Copied text was not an invite, scan, reload, owned announcement or waiting status.")
                    case "waiting":
                        if state.purgeNotice {
                            HaltCycle(state, "WoW no longer owns this guild notice. Close unfinished input before re-arming.")
                            return
                        }
                        ResetCommandPhase(state, true)
                        state.recoverFocus := true
                        state.waitingStatus := true
                        ShowStep(state, "The addon is waiting. Finish this input step with Escape, then retry when ready.")
                }
                return
            }
        case 3:
            if needsProof {
                if !VerifyCopiedCommand(state) {
                    if CanSend(state)
                        HaltCycle(state, "The Inviter could not verify this copy. Check the addon and start a fresh action.")
                    return
                }
                state.verifiedCommand := state.copied
            } else if state.purgeNotice || state.commandKind == "scan" || state.commandKind == "reload" {
                if !SendStepInput(state, "{Enter}")
                    return
            } else {
                HaltCycle(state, "The copy step has no verified command.")
                return
            }
        case 4, 6:
            inviteAttempt := state.step == 6 && state.commandKind == "invite"
            if state.step == 6 && state.commandKind == "announcement" {
                ; Retire before the OS boundary: an uncertain final key may
                ; never reuse this token, and is not proof that an ad sent.
                state.announcementUsed[state.announcementId] := true
                state.announcementOrder.Push(state.announcementId)
                if state.announcementOrder.Length > 500
                    state.announcementUsed.Delete(state.announcementOrder.RemoveAt(1))
            }
            if !SendStepInput(state, "{Enter}")
                return
            if inviteAttempt
                state.inviteAttempts += 1
        case 5:
            if !PasteCommand(state) {
                if CanSend(state)
                    HaltCycle(state, "The paste step could not be verified.")
                return
            }
    }
    if !CanSend(state)
        return
    finishedPurgeNotice := state.purgeNotice && state.step == 6
    state.step := state.step == 6 ? 1 : state.step + 1
    if state.step == 1 {
        ResetCommandPhase(state, true)
    }
    ShowStep(state, finishedPurgeNotice ? "Notice Enter sent. Tap again when the native roster is ready." : "")
}

ClipboardSequence() => DllCall("User32\GetClipboardSequenceNumber", "UInt")

ReadClipboardSnapshot() {
    sequence := ClipboardSequence()
    try text := A_Clipboard
    catch
        return false
    return sequence == ClipboardSequence() ? {sequence: sequence, text: text} : false
}

CommandKind(text, &nativeCommand := "", &expired := false, &announcementId := "") {
    nativeCommand := "", expired := false, announcementId := ""
    if InStr(text, "DandyRecruiter announcement ") == 1 {
        ; Explicit Unicode15 format ranges match the addon even when the
        ; installed AHK regular-expression tables use an older Unicode set.
        formatPattern := "[\p{Cc}\p{Cf}\p{Zl}\p{Zp}\x{AD}\x{600}-\x{605}\x{61C}\x{6DD}\x{70F}\x{890}-\x{891}\x{8E2}\x{180E}\x{200B}-\x{200F}\x{202A}-\x{202E}\x{2060}-\x{2064}\x{2066}-\x{206F}\x{FEFF}\x{FFF9}-\x{FFFB}\x{110BD}\x{110CD}\x{13430}-\x{1343F}\x{1BCA0}-\x{1BCA3}\x{1D173}-\x{1D17A}\x{E0001}\x{E0020}-\x{E007F}]"
        if StrPut(text, "UTF-8") - 1 > 384 || RegExMatch(text, formatPattern)
            return ""
        if !RegExMatch(text, '\ADandyRecruiter announcement v1:([1-9][0-9]{0,11}):([1-9][0-9]{0,11})\|(/([1-9][0-9]{0,9}|guild|say|yell) (.+))\z', &advert)
            return ""
        destination := advert[4], payload := advert[5]
        if RegExMatch(destination, "\A[0-9]+\z") && Integer(destination) > 2147483647
            return ""
        if StrPut(advert[3], "UTF-8") - 1 > 255 || StrPut(payload, "UTF-8") - 1 > 255
            || !RegExMatch(payload, "\S") || InStr(payload, "|") || RegExMatch(payload, "\A[\s\p{Zs}]*/")
            return ""
        try currentEpoch := DateDiff(A_NowUTC, "19700101000000", "Seconds")
        catch {
            expired := true
            return ""
        }
        if currentEpoch - Integer(advert[1]) > 120 || Integer(advert[1]) - currentEpoch > 30 {
            expired := true
            return ""
        }
        nativeCommand := advert[3]
        announcementId := advert[1] ":" advert[2]
        return "announcement"
    }
    if text == "/reload"
        return "reload"
    if StrLen(text) > 235 || RegExMatch(text, "[\x00-\x1F\x7F]")
        return ""
    if RegExMatch(text, "\A/ginvite [\p{L}][\p{L}\p{M}'’-]* [\p{L}][\p{L}\p{M}'’-]*\z")
        return "invite"
    if !RegExMatch(text, '\A/who ([1-9][0-9]{0,2})-([1-9][0-9]{0,2})(.*)\z', &scan)
        return ""
    if Integer(scan[1]) > Integer(scan[2]) || Integer(scan[2]) > 255
        return ""
    remaining := scan[3]
    seen := Map()
    while remaining != "" {
        if !RegExMatch(remaining, '\A ([\p{L}]+)-"([^"\r\n|/\\;]{1,100})"', &filter)
            return ""
        key := StrLower(filter[1])
        if seen.Has(key)
            return ""
        seen[key] := true
        remaining := SubStr(remaining, StrLen(filter[0]) + 1)
    }
    return "scan"
}

AllowedPurgeNotice(command) {
    ; CommandKind validates the entire bounded envelope. Only the exact guild
    ; destination and the command fingerprint shown by Purge can continue.
    return InStr(command, "/guild ", true) == 1 && StrLen(command) > 7
}

PurgeNoticeHash(command) {
    bytes := Buffer(StrPut(command, "UTF-8"))
    StrPut(command, bytes, bytes.Size, "UTF-8")
    first := 1, second := 0
    Loop bytes.Size - 1 {
        first := Mod(first + NumGet(bytes, A_Index - 1, "UChar"), 65521)
        second := Mod(second + first, 65521)
    }
    return (second << 16) | first
}

PurgeNoticeInputReady(state) {
    static expectedPhases := [12, 12, 13, 14, 15]
    packet := ReadStableNativePurge(state)
    if !IsObject(packet) || packet.phase != expectedPhases[state.step - 1] || !packet.target
        return false
    if state.step == 2 {
        state.purgeNoticeTarget := packet.target
        return true
    }
    return state.commandKind == "announcement" && AllowedPurgeNotice(state.copied)
        && packet.target == state.purgeNoticeTarget && packet.target == PurgeNoticeHash(state.copied)
}

ReadNewCommand(state, beforeCopy) {
    deadline := A_TickCount + 600
    while A_TickCount < deadline {
        if !CanSend(state)
            return "interrupted"
        snapshot := ReadClipboardSnapshot()
        if IsObject(snapshot) && snapshot.sequence != beforeCopy {
            text := snapshot.text
            if snapshot.sequence == ClipboardSequence() && CanSend(state) {
                if text == "DandyRecruiter is waiting."
                    return "waiting"
                if text == ""
                    return "empty"
                native := "", expired := false, id := ""
                kind := CommandKind(text, &native, &expired, &id)
                if expired
                    return "retired"
                if kind == "" {
                    if InStr(text, "DandyRecruiter announcement ") == 1
                        return "invalid-announcement"
                    if RegExMatch(text, "i)\A/(?:[1-9][0-9]{0,9}|g|guild|s|say|y|yell) ")
                        return "plain-announcement"
                    return "invalid"
                }
                if state.purgeNotice && (kind != "announcement" || !AllowedPurgeNotice(native)
                    || state.purgeNoticeTarget != PurgeNoticeHash(native))
                    return "invalid"
                if kind == "announcement" {
                    if !state.HasOwnProp("announcementUsed") {
                        state.announcementUsed := Map()
                        state.announcementOrder := []
                    }
                    if state.announcementUsed.Has(id)
                        return "retired"
                    state.announcementCopy := text
                    state.announcementId := id
                    state.announcementReadAt := A_TickCount
                }
                state.copied := native != "" ? native : text
                state.commandKind := kind
                state.copySequence := snapshot.sequence
                state.verifiedCommand := ""
                return "copied"
            }
        }
        Sleep(20)
    }
    return "timeout"
}

VerifyCopiedCommand(state) {
    ; The first Ctrl+C established the text and clipboard sequence. A fresh
    ; receipt from the same Inviter field must release it before chat can open.
    expected := state.commandKind == "announcement" ? state.announcementCopy : state.copied
    original := ReadClipboardSnapshot()
    if !IsObject(original) || !state.HasOwnProp("copySequence") || original.sequence != state.copySequence
        || !(original.text == expected) || !CanSend(state)
        return false
    saved := ClipboardAll()
    if ClipboardSequence() != original.sequence || !SendStepInput(state, "^+c") || !WaitForInput(state)
        return false
    proof := "DandyRecruiter copy verified v1|" expected
    ; Some clients also copy on the shifted chord. Only the subsequent
    ; unshifted Ctrl+C may finish the owned field and return its receipt.
    before := ReadClipboardSnapshot()
    if !IsObject(before) || (!(before.text == expected) && !(before.text == proof))
        || before.sequence != ClipboardSequence() || !SendStepInput(state, "^c")
        return false
    deadline := A_TickCount + 600
    while CanSend(state) && A_TickCount < deadline {
        answer := ReadClipboardSnapshot()
        if IsObject(answer) && answer.sequence != before.sequence {
            if !(answer.text == proof) || ClipboardSequence() != answer.sequence || !CanSend(state)
                return false
            A_Clipboard := saved
            return true
        }
        Sleep(20)
    }
    return false
}

PasteCommand(state) {
    kind := CommandKind(state.copied)
    if state.commandKind == "announcement" {
        native := "", expired := false, id := ""
        ownedKind := state.HasOwnProp("announcementCopy") ? CommandKind(state.announcementCopy, &native, &expired, &id) : ""
        if ownedKind != "announcement" || expired || native != state.copied || !state.HasOwnProp("announcementId")
            || id != state.announcementId || !state.HasOwnProp("announcementUsed") || state.announcementUsed.Has(id)
            || (state.purgeNotice && !AllowedPurgeNotice(native))
            return false
        kind := "announcement"
    }
    if kind == "" || !(kind == state.commandKind)
        return false
    snapshot := ReadClipboardSnapshot()
    if !IsObject(snapshot)
        return false
    beforePaste := snapshot.sequence
    if snapshot.text == state.copied && beforePaste == ClipboardSequence()
        return SendStepInput(state, "^v")

    savedClipboard := ClipboardAll()
    if !CanSend(state) || beforePaste != ClipboardSequence()
        return false
    A_Clipboard := state.copied
    inviteSequence := ClipboardSequence()
    try {
        return inviteSequence == ClipboardSequence() && SendStepInput(state, "^v")
    } finally {
        ; Give WoW time to read the paste before restoring the user's clipboard.
        Sleep(150)
        current := ReadClipboardSnapshot()
        if IsObject(current) && current.sequence == inviteSequence && current.text == state.copied
            && inviteSequence == ClipboardSequence()
            A_Clipboard := savedClipboard
    }
}

ShowStep(state, note := "") {
    global settings
    if !IsCurrent(state)
        return
    if state.halted {
        PresentStep(state, "STOPPED: " state.haltReason "`nClose unfinished WoW chat/copy input yourself.`nRe-arm with " ArmLabel(state.purge) " or the helper button.`nInvite attempts: " state.inviteAttempts)
        return
    }
    if state.mousePaused || (MouseButtonsDown() && !IsOwnedClickHold(state)) {
        PresentStep(state, "Release the held mouse buttons before tapping " settings.stepKey ".`nAn unfinished cycle restarts at Recruit next after release; no cleanup keys are sent.`nClose unfinished native input before starting again.`nInvite attempts: " state.inviteAttempts "`nEsc disarms")
        return
    }
    if !CanSend(state)
        return
    if state.purge {
        text := "Guild Purge | " settings.stepKey "`n" ClickPanelLabel(state)
        if state.purgeNotice && state.step == 6
            text .= "`nCheck the notice in WoW before pressing Step."
        if note != ""
            text .= "`n" note
        PresentStep(state, text "`nEsc disarms")
        return
    }
    if state.recoverFocus {
        heading := state.waitingStatus ? "DandyRecruiter is waiting. Check the Inviter for the reason and countdown." : "No fresh command copied."
        action := state.waitingStatus
            ? "Tap " settings.stepKey " to finish the waiting step (Escape)."
            : "Recovery: tap " settings.stepKey " for Escape."
        PresentStep(state, heading "`n" action "`nThen tap again for Recruit next (" settings.actionKey ").`nInvite attempts: " state.inviteAttempts "`nEsc disarms")
        return
    }
    labels := [
        "Recruit next, scan or due announcement (" settings.actionKey ")",
        "Copy the highlighted invite, scan, reload or owned announcement",
        "Finish copying (panel stays open)",
        "Open WoW chat",
        "Paste the copied command",
        "Check the chat line, then send the reviewed command"
    ]
    if IsRecruitGuildDraft(state) {
        labels[3] := "Finish copying the guild message"
        labels[4] := "Open chat for the guild message"
        labels[5] := "Paste the /guild line"
        labels[6] := "Check the guild message before sending"
        note := "Guild chat only. A welcome uses one recruit cycle.`n" note
    }
    if note != ""
        note .= "`n"
    PresentStep(state, settings.stepKey " " state.step "/6  " labels[state.step] "`nInvite attempts: " state.inviteAttempts "`n" note "Esc disarms")
}
