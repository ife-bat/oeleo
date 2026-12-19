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
#define DataDir "{app}\data"
#define TaskName "oeleo\Run"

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
; Written to config\oeleo.toml by the [Code] section on first install only.
Source: "oeleo.toml.template"; Flags: dontcopy

[Dirs]
; Settings, database and logs are kept on upgrade and uninstall.
Name: "{#ConfigDir}"; Flags: uninsneveruninstall
Name: "{#DataDir}"; Flags: uninsneveruninstall
Name: "{#DataDir}\logs"; Flags: uninsneveruninstall

[Registry]
; Lets `oeleo` and `oeleo-app` find the shared settings file for every user.
Root: HKLM; Subkey: "SYSTEM\CurrentControlSet\Control\Session Manager\Environment"; ValueType: string; ValueName: "OELEO_CONFIG"; ValueData: "{#ConfigFile}"; Flags: uninsdeletevalue

[Icons]
Name: "{group}\oeleo status page"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m oeleo_app.main --config ""{#ConfigFile}"""; IconFilename: "{app}\oeleo.ico"; WorkingDir: "{#ConfigDir}"
Name: "{group}\oeleo settings folder"; Filename: "{#ConfigDir}"
Name: "{group}\Uninstall oeleo"; Filename: "{uninstallexe}"
Name: "{autodesktop}\oeleo status page"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m oeleo_app.main --config ""{#ConfigFile}"""; IconFilename: "{app}\oeleo.ico"; WorkingDir: "{#ConfigDir}"; Tasks: desktopicon

[Run]
; One transfer pass every 30 minutes. The task runs `oeleo run` with the shared settings.
Filename: "{sys}\schtasks.exe"; Parameters: "/Create /F /TN ""{#TaskName}"" /SC MINUTE /MO 30 /RU SYSTEM /TR ""\""{app}\python\python.exe\"" -m oeleo.cli --config \""{#ConfigFile}\"" run"""; Flags: runhidden; Tasks: scheduledtask; StatusMsg: "Creating scheduled task..."
Filename: "{app}\python\pythonw.exe"; Parameters: "-m oeleo_app.main --config ""{#ConfigFile}"""; WorkingDir: "{#ConfigDir}"; Description: "Open the oeleo status page to check the settings"; Flags: postinstall nowait skipifsilent unchecked

[UninstallRun]
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /F /TN ""{#TaskName}"""; Flags: runhidden; RunOnceId: "DeleteOeleoTask"

[Code]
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
