; MTG Card Scanner Setup: one small .exe that installs the app from GitHub.
; Build with installer/build_installer.sh (needs NSIS: makensis), which passes SRC and OUTFILE.
;
; What it does on the user's PC (no administrator rights needed, no scripts):
;   - downloads the ready-made program from the newest GitHub release with Windows' own curl.exe,
;     and checks its SHA-256 fingerprint (published next to it) with Windows' own certutil.exe
;   - closes the app if it's running, puts the program in place, and adds Desktop and Start menu
;     shortcuts, an uninstaller in Windows' "Installed apps", and offers to start the app
;   - the app itself then removes any other copies of the app and their shortcuts the first time
;     it starts (see mtg_scanner/copies.py; your collection is never touched)
;
; Options (for testing): /BASEURL=<where to download from>, and NSIS's own /S (silent) and /D=<folder>.

Unicode true
Target amd64-unicode
SetCompressor /SOLID lzma

!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!include "FileFunc.nsh"
!include "StrFunc.nsh"
${StrLoc}

!define APP "MTG Card Scanner"
!define ASSET "MTG-Card-Scanner.exe"
!define DEFAULT_BASEURL "https://github.com/peterdc201/mtg-scanner/releases/latest/download"
!define UNINST_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\MTGCardScanner"
!ifndef SRC
  !error "Pass -DSRC=<folder with the app's files>"
!endif
!ifndef OUTFILE
  !define OUTFILE "MTG Card Scanner Setup.exe"
!endif
!ifndef VERSION
  !define VERSION "1.0"
!endif

Name "${APP}"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\${APP}"
InstallDirRegKey HKCU "Software\${APP}" "InstallDir"
RequestExecutionLevel user
ShowInstDetails show
ShowUninstDetails show
BrandingText "${APP}"

VIProductVersion "1.0.0.0"
VIAddVersionKey "ProductName" "${APP}"
VIAddVersionKey "CompanyName" "${APP} (open source, github.com/peterdc201/mtg-scanner)"
VIAddVersionKey "FileDescription" "${APP} Setup"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "Copyright (C) 2026 peterdc201. Free software under the GNU GPL v3."

