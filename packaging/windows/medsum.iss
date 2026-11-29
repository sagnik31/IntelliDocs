; Inno Setup script for Med-Sum's Windows desktop build: a per-user install
; that needs no administrator rights. build.ps1 stages the program and
; compiles this with
;   ISCC.exe /DAppVersion=<x.y.z> /DStageDir=<stage> /DOutDir=<out> medsum.iss
; See docs/adr/0014-desktop-release.md and docs/desktop.md.
;
; The program goes to %LOCALAPPDATA%\Programs\Med-Sum, the data (written by
; medsum.exe, never by the installer) to %LOCALAPPDATA%\Med-Sum. Uninstalling
; keeps the data unless the user says to delete it, or /DELETEDATA=1 is given
; to a silent uninstall.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef StageDir
  #error StageDir must be defined
#endif
#ifndef OutDir
  #define OutDir "."
#endif

[Setup]
AppId={{6B7F5E2A-3C1D-4E8B-9A4F-2D6C8E1B7A35}
AppName=Med-Sum
AppVersion={#AppVersion}
AppVerName=Med-Sum {#AppVersion}
AppPublisher=Med-Sum (research demo)
DefaultDirName={localappdata}\Programs\Med-Sum
DefaultGroupName=Med-Sum
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#OutDir}
OutputBaseFilename=Med-Sum-Setup-{#AppVersion}
SetupIconFile={#StageDir}\medsum.ico
UninstallDisplayIcon={app}\medsum.exe
UninstallDisplayName=Med-Sum
InfoBeforeFile=before-install.txt
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; medsum.exe holds this mutex while it runs: setup and the uninstaller ask
; for it to be closed first, so the database is never replaced or deleted
; while it is open.
AppMutex=MedSumLauncher
CloseApplications=no
SetupLogging=yes

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked
Name: "startup"; Description: "Start Med-Sum when I sign in to Windows"; Flags: unchecked

[InstallDelete]
; An upgrade replaces these folders whole, so no file of an older release
; is left among the new ones. The data folder is elsewhere and untouched.
Type: filesandordirs; Name: "{app}\ai-service"
Type: filesandordirs; Name: "{app}\web"
Type: filesandordirs; Name: "{app}\db"
Type: filesandordirs; Name: "{app}\pgsql"

[Files]
Source: "{#StageDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\Med-Sum"; Filename: "{app}\medsum.exe"; IconFilename: "{app}\medsum.ico"; Comment: "Start Med-Sum"
Name: "{userdesktop}\Med-Sum"; Filename: "{app}\medsum.exe"; IconFilename: "{app}\medsum.ico"; Tasks: desktopicon
Name: "{userstartup}\Med-Sum"; Filename: "{app}\medsum.exe"; IconFilename: "{app}\medsum.ico"; Tasks: startup

[Run]
Filename: "{app}\medsum.exe"; Description: "Start Med-Sum now"; Flags: nowait postinstall skipifsilent

[Code]
function DataDir(): String;
begin
  Result := ExpandConstant('{localappdata}\Med-Sum');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Delete: Boolean;
begin
  if CurUninstallStep <> usPostUninstall then
    exit;
  if not DirExists(DataDir()) then
    exit;
  if UninstallSilent() then
    Delete := ExpandConstant('{param:DELETEDATA|0}') = '1'
  else
    Delete := MsgBox('Med-Sum has been removed. Your data is still in' + #13#10 + DataDir() + #13#10#13#10 +
      'It holds your documents, the database and its backups. Delete it too?' + #13#10 +
      'This cannot be undone.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
  if Delete then
  begin
    if not DelTree(DataDir(), True, True, True) then
      MsgBox('Some of ' + DataDir() + ' could not be deleted. Delete it yourself.', mbError, MB_OK);
  end;
end;
