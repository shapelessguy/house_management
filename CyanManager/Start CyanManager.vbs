' Start CyanManager in the tray, without a console window.
' Double-click it. Runs run.cmd next to this file (it sets up .venv on the first run).
Set fso = CreateObject("Scripting.FileSystemObject")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = dir
sh.Run """" & dir & "\run.cmd""", 0, False
