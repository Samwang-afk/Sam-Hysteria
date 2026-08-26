!include "LogicLib.nsh"

!define MUI_CUSTOMFUNCTION_GUIINIT SamGuiInit

Function SamGuiInit
check_sam_gui:
  nsExec::ExecToStack '"$SYSDIR\tasklist.exe" /FI "IMAGENAME eq sam-hysteria2-windows.exe" /NH'
  Pop $R1
  Pop $R2
  ${StrLoc} $R0 "$R2" "sam-hysteria2-windows.exe" ">"
  ${If} $R0 != ""
    MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION \
      "Sam’s Hysteria2 正在运行。$\r$\n$\r$\n请从系统托盘菜单选择“退出”，然后点击“重试”。$\r$\n不要强制结束进程，否则可能留下系统代理设置。" \
      IDRETRY check_sam_gui IDCANCEL cancel_sam_gui
  ${EndIf}
  Return

cancel_sam_gui:
  Quit
FunctionEnd

!macro SAM_REQUIRE_STOPPED suffix action
check_sam_${suffix}:
  nsis_tauri_utils::FindProcessCurrentUser "${MAINBINARYNAME}.exe"
  Pop $R0
  ${If} $R0 = 0
    IfSilent cancel_sam_${suffix} 0
    MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION \
      "Sam’s Hysteria2 正在运行。$\r$\n$\r$\n请从系统托盘菜单选择“退出”，然后点击“重试”。$\r$\n不要强制结束进程，否则可能留下系统代理设置。" \
      IDRETRY check_sam_${suffix} IDCANCEL cancel_sam_${suffix}
  ${EndIf}
  Goto done_sam_${suffix}

cancel_sam_${suffix}:
  Abort "${action}已取消：请先从系统托盘退出 Sam’s Hysteria2。"

done_sam_${suffix}:
!macroend

!macro NSIS_HOOK_PREINSTALL
  !insertmacro SAM_REQUIRE_STOPPED install "安装"
!macroend

!macro NSIS_HOOK_PREUNINSTALL
  !insertmacro SAM_REQUIRE_STOPPED uninstall "卸载"
!macroend
