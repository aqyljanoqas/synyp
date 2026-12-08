; «Сынып — Мұғалім» орнатқышы (Inno Setup 6)
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{6B0C1E52-3A0B-4F3E-9C1D-53A1B0C0A001}
AppName=Сынып — Мұғалім
AppVersion={#AppVersion}
AppPublisher=Сынып
DefaultDirName={autopf}\Synyp Teacher
DefaultGroupName=Сынып
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=Synyp-Mugalim-Setup-{#AppVersion}
SetupIconFile=synyp.ico
UninstallDisplayIcon={app}\synyp_teacher.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=force

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Messages]
ru.WelcomeLabel2=Бұл бағдарлама мұғалім компьютеріне орнатылады. Ол кабинеттегі оқушы компьютерлерін басқаруға арналған.%n%nОрнатқаннан кейін кабинет атауы мен құпиясөзін сұрайды — оларды оқушы компьютерлеріне орнатқанда да енгізесіз.

[Files]
Source: "..\dist\synyp_teacher\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autodesktop}\Сынып — Мұғалім"; Filename: "{app}\synyp_teacher.exe"
Name: "{group}\Сынып — Мұғалім"; Filename: "{app}\synyp_teacher.exe"
Name: "{commonstartup}\Сынып — Мұғалім"; Filename: "{app}\synyp_teacher.exe"

[Run]
Filename: "netsh"; Parameters: "advfirewall firewall delete rule name=""Synyp Teacher 8090"""; Flags: runhidden
Filename: "netsh"; Parameters: "advfirewall firewall add rule name=""Synyp Teacher 8090"" dir=in action=allow protocol=TCP localport=8090"; Flags: runhidden
Filename: "{app}\synyp_teacher.exe"; Description: "«Сынып» бағдарламасын қазір ашу"; Flags: nowait postinstall skipifsilent runasoriginaluser

[UninstallRun]
Filename: "taskkill"; Parameters: "/F /IM synyp_teacher.exe"; Flags: runhidden; RunOnceId: "KillTeacher"
Filename: "netsh"; Parameters: "advfirewall firewall delete rule name=""Synyp Teacher 8090"""; Flags: runhidden; RunOnceId: "FwTeacher"

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var Code: Integer;
begin
  Exec('taskkill', '/F /IM synyp_teacher.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Result := '';
end;
