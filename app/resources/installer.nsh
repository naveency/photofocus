; Uninstalling Photo Focus also removes the RawTherapee it downloaded for itself
; (see photofocus/rawengine.py). An update runs the old version's uninstaller
; too, and must leave it where it is. A RawTherapee the user installed
; themselves is somewhere else and is not touched.
!macro customUnInstall
  ${ifNot} ${isUpdated}
    RMDir /r "$LOCALAPPDATA\photofocus\tools\rawtherapee"
    Delete "$LOCALAPPDATA\photofocus\tools\rawtherapee.zip.part"
    RMDir /r "$LOCALAPPDATA\photofocus\tools\rawtherapee.new"
  ${endIf}
!macroend
