; Compile the clean, extracted x86 release ZIP with Unicode NSIS 3.
Unicode true
!include "MUI2.nsh"
!ifndef MINIAGENT_VERSION
  !define MINIAGENT_VERSION "dev"
!endif
!define UNINSTKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\MiniAgentWin7x86"
Name "MiniAgent"
OutFile "${MINIAGENT_OUTPUT}"
InstallDir "$LOCALAPPDATA\MiniAgent"
RequestExecutionLevel user
SetCompressor lzma
!define MUI_ICON "${MINIAGENT_STAGE}\app\miniagent\assets\miniagent.ico"
!define MUI_UNICON "${MINIAGENT_STAGE}\app\miniagent\assets\miniagent.ico"
!define MUI_FINISHPAGE_RUN "$INSTDIR\MiniAgent.exe"
!define MUI_ABORTWARNING
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "${MINIAGENT_STAGE}\app\packaging\LICENSE.txt"
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

!macro CheckIdle file id
  IfFileExists "$INSTDIR\${file}" 0 ready_${id}
  System::Call 'kernel32::CreateFileW(w "$INSTDIR\${file}", i 0x40000000, i 0, p 0, i 3, i 0, p 0) p.r0'
  StrCmp $0 -1 0 unlocked_${id}
  MessageBox MB_OK|MB_ICONEXCLAMATION "请先从系统托盘退出 MiniAgent，并等待离线自检结束后重试。" /SD IDOK
  Abort
  unlocked_${id}:
  System::Call 'kernel32::CloseHandle(p r0)'
  ready_${id}:
!macroend

Section "MiniAgent"
  !insertmacro CheckIdle "MiniAgent.exe" launcher
  !insertmacro CheckIdle "app\python\python37.dll" runtime
  SetOutPath "$INSTDIR"
  Delete "$INSTDIR\app\启动助手.bat"
  Delete "$INSTDIR\app\离线自检.bat"
  Delete "$INSTDIR\app\使用说明.txt"
  Delete "$SMPROGRAMS\MiniAgent\离线自检.lnk"
  File /r "${MINIAGENT_STAGE}\*.*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayName" "MiniAgent (x86)"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayVersion" "${MINIAGENT_VERSION}"
  WriteRegStr HKCU "${UNINSTKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayIcon" "$INSTDIR\MiniAgent.exe"
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoRepair" 1
  CreateDirectory "$SMPROGRAMS\MiniAgent"
  CreateShortCut "$DESKTOP\MiniAgent.lnk" "$INSTDIR\MiniAgent.exe"
  CreateShortCut "$SMPROGRAMS\MiniAgent\MiniAgent.lnk" "$INSTDIR\MiniAgent.exe"
  ReadRegStr $0 HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "MiniAgent"
  StrCmp $0 '"$INSTDIR\app\python\pythonw.exe" "$INSTDIR\app\desktop.py"' 0 +2
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "MiniAgent" '"$INSTDIR\MiniAgent.exe"'
  CreateShortCut "$SMPROGRAMS\MiniAgent\卸载.lnk" "$INSTDIR\Uninstall.exe"
SectionEnd

Section "Uninstall"
  !insertmacro CheckIdle "MiniAgent.exe" launcher
  !insertmacro CheckIdle "app\python\python37.dll" runtime
  ReadRegStr $0 HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "MiniAgent"
  StrCmp $0 '"$INSTDIR\MiniAgent.exe"' 0 +2
  DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "MiniAgent"
  Delete "$INSTDIR\MiniAgent.exe"
  Delete "$INSTDIR\使用说明.txt"
  Delete "$INSTDIR\app\selfcheck.txt"
  Delete "$DESKTOP\MiniAgent.lnk"
  Delete "$SMPROGRAMS\MiniAgent\MiniAgent.lnk"
  Delete "$SMPROGRAMS\MiniAgent\离线自检.lnk"
  Delete "$SMPROGRAMS\MiniAgent\卸载.lnk"
  RMDir "$SMPROGRAMS\MiniAgent"
  RMDir /r "$INSTDIR\app\python"
  RMDir /r "$INSTDIR\app\miniagent"
  RMDir /r "$INSTDIR\app\tests"
  Delete "$INSTDIR\app\plugins\example_tools.py"
  Delete "$INSTDIR\app\config\config.example.json"
  Delete "$INSTDIR\app\packaging\LICENSE.txt"
  Delete "$INSTDIR\app\skills\code_review.md"
  Delete "$INSTDIR\app\skills\win7_compat.md"
  Delete "$INSTDIR\app\skills\skill-creator\SKILL.md"
  Delete "$INSTDIR\app\skills\update-config\SKILL.md"
  RMDir "$INSTDIR\app\skills\update-config"
  RMDir "$INSTDIR\app\skills\skill-creator"
  RMDir "$INSTDIR\app\skills"
  RMDir "$INSTDIR\app\config"
  RMDir "$INSTDIR\app\plugins"
  RMDir "$INSTDIR\app\packaging"
  Delete "$INSTDIR\app\desktop.py"
  Delete "$INSTDIR\app\run.py"
  Delete "$INSTDIR\app\离线自检.bat"
  Delete "$INSTDIR\app\启动助手.bat"
  Delete "$INSTDIR\app\使用说明.txt"
  RMDir "$INSTDIR\app"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "${UNINSTKEY}"
SectionEnd
