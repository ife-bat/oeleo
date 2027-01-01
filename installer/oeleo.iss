; Inno Setup script for the offline oeleo installer.
;
; Build the bundle first (see installer/build_bundle.py), then on Windows:
;     iscc /DAppVersion=0.9.0 installer\oeleo.iss
; Output: installer\build\oeleo-setup-<version>.exe
;
; The installer needs no internet: Python and every package are inside it.
; It installs for all users (admin rights) into Program Files. The settings,
; database and logs live there too (in config\ and data\), because the
; scheduled task runs as SYSTEM with them: Program Files can only be changed
; by administrators, and users cannot pre-create or redirect folders in it.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

#define AppName "oeleo"
#define ConfigDir "{app}\config"
#define ConfigFile "{app}\config\oeleo.toml"
#define SecretsFile "{app}\config\secrets.env"
#define DataDir "{app}\data"
#define TaskName "oeleo\Run"
; Name, account and command of the scheduled task, for schtasks /Create and
; /Change. The quotes are doubled because this goes inside a Parameters: "...".
#define TaskParams '/TN ""' + TaskName + '"" /RU SYSTEM /TR ""\""{app}\python\python.exe\"" -m oeleo.cli --config \""' + ConfigFile + '\"" run""'

[Setup]
AppId={{6F2B3C1E-8A4D-4C55-9E21-0E1E5A0B7C42}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=IFE
AppPublisherURL=https://github.com/ife-bat/oeleo
DefaultDirName={autopf}\oeleo
; Fixed to Program Files: a folder elsewhere (e.g. C:\oeleo) would inherit
; permissions that let users change what the SYSTEM task does.
DisableDirPage=yes
DefaultGroupName=oeleo
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
ChangesEnvironment=yes
OutputDir=build
OutputBaseFilename=oeleo-setup-{#AppVersion}
SetupIconFile=oeleo.ico
UninstallDisplayIcon={app}\oeleo.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: "scheduledtask"; Description: "Copy new files every 30 minutes, or as already set on this PC (Windows scheduled task, runs as SYSTEM)"
Name: "desktopicon"; Description: "Desktop shortcut to the oeleo status page"; Flags: unchecked

[Files]
Source: "build\bundle\python\*"; DestDir: "{app}\python"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "build\bundle\VERSION"; DestDir: "{app}"; Flags: ignoreversion
Source: "oeleo.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "oeleo.cmd"; DestDir: "{app}"; Flags: ignoreversion
Source: "allow-users-run-task.ps1"; DestDir: "{app}"; Flags: ignoreversion
; Written to config\oeleo.toml by the [Code] section on first install only.
Source: "oeleo.toml.template"; Flags: dontcopy
; Passwords and secrets: kept on upgrade/uninstall, locked down in [Run] below.
Source: "secrets.env.template"; DestDir: "{#ConfigDir}"; DestName: "secrets.env"; Flags: onlyifdoesntexist uninsneveruninstall

[Dirs]
; Settings, database and logs are kept on upgrade and uninstall.
Name: "{#ConfigDir}"; Flags: uninsneveruninstall
Name: "{#DataDir}"; Flags: uninsneveruninstall
Name: "{#DataDir}\logs"; Flags: uninsneveruninstall

[Registry]
; Lets `oeleo` and `oeleo-app` find the shared settings file for every user.
Root: HKLM; Subkey: "SYSTEM\CurrentControlSet\Control\Session Manager\Environment"; ValueType: string; ValueName: "OELEO_CONFIG"; ValueData: "{#ConfigFile}"; Flags: uninsdeletevalue

[Icons]
; With the scheduled task, "Run now" on the page starts that task (as SYSTEM),
; because standard users cannot write the database and logs themselves.
Name: "{group}\oeleo status page"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m oeleo_app.main --config ""{#ConfigFile}"" --run-task ""{#TaskName}"""; IconFilename: "{app}\oeleo.ico"; WorkingDir: "{#ConfigDir}"; Tasks: scheduledtask
Name: "{group}\oeleo status page"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m oeleo_app.main --config ""{#ConfigFile}"""; IconFilename: "{app}\oeleo.ico"; WorkingDir: "{#ConfigDir}"; Tasks: not scheduledtask
Name: "{group}\oeleo settings folder"; Filename: "{#ConfigDir}"
Name: "{group}\Uninstall oeleo"; Filename: "{uninstallexe}"
Name: "{autodesktop}\oeleo status page"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m oeleo_app.main --config ""{#ConfigFile}"" --run-task ""{#TaskName}"""; IconFilename: "{app}\oeleo.ico"; WorkingDir: "{#ConfigDir}"; Tasks: desktopicon and scheduledtask
Name: "{autodesktop}\oeleo status page"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m oeleo_app.main --config ""{#ConfigFile}"""; IconFilename: "{app}\oeleo.ico"; WorkingDir: "{#ConfigDir}"; Tasks: desktopicon and not scheduledtask

[Run]
; secrets.env: readable and writable by SYSTEM and administrators only.
Filename: "{sys}\icacls.exe"; Parameters: """{#SecretsFile}"" /inheritance:r /grant:r *S-1-5-18:F /grant:r *S-1-5-32-544:F"; Flags: runhidden; StatusMsg: "Setting permissions..."
; The task runs `oeleo run` (one transfer pass) with the shared settings.
; Upgrade: /Change updates the command and keeps the schedule set on this PC.
; First install: /Create with a run every 30 minutes. Keep this order: after
; /Create the task exists, and /Change would run too.
Filename: "{sys}\schtasks.exe"; Parameters: "/Change {#TaskParams}"; Flags: runhidden; Tasks: scheduledtask; Check: SystemTaskExists; StatusMsg: "Updating scheduled task..."
Filename: "{sys}\schtasks.exe"; Parameters: "/Create /F /SC MINUTE /MO 30 {#TaskParams}"; Flags: runhidden; Tasks: scheduledtask; Check: not SystemTaskExists; StatusMsg: "Creating scheduled task..."
; Standard users may start (not change) the task: the page's "Run now" button.
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\allow-users-run-task.ps1"""; Flags: runhidden; Tasks: scheduledtask
Filename: "{app}\python\pythonw.exe"; Parameters: "-m oeleo_app.main --config ""{#ConfigFile}"" --run-task ""{#TaskName}"""; WorkingDir: "{#ConfigDir}"; Description: "Open the oeleo status page to check the settings"; Flags: postinstall nowait skipifsilent unchecked runasoriginaluser; Tasks: scheduledtask
Filename: "{app}\python\pythonw.exe"; Parameters: "-m oeleo_app.main --config ""{#ConfigFile}"""; WorkingDir: "{#ConfigDir}"; Description: "Open the oeleo status page to check the settings"; Flags: postinstall nowait skipifsilent unchecked runasoriginaluser; Tasks: not scheduledtask

[UninstallRun]
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /F /TN ""{#TaskName}"""; Flags: runhidden; RunOnceId: "DeleteOeleoTask"

[Code]
// True if the scheduled task is there and runs as SYSTEM, so that an upgrade
// can keep it. Only administrators can make such a task. One that runs as
// another user may have been made by that user, and is replaced instead.
function SystemTaskExists: Boolean;
var
  Service, Task: Variant;
  User: String;
begin
  Result := False;
  try
    Service := CreateOleObject('Schedule.Service');
    Service.Connect;
    Task := Service.GetFolder('\').GetTask('{#TaskName}');
    User := Task.Definition.Principal.UserId;
    Result := (CompareText(User, 'SYSTEM') = 0) or
      (CompareText(User, 'NT AUTHORITY\SYSTEM') = 0) or (User = 'S-1-5-18');
    Log('Scheduled task {#TaskName} runs as ' + User);
  except
    Log('No scheduled task {#TaskName} to keep: ' + GetExceptionMessage);
  end;
end;

// The install folder must be the protected Program Files folder: the SYSTEM
// task runs Python and reads settings from it. /DIR= on the command line can
// still change it even with the folder page hidden, so check it here.
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if CompareText(ExpandConstant('{app}'), ExpandConstant('{autopf}\oeleo')) <> 0 then
    Result := 'oeleo must be installed in ' + ExpandConstant('{autopf}\oeleo') +
      ' so that only administrators can change what its scheduled task runs.';
end;

// Write the settings template on first install, with the data folder filled in.
procedure CurStepChanged(CurStep: TSetupStep);
var
  Cfg, Template, S: String;
  Text: AnsiString;
begin
  if CurStep = ssPostInstall then
  begin
    Cfg := ExpandConstant('{#ConfigFile}');
    if not FileExists(Cfg) then
    begin
      ExtractTemporaryFile('oeleo.toml.template');
      Template := ExpandConstant('{tmp}\oeleo.toml.template');
      if LoadStringFromFile(Template, Text) then
      begin
        S := String(Text);
        StringChangeEx(S, '@DATA@', ExpandConstant('{#DataDir}'), True);
        SaveStringToFile(Cfg, AnsiString(S), False);
      end;
    end;
  end;
end;
