; MTG Card Scanner Setup: one small .exe that installs everything from GitHub.
; Build with installer/build_installer.sh (needs NSIS: makensis), which passes SRC and OUTFILE.
;
; What it does on the user's PC (no administrator rights needed):
;   - asks for the read-only GitHub key (the repository is private), or uses the one saved before
;   - runs install.ps1: downloads the newest app from GitHub into
;     %LOCALAPPDATA%\Programs\MTG Card Scanner\app, saves the key for the app's updater, finds
;     Python 3.12+ or installs Python 3.12 from python.org (signature-checked), makes a private Python
;     environment and downloads the app's parts into it
;   - adds Desktop and Start menu shortcuts, an uninstaller in Windows' "Installed apps",
;     and offers to start the app

Unicode true
Target amd64-unicode
SetCompressor /SOLID lzma

!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!include "nsDialogs.nsh"

!define APP "MTG Card Scanner"
!define NEW_KEY_URL "https://github.com/settings/personal-access-tokens/new"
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
VIAddVersionKey "FileDescription" "${APP} Setup"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" ""

!define MUI_ICON "${SRC}\assets\icon.ico"
!define MUI_UNICON "${SRC}\assets\icon.ico"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TEXT "This installs ${APP} on this PC.$\r$\n$\r$\nSetup downloads the newest ready-made version of the app from GitHub, about 100 MB, and checks it before installing it. It needs an internet connection.$\r$\n$\r$\nYour card collection is kept separately, so installing again or uninstalling never deletes it."
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Start ${APP}"
!define MUI_FINISHPAGE_RUN_FUNCTION StartApp

!insertmacro MUI_PAGE_WELCOME
Page custom KeyPage KeyPageLeave
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Var KeyBox
Var Key
Var HaveSavedKey

Function .onInit
  StrCpy $HaveSavedKey "0"
  IfFileExists "$PROFILE\.mtg_scanner\github_key.dat" 0 +2
    StrCpy $HaveSavedKey "1"
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "${APP} needs 64-bit Windows 10 or 11."
    Abort
  ${EndIf}
FunctionEnd

; ----------------------------------------------------------------- the GitHub key page
Function KeyPage
  !insertmacro MUI_HEADER_TEXT "GitHub key" "The app is downloaded from your private GitHub repository."
  nsDialogs::Create 1018
  Pop $0
  ${NSD_CreateLabel} 0 0 100% 52u "Paste your read-only GitHub key (it starts with github_pat_). To make one, click the link below, sign in to GitHub, choose Only select repositories > mtg-scanner, and under Repository permissions set Contents to Read-only. Setup saves it, encrypted, so the app can update itself too."
  Pop $0
  ${NSD_CreateLink} 0 56u 100% 12u "Make a key on GitHub"
  Pop $0
  ${NSD_OnClick} $0 OpenKeyPage
  ${NSD_CreatePassword} 0 74u 100% 13u ""
  Pop $KeyBox
  ${If} $HaveSavedKey == "1"
    ${NSD_CreateLabel} 0 92u 100% 24u "A key from an earlier install is saved on this PC. Leave the box empty to use it."
    Pop $0
  ${EndIf}
  nsDialogs::Show
FunctionEnd

Function OpenKeyPage
  ExecShell "open" "${NEW_KEY_URL}"
FunctionEnd

Function KeyPageLeave
  ${NSD_GetText} $KeyBox $Key
  ${If} $Key == ""
    ${If} $HaveSavedKey == "1"
      Return
    ${EndIf}
    MessageBox MB_ICONEXCLAMATION "Paste your GitHub key first."
    Abort
  ${EndIf}
  StrCpy $0 $Key 11
  StrCpy $1 $Key 4
  ${If} $0 != "github_pat_"
  ${AndIf} $1 != "ghp_"
    MessageBox MB_ICONEXCLAMATION "That doesn't look like a GitHub key. It should start with github_pat_ (or ghp_ for an older kind of key)."
    Abort
  ${EndIf}
