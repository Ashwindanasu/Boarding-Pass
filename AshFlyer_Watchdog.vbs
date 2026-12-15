' AshFlyer watchdog: Windows Task Scheduler runs this every 5 minutes (task "AshFlyer Watchdog").
' If the keep-running loop (AshFlyer_AutoStart.vbs) is not running, it starts it again, so AshFlyer always runs while the PC is on.
' AshFlyer_AutoStart.vbs itself quits when it is already running, so this never starts a second copy.
' Stop_AshFlyer.bat leaves backend\data\ashflyer.stop -> this watchdog does nothing until you start AshFlyer again.
Set fso = CreateObject("Scripting.FileSystemObject")
folder = fso.GetParentFolderName(WScript.ScriptFullName)
If fso.FileExists(folder & "\backend\data\ashflyer.stop") Then WScript.Quit
CreateObject("WScript.Shell").Run "wscript.exe """ & folder & "\AshFlyer_AutoStart.vbs""", 0, False
