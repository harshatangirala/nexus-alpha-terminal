' Runs a PowerShell script with no console window (launcher for Windows Task Scheduler).
' Usage: wscript.exe run_hidden.vbs <script.ps1> [arguments...]
Set sh = CreateObject("WScript.Shell")
args = ""
For i = 1 To WScript.Arguments.Count - 1
  args = args & " " & WScript.Arguments(i)
Next
' Waits for the script and returns its exit code, so Task Scheduler's Last Run Result is meaningful.
WScript.Quit sh.Run("powershell.exe -NoProfile -ExecutionPolicy Bypass -File """ & WScript.Arguments(0) & """" & args, 0, True)