FunctionEnd

; ------------------------------------------------------------------------ install
Section "Install"
  SetOutPath "$INSTDIR"
  File "${SRC}\installer\install.ps1"
  File "${SRC}\assets\icon.ico"

  ; the key goes to the script in a file in Setup's own temporary folder (removed when Setup closes),
  ; never on a command line
  InitPluginsDir
  FileOpen $2 "$PLUGINSDIR\key.txt" w
  FileWrite $2 $Key
  FileClose $2

  DetailPrint "Downloading the app from GitHub. This takes a minute or two..."
  nsExec::ExecToLog '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$INSTDIR\install.ps1" -InstallDir "$INSTDIR" -KeyFile "$PLUGINSDIR\key.txt"'
  Pop $0
  Delete "$PLUGINSDIR\key.txt"
  ${If} $0 != "0"
    StrCpy $1 "Something went wrong while setting up."
    ClearErrors
    FileOpen $2 "$INSTDIR\install-error.txt" r
    ${IfNot} ${Errors}
      FileRead $2 $1
      FileClose $2
    ${EndIf}
    MessageBox MB_ICONSTOP "Setup couldn't finish:$\r$\n$\r$\n$1$\r$\n$\r$\nEverything it did is in:$\r$\n$INSTDIR\install-log.txt"
    Abort "Setup couldn't finish."
  ${EndIf}

  ${If} ${FileExists} "$INSTDIR\${APP}.exe"
    ; the ready-made program GitHub built
    SetOutPath "$INSTDIR"
    CreateShortcut "$DESKTOP\${APP}.lnk" "$INSTDIR\${APP}.exe" "" "$INSTDIR\${APP}.exe" 0
    CreateShortcut "$SMPROGRAMS\${APP}.lnk" "$INSTDIR\${APP}.exe" "" "$INSTDIR\${APP}.exe" 0
  ${Else}
    ; set up from the code: start it with no console window, from its own folder
    SetOutPath "$INSTDIR\app"
    CreateShortcut "$DESKTOP\${APP}.lnk" "$INSTDIR\env\Scripts\pythonw.exe" '"$INSTDIR\app\run_scanner.py"' "$INSTDIR\icon.ico" 0
    CreateShortcut "$SMPROGRAMS\${APP}.lnk" "$INSTDIR\env\Scripts\pythonw.exe" '"$INSTDIR\app\run_scanner.py"' "$INSTDIR\icon.ico" 0
  ${EndIf}

  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "Software\${APP}" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayName" "${APP}"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayIcon" "$INSTDIR\icon.ico"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINST_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINST_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoRepair" 1
SectionEnd

Function StartApp
  ${If} ${FileExists} "$INSTDIR\${APP}.exe"
    SetOutPath "$INSTDIR"
    Exec '"$INSTDIR\${APP}.exe"'
  ${Else}
    SetOutPath "$INSTDIR\app"
    Exec '"$INSTDIR\env\Scripts\pythonw.exe" "$INSTDIR\app\run_scanner.py"'
  ${EndIf}
FunctionEnd

Section "Uninstall"
  Delete "$DESKTOP\${APP}.lnk"
  Delete "$SMPROGRAMS\${APP}.lnk"
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\env"
  Delete "$INSTDIR\install.ps1"
  Delete "$INSTDIR\install-log.txt"
  Delete "$INSTDIR\install-error.txt"
  Delete "$INSTDIR\icon.ico"
  Delete "$INSTDIR\${APP}.exe"
  Delete "$INSTDIR\${APP}.old.exe"
  RMDir /r "$INSTDIR\download"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "${UNINST_KEY}"
  DeleteRegKey HKCU "Software\${APP}"
  MessageBox MB_ICONINFORMATION "${APP} was removed.$\r$\n$\r$\nYour collection, decks and settings are still in the .mtg_scanner folder in your user folder, in case you install again. Python itself was left installed."
SectionEnd
