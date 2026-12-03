' Starts the Codex meter daemon with no console window.
' After each write the daemon refreshes the Rainmeter skin itself (Rainmeter.exe
' is auto-detected; --no-refresh turns that off; the skin also reloads every 30 s).
' Edit ARGS if you need --codex "C:\path\codex.exe", --rainmeter "C:\path\Rainmeter.exe" or --wsl.
Set WshShell = CreateObject("WScript.Shell")
Set FSO = CreateObject("Scripting.FileSystemObject")
scriptDir = FSO.GetParentFolderName(WScript.ScriptFullName)
ARGS = ""
WshShell.CurrentDirectory = scriptDir
WshShell.Run "pythonw.exe """ & scriptDir & "\codex_meter.py"" " & ARGS, 0, False
