' Cognimemory - runs a command with no console window at all.
' Usage: wscript.exe run_hidden.vbs "C:\path\to\script.bat"
Option Explicit
Dim sh, cmd, i
If WScript.Arguments.Count = 0 Then WScript.Quit 1
Set sh = CreateObject("WScript.Shell")
cmd = ""
For i = 0 To WScript.Arguments.Count - 1
  If i > 0 Then cmd = cmd & " "
  cmd = cmd & """" & WScript.Arguments(i) & """"
Next
' Mark the child so scripts know they are already running hidden.
sh.Environment("PROCESS")("CM_HIDDEN") = "1"
sh.Run "cmd.exe /c " & cmd, 0, False
