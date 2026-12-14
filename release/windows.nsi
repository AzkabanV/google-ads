Unicode true
RequestExecutionLevel user
SetCompressor /SOLID lzma
!include "MUI2.nsh"
!include "x64.nsh"
!define APP "Google Ads 文案助手"
!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\AdsCopyAssistant"
!define ARGS "-I -B -m ads_assistant"

Name "${APP}"
OutFile "../dist/${APP}-Windows-x64.exe"
InstallDir "$LOCALAPPDATA\Programs\AdsCopyAssistant"
!define MUI_ICON "../build/assistant.ico"
!define MUI_WELCOMEPAGE_TEXT "将为当前用户安装文案助手，并在桌面创建快捷方式。无需安装 Python。$\r$\n$\r$\n如果助手已经打开，请先关闭。使用前请另行安装 Google Ads Editor，并向负责人获取 AI 接口信息。"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\runtime\pythonw.exe"
!define MUI_FINISHPAGE_RUN_PARAMETERS "${ARGS}"
!define MUI_FINISHPAGE_RUN_TEXT "打开${APP}"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_OK|MB_ICONSTOP "请在 64 位 Windows 上安装文案助手。"
    Abort
  ${EndIf}
FunctionEnd

Section
  SetOutPath "$INSTDIR"
  File "../build/assistant.ico"
  SetOutPath "$INSTDIR\runtime"
  File "../build/win-python/pythonw.exe"
  File "../build/win-python/*.dll"
  File "../build/win-python/LICENSE.txt"
  SetOutPath "$INSTDIR\runtime\DLLs"
  File /r /x "_test*" /x "*_test.pyd" "../build/win-python/DLLs/*"
  SetOutPath "$INSTDIR\runtime\tcl"
  File /r /x "*.lib" /x "demos" "../build/win-python/tcl/*"
  SetOutPath "$INSTDIR\runtime\Lib"
  File /r /x "test" /x "tests" /x "site-packages" /x "idlelib" /x "ensurepip" /x "venv" /x "__pycache__" "../build/win-python/Lib/*"
  SetOutPath "$INSTDIR\runtime\Lib\site-packages"
  File /r /x "__pycache__" "../build/win-packages/*"

  ; 隔离本机其他 Python 环境，从随包运行库启动窗口。
  SetOutPath "$INSTDIR"
  CreateShortCut "$DESKTOP\${APP}.lnk" "$INSTDIR\runtime\pythonw.exe" "${ARGS}" "$INSTDIR\assistant.ico"
  CreateShortCut "$SMPROGRAMS\${APP}.lnk" "$INSTDIR\runtime\pythonw.exe" "${ARGS}" "$INSTDIR\assistant.ico"
  WriteUninstaller "$INSTDIR\uninstall.exe"
  WriteRegStr HKCU "${KEY}" "DisplayName" "${APP}"
  WriteRegStr HKCU "${KEY}" "DisplayIcon" "$INSTDIR\assistant.ico"
  WriteRegStr HKCU "${KEY}" "UninstallString" '"$INSTDIR\uninstall.exe"'
SectionEnd

Section "Uninstall"
  Delete "$DESKTOP\${APP}.lnk"
  Delete "$SMPROGRAMS\${APP}.lnk"
  DeleteRegKey HKCU "${KEY}"
  ; 仅移除助手的运行库，保留用户设置。
  RMDir /r "$INSTDIR\runtime"
  Delete "$INSTDIR\assistant.ico"
  Delete "$INSTDIR\uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd
