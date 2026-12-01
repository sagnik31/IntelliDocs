; Inno Setup script for Med-Sum's Windows desktop build: a per-user install
; that needs no administrator rights. build.ps1 stages the program and
; compiles this with
;   ISCC.exe /DAppVersion=<year.month.day.n> /DStageDir=<stage> /DOutDir=<out> medsum.iss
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
; Windows shows a desktop program's notifications only under the
; AppUserModelID of one of its Start menu shortcuts (desktop.AppID).
Name: "{userprograms}\Med-Sum"; Filename: "{app}\medsum.exe"; IconFilename: "{app}\medsum.ico"; Comment: "Start Med-Sum"; AppUserModelID: "MedSum.Desktop"
Name: "{userdesktop}\Med-Sum"; Filename: "{app}\medsum.exe"; IconFilename: "{app}\medsum.ico"; Tasks: desktopicon
Name: "{userstartup}\Med-Sum"; Filename: "{app}\medsum.exe"; IconFilename: "{app}\medsum.ico"; Tasks: startup

[Registry]
; A notification's click opens medsum:open?path=<page>, which starts
; medsum.exe with it; the running launcher shows that page. Per user, and
; removed with the program.
Root: HKCU; Subkey: "Software\Classes\medsum"; ValueType: string; ValueData: "URL:Med-Sum"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\medsum"; ValueType: string; ValueName: "URL Protocol"; ValueData: ""
Root: HKCU; Subkey: "Software\Classes\medsum\DefaultIcon"; ValueType: string; ValueData: "{app}\medsum.ico"
Root: HKCU; Subkey: "Software\Classes\medsum\shell\open\command"; ValueType: string; ValueData: """{app}\medsum.exe"" ""%1"""

[Run]
Filename: "{app}\medsum.exe"; Description: "Start Med-Sum now"; Flags: nowait postinstall skipifsilent
; An update the app started (/UPDATE=1) starts Med-Sum again by itself.
Filename: "{app}\medsum.exe"; Flags: nowait; Check: IsAppUpdate

[Code]
function DataDir(): String;
begin
  Result := ExpandConstant('{localappdata}\Med-Sum');
end;

// The app starts this installer with /UPDATE=1 as its launcher exits
// (docs/adr/0016-updates-from-the-app.md): wait up to two minutes for the
// launcher's mutex to go before anything is replaced.
function IsAppUpdate(): Boolean;
begin
  Result := ExpandConstant('{param:UPDATE|0}') = '1';
end;

function InitializeSetup(): Boolean;
var
  I: Integer;
begin
  Result := True;
  if not IsAppUpdate() then
    exit;
  for I := 1 to 240 do
  begin
    if not CheckForMutexes('MedSumLauncher') then
      exit;
    Sleep(500);
  end;
  Log('Med-Sum was still running after two minutes');
end;

// The app opens in a WebView2 window (docs/adr/0014-desktop-release.md).
// Windows 11 and an up-to-date Windows 10 carry the runtime; when it is
// missing, Microsoft's evergreen bootstrapper installs it for this user.
// Without it medsum.exe opens the default browser instead, so a failure
// here never stops the install.
const
  WebView2Client = '\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  WebView2Bootstrapper = 'https://go.microsoft.com/fwlink/p/?LinkId=2124703';

function HasVersion(Root: Integer; Key: String): Boolean;
var
  V: String;
begin
  Result := RegQueryStringValue(Root, Key, 'pv', V) and (V <> '') and (V <> '0.0.0.0');
end;

function WebView2Installed(): Boolean;
begin
  Result := HasVersion(HKLM, 'SOFTWARE\WOW6432Node' + WebView2Client) or
    HasVersion(HKLM, 'SOFTWARE' + WebView2Client) or
    HasVersion(HKCU, 'Software' + WebView2Client);
end;

procedure InstallWebView2();
var
  Code: Integer;
begin
  try
    DownloadTemporaryFile(WebView2Bootstrapper, 'MicrosoftEdgeWebview2Setup.exe', '', nil);
    if not Exec(ExpandConstant('{tmp}\MicrosoftEdgeWebview2Setup.exe'), '/silent /install', '', SW_HIDE,
      ewWaitUntilTerminated, Code) or (Code <> 0) then
      RaiseException('the WebView2 installer ended with ' + IntToStr(Code));
  except
    Log('WebView2: ' + GetExceptionMessage());
    if not WizardSilent() then
      MsgBox('Med-Sum could not install Microsoft Edge WebView2, which shows the app in a window of its own.' + #13#10 +
        'Med-Sum will open in your web browser instead. Installing WebView2 later from Microsoft''s' +
        ' website gives it its own window again.', mbInformation, MB_OK);
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and not WebView2Installed() then
    InstallWebView2();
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
