Unicode true
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!include "WinVer.nsh"

!ifndef APP_DIR
  !error "APP_DIR must point to the PyInstaller onedir output."
!endif
!ifndef OUTPUT_FILE
  !error "OUTPUT_FILE must be supplied."
!endif
!ifndef APP_VERSION
  !define APP_VERSION "2.0.0"
!endif
!define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\StreamSoundboard"
Name "StreamSoundboard"
OutFile "${OUTPUT_FILE}"
Icon "..\assets\StreamSoundboard.ico"
UninstallIcon "..\assets\StreamSoundboard.ico"
InstallDir "$PROGRAMFILES64\StreamSoundboard"
RequestExecutionLevel admin
SetCompressor /SOLID lzma
ShowInstDetails show
ShowUninstDetails show
VIProductVersion "2.0.0.1"
VIAddVersionKey /LANG=1041 "ProductName" "StreamSoundboard"
VIAddVersionKey /LANG=1041 "FileDescription" "StreamSoundboard Setup (preview)"
VIAddVersionKey /LANG=1041 "FileVersion" "2.0.0.1"
VIAddVersionKey /LANG=1041 "LegalCopyright" "Voice Actor Laboratory contributors"

!define MUI_ABORTWARNING
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "third-party-notice.txt"
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Japanese"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "この試作版は Windows x64 専用です。" /SD IDOK
    Abort
  ${EndIf}
  ${IfNot} ${AtLeastWin10}
    MessageBox MB_ICONSTOP "Windows 10 以降が必要です。" /SD IDOK
    Abort
  ${EndIf}
  SetRegView 64
  SetShellVarContext all
  ; Fixed per-machine destination, never honor a caller-provided /D path.
  StrCpy $INSTDIR "$PROGRAMFILES64\StreamSoundboard"
  Call CheckNotRunning
FunctionEnd

Function CheckNotRunning
  nsExec::ExecToStack '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -Command "if (Get-Process -Name StreamSoundboard -ErrorAction SilentlyContinue) { exit 10 }; exit 0"'
  Pop $0
  Pop $1
  ${If} $0 != "0"
    MessageBox MB_ICONSTOP "StreamSoundboardを終了してから再実行してください。" /SD IDOK
    Abort
  ${EndIf}
FunctionEnd

Section "StreamSoundboard 本体（必須）" SEC_APP
  SectionIn RO
  SetOutPath "$INSTDIR"
  SetOverwrite on
  File "${APP_DIR}\StreamSoundboard.exe"
  SetOutPath "$INSTDIR\_internal"
  File /r "${APP_DIR}\_internal\*"
  SetOutPath "$INSTDIR"
  File "third-party-notice.txt"
  File "installed-mode.flag"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "DisplayName" "StreamSoundboard"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "Publisher" "Voice Actor Laboratory"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "DisplayIcon" "$INSTDIR\StreamSoundboard.exe"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "UninstallString" '$\"$INSTDIR\Uninstall.exe$\"'
  WriteRegDWORD HKLM "${UNINSTALL_KEY}" "NoModify" 1
  WriteRegDWORD HKLM "${UNINSTALL_KEY}" "NoRepair" 1
  CreateDirectory "$SMPROGRAMS\StreamSoundboard"
  CreateShortcut "$SMPROGRAMS\StreamSoundboard\StreamSoundboard.lnk" "$INSTDIR\StreamSoundboard.exe"
  CreateShortcut "$SMPROGRAMS\StreamSoundboard\アンインストール.lnk" "$INSTDIR\Uninstall.exe"
SectionEnd

Section /o "デスクトップショートカット" SEC_DESKTOP
  CreateShortcut "$DESKTOP\StreamSoundboard.lnk" "$INSTDIR\StreamSoundboard.exe"
SectionEnd

