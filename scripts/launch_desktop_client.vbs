Option Explicit

Dim shell, fso, scriptDir, root, clientDir, folder, file, clientPath, env

Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
root = fso.GetParentFolderName(scriptDir)
clientDir = root & "\dist\desktop-client\win-unpacked"
clientPath = ""

If fso.FolderExists(clientDir) Then
  Set folder = fso.GetFolder(clientDir)
  For Each file In folder.Files
    If LCase(fso.GetExtensionName(file.Name)) = "exe" Then
      If LCase(file.Name) <> "elevate.exe" Then
        clientPath = file.Path
        Exit For
      End If
    End If
  Next
End If

If clientPath = "" Then
  MsgBox "Desktop client executable not found. Please rebuild first.", vbExclamation, "Yunyu Shortvideo Factory"
  WScript.Quit 1
End If

Set env = shell.Environment("PROCESS")
On Error Resume Next
env.Remove "ELECTRON_RUN_AS_NODE"
On Error GoTo 0

shell.CurrentDirectory = fso.GetParentFolderName(clientPath)
shell.Run """" & clientPath & """", 1, False
