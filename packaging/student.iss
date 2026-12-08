; «Сынып — Оқушы» орнатқышы (Inno Setup 6)
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{6B0C1E52-3A0B-4F3E-9C1D-53A1B0C0A002}
AppName=Сынып — Оқушы
AppVersion={#AppVersion}
AppPublisher=Сынып
DefaultDirName={autopf}\Synyp
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=Synyp-Oqushy-Setup-{#AppVersion}
SetupIconFile=synyp.ico
UninstallDisplayIcon={app}\synyp_user.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=force

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Messages]
ru.WelcomeLabel2=Бұл бағдарлама оқушы компьютеріне орнатылады. Мұғалім компьютері осы компьютердің экранын көріп, оны басқара алады.%n%nОрнату үшін мұғалім бағдарламасындағы кабинет атауы мен құпиясөзі керек.

[Files]
Source: "..\dist\synyp_student\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[UninstallRun]
Filename: "{app}\synyp_setup.exe"; Parameters: "--uninstall"; Flags: runhidden waituntilterminated; RunOnceId: "SynypUninstall"

[Code]
var
  RoomPage: TInputQueryWizardPage;
  AccountPage: TInputOptionWizardPage;

procedure InitializeWizard;
begin
  RoomPage := CreateInputQueryPage(wpWelcome, 'Кабинет', 'Мұғалім компьютеріндегі «Сынып — Мұғалім» бағдарламасының баптаулары',
    'Мұғалім бағдарламасына жазылған кабинет атауы мен құпиясөзді дәл солай енгізіңіз.');
  RoomPage.Add('Кабинет атауы:', False);
  RoomPage.Add('Кабинет құпиясөзі:', True);
  AccountPage := CreateInputOptionPage(RoomPage.ID, 'Оқушы аккаунты', 'Оқушылар бұл компьютерге қалай кіреді?',
    'Белгілесеңіз, «Oqushy» деген қарапайым аккаунт жасалады, компьютер қосылғанда оған өзі кіреді, ' +
    'ал Диспетчер задач оқушыға жабылады. Оқушылардың өз аккаунттары бар болса, белгілемеңіз.', False, False);
  AccountPage.Add('«Oqushy» аккаунтын жасау және автоматты кіру');
  AccountPage.Values[0] := True;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if CurPageID = RoomPage.ID then
  begin
    if Trim(RoomPage.Values[0]) = '' then
    begin
      MsgBox('Кабинет атауын жазыңыз.', mbError, MB_OK);
      Result := False;
    end
    else if Length(RoomPage.Values[1]) < 6 then
    begin
      MsgBox('Құпиясөз кемінде 6 таңба.', mbError, MB_OK);
      Result := False;
    end;
  end;
end;

function Arg(const S: String): String;
var T: String;
begin
  T := S;
  StringChangeEx(T, '"', '\"', True);
  Result := '"' + T + '"';
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var Code: Integer;
begin
  Exec('schtasks', '/End /TN "Synyp User"', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Exec('schtasks', '/End /TN "Synyp System"', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Exec('taskkill', '/F /IM synyp_user.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Exec('taskkill', '/F /IM synyp_sys.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Result := '';
end;

procedure CurStepChanged(CurStep: TSetupStep);
var Code: Integer; Params: String;
begin
  if CurStep = ssPostInstall then
  begin
    Params := '--room ' + Arg(Trim(RoomPage.Values[0])) + ' --password ' + Arg(RoomPage.Values[1]);
    if AccountPage.Values[0] then Params := Params + ' --student-account';
    if not Exec(ExpandConstant('{app}\synyp_setup.exe'), Params, ExpandConstant('{app}'), SW_HIDE,
                ewWaitUntilTerminated, Code) or (Code <> 0) then
      MsgBox('Баптау аяқталмады. Толығырақ: C:\ProgramData\Synyp\setup.log', mbError, MB_OK)
    else if AccountPage.Values[0] then
      MsgBox('Дайын! Компьютерді қайта қосыңыз — ол «Oqushy» аккаунтына өзі кіреді.' + #13#10#13#10 +
             'Маңызды: өз әкімші аккаунтыңызға құпиясөз қойыңыз, әйтпесе оқушы оған кіріп, бағдарламаны өшіруі мүмкін.',
             mbInformation, MB_OK)
    else
      MsgBox('Дайын! Компьютерді қайта қосыңыз.', mbInformation, MB_OK);
  end;
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo, MemoComponentsInfo,
  MemoGroupInfo, MemoTasksInfo: String): String;
begin
  Result := 'Кабинет: ' + Trim(RoomPage.Values[0]) + NewLine;
  if AccountPage.Values[0] then Result := Result + '«Oqushy» аккаунты: жасалады' + NewLine
  else Result := Result + '«Oqushy» аккаунты: жасалмайды' + NewLine;
end;
