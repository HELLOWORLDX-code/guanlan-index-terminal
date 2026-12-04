Option Explicit
' GUI-only delivery entry. PowerShell remains hidden; only the app window is shown.
Dim fs, shell, root, scriptPath, powershellPath, command, result, message, productTitle
Function U(codes)
    Dim code, value
    value = ""
    For Each code In Split(codes, " ")
        value = value & ChrW(CLng(code))
    Next
    U = value
End Function
productTitle = U("35266 28572 25351 25968 20272 20540 32456 31471")
Set fs = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
root = fs.GetParentFolderName(WScript.ScriptFullName)
scriptPath = fs.BuildPath(root, "LaunchGuanlan.ps1")
powershellPath = fs.BuildPath(fs.GetSpecialFolder(0), "System32\WindowsPowerShell\v1.0\powershell.exe")
If Not fs.FileExists(scriptPath) Or Not fs.FileExists(powershellPath) Then
    MsgBox U("26412 26426 21551 21160 22120 32570 22833 65292 35831 20462 22797 23433 35013 12290"), 16, productTitle
    WScript.Quit 2
End If
command = """" & powershellPath & """ -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & scriptPath & """"
On Error Resume Next
result = shell.Run(command, 0, True)
If Err.Number <> 0 Then
    Err.Clear
    result = 36
End If
On Error GoTo 0
Select Case result
    Case 0
        WScript.Quit 0
    Case 31
        message = U("24403 21069 32 87 105 110 100 111 119 115 32 36134 25143 26410 23433 35013 35266 28572 24212 29992 21253 65292 35831 20462 22797 23433 35013 12290 21551 21160 22120 26410 23581 35797 23433 35013 25110 27880 20876 12290")
    Case 32
        message = U("26412 26426 24212 29992 36523 20221 25110 23433 35013 36335 24452 26410 36890 36807 26680 39564 65292 35831 20462 22797 23433 35013 12290")
    Case 33
        message = U("87 105 110 100 111 119 115 32 26410 33021 28608 27963 24050 23433 35013 30340 35266 28572 24212 29992 65292 35831 26816 26597 26412 26426 23433 35013 12290")
    Case 34
        message = U("49 53 32 31186 20869 26410 26816 27979 21040 21487 21709 24212 30340 35266 28572 31383 21475 65292 24212 29992 21487 33021 20173 22312 21551 21160 12290 26410 32456 27490 20219 20309 36827 31243 12290")
    Case 35
        message = U("21478 19968 27425 21551 21160 20173 22312 36827 34892 65292 35831 31245 20505 20877 35797 12290")
    Case Else
        message = U("26412 26426 21551 21160 22120 26410 33021 23436 25104 65292 35831 26816 26597 23433 35013 12290")
End Select
MsgBox message, 16, productTitle
WScript.Quit result
