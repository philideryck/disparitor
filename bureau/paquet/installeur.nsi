Unicode true
!include MUI2.nsh
Name "Disparitor"
OutFile "${SORTIE}"
InstallDir "$LOCALAPPDATA\Programs\Disparitor"
RequestExecutionLevel user
SetCompressor /SOLID lzma
SetCompressorDictSize 64
!define MUI_ICON "${ICONE}"
!define MUI_UNICON "${ICONE}"
!define MUI_FINISHPAGE_RUN "$INSTDIR\Disparitor.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Ouvrir Disparitor"
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "French"
!define CLE "Software\Microsoft\Windows\CurrentVersion\Uninstall\Disparitor"

Section
  ClearErrors
  IfFileExists "$INSTDIR\Disparitor.exe" 0 +5
    Delete "$INSTDIR\Disparitor.exe"
    IfErrors 0 +3
      MessageBox MB_ICONEXCLAMATION "Fermez Disparitor, puis relancez l'installation."
      Abort
  RMDir /r "$INSTDIR\moteur"
  SetOutPath "$INSTDIR"
  File /r "${DOSSIER}\*"
  CreateShortcut "$SMPROGRAMS\Disparitor.lnk" "$INSTDIR\Disparitor.exe"
  CreateShortcut "$DESKTOP\Disparitor.lnk" "$INSTDIR\Disparitor.exe"
  WriteUninstaller "$INSTDIR\Desinstaller.exe"
  WriteRegStr HKCU "${CLE}" "DisplayName" "Disparitor"
  WriteRegStr HKCU "${CLE}" "DisplayIcon" "$INSTDIR\Disparitor.exe"
  WriteRegStr HKCU "${CLE}" "UninstallString" '"$INSTDIR\Desinstaller.exe"'
  WriteRegDWORD HKCU "${CLE}" "NoModify" 1
  WriteRegDWORD HKCU "${CLE}" "NoRepair" 1
  WriteRegStr HKCU "Software\Classes\.disparitor" "" "Disparitor.Projet"
  WriteRegStr HKCU "Software\Classes\Disparitor.Projet" "" "Projet Disparitor"
  WriteRegStr HKCU "Software\Classes\Disparitor.Projet\DefaultIcon" "" "$INSTDIR\Disparitor.exe,0"
  WriteRegStr HKCU "Software\Classes\Disparitor.Projet\shell\open\command" "" '"$INSTDIR\Disparitor.exe" "%1"'
SectionEnd

Section "Uninstall"
  Delete "$DESKTOP\Disparitor.lnk"
  Delete "$SMPROGRAMS\Disparitor.lnk"
  Delete "$INSTDIR\Disparitor.exe"
  Delete "$INSTDIR\Desinstaller.exe"
  Delete "$INSTDIR\*140*.dll"
  RMDir /r "$INSTDIR\moteur"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "${CLE}"
  DeleteRegKey HKCU "Software\Classes\.disparitor"
  DeleteRegKey HKCU "Software\Classes\Disparitor.Projet"
SectionEnd
