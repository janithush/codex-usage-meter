' Starts the Codex meter daemon with no console window.
' Edit ARGS if you need --codex "C:\path\codex.exe" or --wsl.
Set WshShell = CreateObject("WScript.Shell")
Set FSO = CreateObject("Scripting.FileSystemObject")
scriptDir = FSO.GetParentFolderName(WScript.ScriptFullName)
ARGS = ""
WshShell.CurrentDirectory = scriptDir
WshShell.Run "pythonw.exe """ & scriptDir & "\codex_meter.py"" " & ARGS, 0, False
