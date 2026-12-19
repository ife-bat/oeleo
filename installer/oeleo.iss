; Inno Setup script for the offline oeleo installer.
;
; Build the bundle first (see installer/build_bundle.py), then on Windows:
;     iscc /DAppVersion=0.9.0 installer\oeleo.iss
; Output: installer\build\oeleo-setup-<version>.exe
;
; The installer needs no internet: Python and every package are inside it.
; It installs for all users (admin rights), because the scheduled task runs
; as SYSTEM and the settings live in C:\ProgramData\oeleo.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

#define AppName "oeleo"
#define ConfigDir "{commonappdata}\oeleo"
#define ConfigFile "{commonappdata}\oeleo\oeleo.toml"
#define TaskName "oeleo\Run"
#define AppIdBare "6F2B3C1E-8A4D-4C55-9E21-0E1E5A0B7C42"

[Setup]
AppId={{{#AppIdBare}}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=IFE
AppPublisherURL=https://github.com/ife-bat/oeleo
DefaultDirName={autopf}\oeleo
DefaultGroupName=oeleo
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
ChangesEnvironment=yes
OutputDir=build
OutputBaseFilename=oeleo-setup-{#AppVersion}
SetupIconFile=..\app\oeleo.ico
UninstallDisplayIcon={app}\oeleo.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: "scheduledtask"; Description: "Copy new files every 30 minutes (Windows scheduled task, runs as SYSTEM)"
Name: "desktopicon"; Description: "Desktop shortcut to the oeleo status page"; Flags: unchecked

[Files]
Source: "build\bundle\python\*"; DestDir: "{app}\python"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "build\bundle\VERSION"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\app\oeleo.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "oeleo.cmd"; DestDir: "{app}"; Flags: ignoreversion
; Settings are kept on upgrade and uninstall.
Source: "oeleo.toml.template"; DestDir: "{#ConfigDir}"; DestName: "oeleo.toml"; Flags: onlyifdoesntexist uninsneveruninstall

[Dirs]
; No extra permissions on purpose: the scheduled task runs as SYSTEM with these
; settings, so only administrators may change them (users can read them).
Name: "{#ConfigDir}"; Flags: uninsneveruninstall
Name: "{#ConfigDir}\logs"; Flags: uninsneveruninstall

[Registry]
; Lets `oeleo` and `oeleo-app` find the shared settings file for every user.
Root: HKLM; Subkey: "SYSTEM\CurrentControlSet\Control\Session Manager\Environment"; ValueType: string; ValueName: "OELEO_CONFIG"; ValueData: "{#ConfigFile}"; Flags: uninsdeletevalue

[Icons]
Name: "{group}\oeleo status page"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m oeleo_app.main --config ""{#ConfigFile}"""; IconFilename: "{app}\oeleo.ico"; WorkingDir: "{#ConfigDir}"
Name: "{group}\oeleo settings folder"; Filename: "{#ConfigDir}"
Name: "{group}\Uninstall oeleo"; Filename: "{uninstallexe}"
Name: "{autodesktop}\oeleo status page"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m oeleo_app.main --config ""{#ConfigFile}"""; IconFilename: "{app}\oeleo.ico"; WorkingDir: "{#ConfigDir}"; Tasks: desktopicon

[Run]
; Lock the settings folder down: only SYSTEM and administrators may change it,
; users may read it. (ProgramData otherwise lets users create files there.)
; 1. Administrators own the folder and everything in it, so no user keeps
;    WRITE_DAC on a file they created before installing.
Filename: "{sys}\icacls.exe"; Parameters: """{#ConfigDir}"" /setowner *S-1-5-32-544 /T /C"; Flags: runhidden; StatusMsg: "Setting permissions..."
; 2. The folder gets only these permissions (nothing inherited from ProgramData).
Filename: "{sys}\icacls.exe"; Parameters: """{#ConfigDir}"" /inheritance:r /grant:r *S-1-5-18:(OI)(CI)F /grant:r *S-1-5-32-544:(OI)(CI)F /grant:r *S-1-5-32-545:(OI)(CI)RX"; Flags: runhidden
; 3. Everything inside drops its own permissions and inherits from the folder.
Filename: "{sys}\icacls.exe"; Parameters: """{#ConfigDir}\*"" /reset /T /C"; Flags: runhidden
; One transfer pass every 30 minutes. The task runs `oeleo run` with the shared settings.
Filename: "{sys}\schtasks.exe"; Parameters: "/Create /F /TN ""{#TaskName}"" /SC MINUTE /MO 30 /RU SYSTEM /TR ""\""{app}\python\python.exe\"" -m oeleo.cli --config {#ConfigFile} run"""; Flags: runhidden; Tasks: scheduledtask; StatusMsg: "Creating scheduled task..."
Filename: "{app}\python\pythonw.exe"; Parameters: "-m oeleo_app.main --config ""{#ConfigFile}"""; WorkingDir: "{#ConfigDir}"; Description: "Open the oeleo status page to check the settings"; Flags: postinstall nowait skipifsilent unchecked

[UninstallRun]
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /F /TN ""{#TaskName}"""; Flags: runhidden; RunOnceId: "DeleteOeleoTask"

[Code]
// A settings file that exists before oeleo was ever installed was not written
// by this installer or an administrator using oeleo: anyone may have created
// it. Move it aside so the SYSTEM task starts from the template instead.
function OeleoWasInstalled(): Boolean;
begin
  Result := RegKeyExists(HKLM, 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{{#AppIdBare}}_is1');
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Cfg: String;
begin
  if (CurStep = ssInstall) and not OeleoWasInstalled() then
  begin
    Cfg := ExpandConstant('{#ConfigFile}');
    if FileExists(Cfg) then
    begin
      RenameFile(Cfg, Cfg + '.untrusted-' + GetDateTimeString('yyyymmddhhnnss', #0, #0));
      Log('Moved pre-existing settings file aside: ' + Cfg);
    end;
  end;
end;