Section "VB-CABLE 導入支援（VB-Audio Donationware）" SEC_DRIVER
  ; Never launch driver UI, open a website or reboot in /S mode.
  IfSilent driver_done
  InitPluginsDir
  SetOutPath "$PLUGINSDIR"
  File "detect-vbcable.ps1"
  nsExec::ExecToStack '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$PLUGINSDIR\detect-vbcable.ps1"'
  Pop $0
  Pop $1
  DetailPrint "VB-CABLE detection: $0"
  ${If} $0 == "0"
    DetailPrint "VB-CABLE detected; existing driver preserved."
    Goto driver_done
  ${ElseIf} $0 != "10"
    MessageBox MB_ICONEXCLAMATION "VB-CABLEの導入状態が不明です。既存環境を保護するため自動導入しません。Windowsのサウンド設定と公式サイトをご確認ください。"
    Goto driver_done
  ${EndIf}
  !ifdef VBCABLE_DIR
    MessageBox MB_YESNO|MB_ICONQUESTION "VB-CABLE（VB-Audio Donationware）を導入しますか？$\r$\n公式セットアップで Install Driver を選択してください。$\r$\n導入後はWindowsの再起動が必要です。$\r$\nhttps://vb-audio.com/Cable/" IDNO driver_done
    SetOutPath "$PLUGINSDIR\VBCABLE"
    File /r "${VBCABLE_DIR}\*"
    ClearErrors
    ExecWait '"$PLUGINSDIR\VBCABLE\VBCABLE_Setup_x64.exe"' $2
    ${If} ${Errors}
      MessageBox MB_ICONEXCLAMATION "公式セットアップを起動できませんでした。本体は導入済みです。公式サイトをご確認ください。"
    ${Else}
      ; Vendor setup exit status is not proof of successful driver installation.
      DetailPrint "VB-CABLE setup exit: $2"
      MessageBox MB_ICONINFORMATION "公式セットアップが終了しました。導入した場合は作業を保存してWindowsを再起動し、CABLE Input / CABLE Output の存在を確認してください。"
    ${EndIf}
  !else
    MessageBox MB_YESNO|MB_ICONQUESTION "VB-CABLEが見つかりません。公式サイトを開きますか？$\r$\nVB-Audio Donationware（寄付歓迎）" IDNO driver_done
    ExecShell "open" "https://vb-audio.com/Cable/"
  !endif
  driver_done:
  SetOutPath "$INSTDIR"
SectionEnd

!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SEC_APP} "アプリ本体と実行に必要なライブラリを導入します。"
  !insertmacro MUI_DESCRIPTION_TEXT ${SEC_DESKTOP} "デスクトップにショートカットを追加します。"
  !insertmacro MUI_DESCRIPTION_TEXT ${SEC_DRIVER} "既存ドライバーを検出し、未導入の場合のみ公式導入を案内します。"
!insertmacro MUI_FUNCTION_DESCRIPTION_END

Function un.onInit
  SetRegView 64
  SetShellVarContext all
  StrCpy $INSTDIR "$PROGRAMFILES64\StreamSoundboard"
  nsExec::ExecToStack '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -Command "if (Get-Process -Name StreamSoundboard -ErrorAction SilentlyContinue) { exit 10 }; exit 0"'
  Pop $0
  Pop $1
  ${If} $0 != "0"
    MessageBox MB_ICONSTOP "StreamSoundboardを終了してから再実行してください。" /SD IDOK
    Abort
  ${EndIf}
FunctionEnd

Section "Uninstall"
  Delete "$SMPROGRAMS\StreamSoundboard\StreamSoundboard.lnk"
  Delete "$SMPROGRAMS\StreamSoundboard\アンインストール.lnk"
  RMDir "$SMPROGRAMS\StreamSoundboard"
  Delete "$DESKTOP\StreamSoundboard.lnk"
  Delete "$INSTDIR\StreamSoundboard.exe"
  Delete "$INSTDIR\third-party-notice.txt"
  Delete "$INSTDIR\installed-mode.flag"
  RMDir /r "$INSTDIR\_internal"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKLM "${UNINSTALL_KEY}"
  ; Deliberately retain VB-CABLE, Windows defaults and every user's config.
SectionEnd
