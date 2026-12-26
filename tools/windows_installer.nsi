Unicode true
RequestExecutionLevel user
ManifestDPIAware true
!include "MUI2.nsh"
!include "x64.nsh"
!include "LogicLib.nsh"
!include "build.nsh"
!define TARGET "$LOCALAPPDATA\Programs\BankTasvir\${VERSION}"
!define APPKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\BankTasvir-${VERSION}"
Name "Bank Tasvir ${VERSION}"
OutFile "Setup-BankTasvir.exe"
InstallDir "${TARGET}"
SetCompressor /SOLID lzma
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "Bank Tasvir"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "FileDescription" "Bank Tasvir x64 Offline Installer"
VIAddVersionKey "LegalCopyright" "Bank Tasvir contributors"
!define MUI_ICON "BankTasvir.ico"
!define MUI_UNICON "BankTasvir.ico"
!define MUI_WELCOMEPAGE_TITLE "نصب بانک تصویر  ${VERSION}"
!define MUI_WELCOMEPAGE_TEXT "ابتدا کل بسته را استخراج کنید و نسخه‌های باز برنامه را ببندید.$\r$\n$\r$\nبرنامه و نقشهٔ آفلاین برای حساب فعلی نصب می‌شوند. میان‌برها روی دسکتاپ و در منوی شروع قرار می‌گیرند. فهرست تصاویر و تنظیمات قبلی حفظ می‌شوند."
!define MUI_FINISHPAGE_RUN "$INSTDIR\BankTasvir.exe"
!define MUI_FINISHPAGE_RUN_TEXT "اجرای بانک تصویر"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Farsi"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_OK|MB_ICONSTOP "این برنامه به ویندوز ۶۴ بیتی نیاز دارد."
    Abort
  ${EndIf}
  SetShellVarContext current
  SetRegView 64
  StrCpy $INSTDIR "${TARGET}"
FunctionEnd

Section "Bank Tasvir"
  AddSize ${PAYLOAD_KB}
  InitPluginsDir
  SetOutPath "$PLUGINSDIR"
  File "payload.exe"
  DetailPrint "بررسی صحت فایل‌ها و نصب نقشهٔ آفلاین…"
  ClearErrors
  ExecWait '"$PLUGINSDIR\payload.exe" install "$EXEDIR"' $0
  IfErrors failed
  StrCmp $0 "0" +1 failed
  SetOutPath "$INSTDIR"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateShortcut "$DESKTOP\Bank Tasvir.lnk" "$INSTDIR\BankTasvir.exe" "" "$INSTDIR\BankTasvir.exe" 0
  CreateShortcut "$SMPROGRAMS\Bank Tasvir.lnk" "$INSTDIR\BankTasvir.exe" "" "$INSTDIR\BankTasvir.exe" 0
  WriteRegStr HKCU "${APPKEY}" "DisplayName" "Bank Tasvir ${VERSION}"
  WriteRegStr HKCU "${APPKEY}" "DisplayIcon" "$INSTDIR\BankTasvir.exe,0"
  WriteRegStr HKCU "${APPKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${APPKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${APPKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${APPKEY}" "EstimatedSize" ${PAYLOAD_KB}
  WriteRegDWORD HKCU "${APPKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${APPKEY}" "NoRepair" 1
  WriteRegStr HKCU "Software\BankTasvir" "ShortcutVersion" "${VERSION}"
  IfErrors failed
  Goto success
failed:
  MessageBox MB_OK|MB_ICONSTOP "نصب کامل نشد. همهٔ فایل‌های بسته را با هم در مسیری کوتاه استخراج کنید. فضای خالی، مجوز نوشتن و بسته بودن برنامه را بررسی کنید. کد $0"
  SetErrorLevel 1
  Abort
success:
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  SetRegView 64
  StrCpy $INSTDIR "${TARGET}"
  InitPluginsDir
  SetOutPath "$PLUGINSDIR"
  File "payload.exe"
  ClearErrors
  ExecWait '"$PLUGINSDIR\payload.exe" uninstall' $0
  IfErrors failed
  StrCmp $0 "0" +1 failed
  ReadRegStr $1 HKCU "Software\BankTasvir" "ShortcutVersion"
  ${If} $1 == "${VERSION}"
    Delete "$DESKTOP\Bank Tasvir.lnk"
    Delete "$SMPROGRAMS\Bank Tasvir.lnk"
    DeleteRegValue HKCU "Software\BankTasvir" "ShortcutVersion"
  ${EndIf}
  DeleteRegKey HKCU "${APPKEY}"
  Delete "$INSTDIR\Uninstall.exe"
  !include "directories.nsh"
  RMDir "$INSTDIR"
  RMDir "$LOCALAPPDATA\Programs\BankTasvir"
  Goto success
failed:
  MessageBox MB_OK|MB_ICONSTOP "بانک تصویر را ببندید و دوباره تلاش کنید."
  SetErrorLevel 1
  Abort
success:
SectionEnd
