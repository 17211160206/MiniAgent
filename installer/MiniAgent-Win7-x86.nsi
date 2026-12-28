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
!define MUI_ABORTWARNING
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "${MINIAGENT_STAGE}\packaging\LICENSE.txt"
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

Section "MiniAgent"
  SetOutPath "$INSTDIR\app"
  File /r "${MINIAGENT_STAGE}\*.*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayName" "MiniAgent (x86)"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayVersion" "${MINIAGENT_VERSION}"
  WriteRegStr HKCU "${UNINSTKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayIcon" "$INSTDIR\app\python\pythonw.exe"
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoRepair" 1
  CreateDirectory "$SMPROGRAMS\MiniAgent"
  CreateShortCut "$DESKTOP\MiniAgent.lnk" "$INSTDIR\app\python\pythonw.exe" '-B -E -s "$INSTDIR\app\desktop.py"'
  CreateShortCut "$SMPROGRAMS\MiniAgent\MiniAgent.lnk" "$INSTDIR\app\python\pythonw.exe" '-B -E -s "$INSTDIR\app\desktop.py"'
  CreateShortCut "$SMPROGRAMS\MiniAgent\离线自检.lnk" "$INSTDIR\app\离线自检.bat" "" "$INSTDIR\app\python\python.exe" 0
  CreateShortCut "$SMPROGRAMS\MiniAgent\卸载.lnk" "$INSTDIR\Uninstall.exe"
SectionEnd

Section "Uninstall"
  ; 卸载前检查嵌入式运行库是否被占用，避免删到一半才失败。
  IfFileExists "$INSTDIR\app\python\python37.dll" 0 ready
  System::Call 'kernel32::CreateFileW(w "$INSTDIR\app\python\python37.dll", i 0x40000000, i 0, p 0, i 3, i 0, p 0) p.r0'
  StrCmp $0 -1 0 unlocked
  MessageBox MB_OK|MB_ICONEXCLAMATION "请先退出 MiniAgent 和离线自检，再执行卸载。" /SD IDOK
  Abort
  unlocked:
  System::Call 'kernel32::CloseHandle(p r0)'
  ready:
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