!define MUI_ICON "${SRC}\assets\icon.ico"
!define MUI_UNICON "${SRC}\assets\icon.ico"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TEXT "This installs ${APP} on this PC.$\r$\n$\r$\nSetup downloads the newest ready-made version of the app from GitHub, about 100 MB, and checks it before installing it. It needs an internet connection.$\r$\n$\r$\nYour card collection is kept separately, so installing again or uninstalling never deletes it."
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Start ${APP}"
!define MUI_FINISHPAGE_RUN_FUNCTION StartApp

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Var BaseUrl

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "${APP} needs 64-bit Windows 10 or 11." /SD IDOK
    Abort
  ${EndIf}
  StrCpy $BaseUrl "${DEFAULT_BASEURL}"
  ; /BASEURL=<address>: everything up to the next space (NSIS's GetOptions would stop at the first "/")
  ${GetParameters} $R0
  ${StrLoc} $R1 "$R0" "/BASEURL=" ">"
  ${If} $R1 != ""
    IntOp $R1 $R1 + 9
    StrCpy $R2 $R0 "" $R1
    ${StrLoc} $R3 "$R2" " " ">"
    ${If} $R3 != ""
      StrCpy $R2 $R2 $R3
    ${EndIf}
    StrCpy $BaseUrl $R2
  ${EndIf}
FunctionEnd

; Stops Setup with a message. Usage: Push "<reason>" / Call Fail
Function Fail
  Pop $R9
  DetailPrint "Setup couldn't finish: $R9"
  MessageBox MB_ICONSTOP "Setup couldn't finish:$\r$\n$\r$\n$R9" /SD IDOK
  RMDir /r "$INSTDIR\download"
  Abort "Setup couldn't finish."
FunctionEnd

; Downloads $BaseUrl/<name> to <file>. Usage: Push "<name>" / Push "<file>" / Call Download
Function Download
  Pop $R1   ; file
  Pop $R0   ; name
  nsExec::ExecToLog '"$SYSDIR\curl.exe" --location --fail --silent --show-error --retry 2 --output "$R1" "$BaseUrl/$R0"'
  Pop $R2
  ${If} $R2 != "0"
    ${If} $R2 == "22"
      Push "GitHub has no ready-made version of the app to download right now (or it says too many downloads from this internet connection). Try again in a while."
    ${Else}
      Push "Couldn't download the app from GitHub (curl.exe stopped with code $R2). Check the internet connection and run Setup again."
    ${EndIf}
    Call Fail
  ${EndIf}
FunctionEnd

; ------------------------------------------------------------------------ install
Section "Install"
  ${IfNot} ${FileExists} "$SYSDIR\curl.exe"
    Push "This version of Windows is too old: Setup needs Windows 10 (April 2018 update or newer) or Windows 11."
    Call Fail
  ${EndIf}

  SetOutPath "$INSTDIR"
  File "${SRC}\assets\icon.ico"
  RMDir /r "$INSTDIR\download"
  CreateDirectory "$INSTDIR\download"

  DetailPrint "Downloading the app from GitHub. This takes a minute or two..."
  DetailPrint "From: $BaseUrl"
  Push "${ASSET}"
  Push "$INSTDIR\download\${ASSET}"
  Call Download
  Push "${ASSET}.sha256"
  Push "$INSTDIR\download\${ASSET}.sha256"
  Call Download

  ; ---- check it: a Windows program, with the fingerprint GitHub published next to it
  DetailPrint "Checking the download..."
  ClearErrors
  FileOpen $0 "$INSTDIR\download\${ASSET}" r
  FileReadByte $0 $1
  FileReadByte $0 $2
  FileClose $0
  ${If} ${Errors}
  ${OrIf} $1 != "77"
  ${OrIf} $2 != "90"
    Push "The download isn't a Windows program. Run Setup again in a while."
    Call Fail
  ${EndIf}
  ClearErrors
  FileOpen $0 "$INSTDIR\download\${ASSET}.sha256" r
  FileRead $0 $3 64
  FileClose $0
  StrLen $4 $3
  ${If} ${Errors}
  ${OrIf} $4 != "64"
    Push "The download's fingerprint is missing. Run Setup again in a while."
    Call Fail
  ${EndIf}
  nsExec::ExecToStack '"$SYSDIR\certutil.exe" -hashfile "$INSTDIR\download\${ASSET}" SHA256'
  Pop $5   ; exit code
  Pop $6   ; what it printed, with the fingerprint on its second line
  ${StrLoc} $7 "$6" "$3" ">"
  ${If} $5 != "0"
  ${OrIf} $7 == ""
    DetailPrint "Expected fingerprint: $3"
    DetailPrint "certutil: $6"
    Push "The download doesn't match its fingerprint, so it wasn't installed. Run Setup again; if it keeps happening, the download is being changed on the way."
    Call Fail
  ${EndIf}
  DetailPrint "Fingerprint OK: $3"

  ; ---- close the app if it's running, and put the new program in place
  DetailPrint "Closing ${APP} if it's running..."
  nsExec::Exec '"$SYSDIR\taskkill.exe" /IM "${APP}.exe"'
  Pop $0
  ${If} $0 == "0"
    Sleep 3000
    nsExec::Exec '"$SYSDIR\taskkill.exe" /F /IM "${APP}.exe"'
    Pop $0
    Sleep 1000
  ${EndIf}
  Delete "$INSTDIR\${APP}.old.exe"
  ${If} ${FileExists} "$INSTDIR\${APP}.exe"
    Rename "$INSTDIR\${APP}.exe" "$INSTDIR\${APP}.old.exe"
  ${EndIf}
  ClearErrors
  Rename "$INSTDIR\download\${ASSET}" "$INSTDIR\${APP}.exe"
  ${If} ${Errors}
    Push "Couldn't put the program in $INSTDIR (is it open in another window?). Close ${APP} and run Setup again."
    Call Fail
  ${EndIf}
  Delete "$INSTDIR\${APP}.old.exe"
  RMDir /r "$INSTDIR\download"

  ; ---- leftovers of older versions of Setup (which could set the app up from its code)
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\env"
  Delete "$INSTDIR\install.ps1"
  Delete "$INSTDIR\tidy_copies.ps1"
  Delete "$INSTDIR\install-log.txt"
  Delete "$INSTDIR\install-error.txt"
  Delete "$PROFILE\.mtg_scanner\github_key.dat"   ; (saved when the repository was private)

  SetOutPath "$INSTDIR"
  CreateShortcut "$DESKTOP\${APP}.lnk" "$INSTDIR\${APP}.exe" "" "$INSTDIR\${APP}.exe" 0
  CreateShortcut "$SMPROGRAMS\${APP}.lnk" "$INSTDIR\${APP}.exe" "" "$INSTDIR\${APP}.exe" 0

  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "Software\${APP}" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayName" "${APP}"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayIcon" "$INSTDIR\${APP}.exe"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINST_KEY}" "Publisher" "${APP} (open source)"
  WriteRegStr HKCU "${UNINST_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINST_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoRepair" 1
  DetailPrint "Installed in $INSTDIR"
SectionEnd

Function StartApp
  SetOutPath "$INSTDIR"
  Exec '"$INSTDIR\${APP}.exe"'
FunctionEnd

Section "Uninstall"
  nsExec::Exec '"$SYSDIR\taskkill.exe" /IM "${APP}.exe"'
  Pop $0
  ${If} $0 == "0"
    Sleep 3000
  ${EndIf}
  Delete "$DESKTOP\${APP}.lnk"
  Delete "$SMPROGRAMS\${APP}.lnk"
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\env"
  RMDir /r "$INSTDIR\download"
  Delete "$INSTDIR\install.ps1"
  Delete "$INSTDIR\tidy_copies.ps1"
  Delete "$INSTDIR\install-log.txt"
  Delete "$INSTDIR\install-error.txt"
  Delete "$INSTDIR\icon.ico"
  Delete "$INSTDIR\${APP}.exe"
  Delete "$INSTDIR\${APP}.old.exe"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "${UNINST_KEY}"
  DeleteRegKey HKCU "Software\${APP}"
  MessageBox MB_ICONINFORMATION "${APP} was removed.$\r$\n$\r$\nYour collection, decks and settings are still in the .mtg_scanner folder in your user folder, in case you install again." /SD IDOK
SectionEnd
