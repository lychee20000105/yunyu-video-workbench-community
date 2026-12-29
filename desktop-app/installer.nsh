!macro customInstall
  CreateShortCut "$INSTDIR\Uninstall.lnk" "$INSTDIR\${UNINSTALL_FILENAME}"
!macroend

!macro customUnInstall
  Delete "$INSTDIR\Uninstall.lnk"
!macroend
