' AshFlyer: starts everything in the BACKGROUND (no Command Prompt window) when Windows starts,
' and KEEPS it running: if AshFlyer stops for any reason it is started again after 15 seconds.
' Windows Startup folder has a shortcut to this file (Install_AutoStart.bat adds it, Remove_AutoStart.bat removes it).
' Messages go to  backend\data\ashflyer.log  (the run before that: ashflyer.prev.log).
' Stop AshFlyer: double-click Stop_AshFlyer.bat (it also stops this keep-running loop).
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

' Only one copy of this loop (double-click while it already runs -> nothing happens)
copies = 0
For Each p In GetObject("winmgmts:\\.\root\cimv2").ExecQuery( _
    "SELECT CommandLine FROM Win32_Process WHERE Name='wscript.exe' OR Name='cscript.exe'")
  If Not IsNull(p.CommandLine) Then
    If InStr(1, p.CommandLine, "AshFlyer_AutoStart.vbs", 1) > 0 Then copies = copies + 1
  End If
Next
If copies > 1 Then WScript.Quit

folder = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = folder
dataDir = folder & "\backend\data"
If Not fso.FolderExists(dataDir) Then fso.CreateFolder dataDir
logFile = dataDir & "\ashflyer.log"
stopFlag = dataDir & "\ashflyer.stop"
If fso.FileExists(stopFlag) Then fso.DeleteFile stopFlag, True

py = folder & "\.venv\Scripts\python.exe"
If Not fso.FileExists(py) Then py = "python"
cmd = "cmd /c chcp 65001 >nul & """ & py & """ """ & folder & "\backend\run_all.py"" > """ & logFile & """ 2>&1"
sh.Environment("PROCESS")("NO_COLOR") = "1"
sh.Environment("PROCESS")("PYTHONIOENCODING") = "utf-8"
sh.Environment("PROCESS")("BP_NO_BROWSER") = "1"   ' start silently: do not open the browser

Do
  If fso.FileExists(logFile) Then
    On Error Resume Next
    fso.CopyFile logFile, dataDir & "\ashflyer.prev.log", True   ' keep the last run's messages
    On Error GoTo 0
  End If
  sh.Run cmd, 0, True        ' 0 = hidden window, True = wait until AshFlyer stops
  If fso.FileExists(stopFlag) Then Exit Do   ' Stop_AshFlyer.bat was used -> stay stopped
  WScript.Sleep 15000        ' stopped by itself -> start again in 15 seconds
  If fso.FileExists(stopFlag) Then Exit Do
Loop
