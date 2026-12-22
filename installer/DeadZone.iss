; Інсталятор Dead Zone (Inno Setup 6 або 7). Збірка: installer\build_installer.bat після dist\build_exe.bat.
; Встановлює для поточного користувача, без прав адміністратора. Версія береться з властивостей Dead Zone.exe.

#ifndef SourceDir
  #define SourceDir "..\dist\Dead Zone"
#endif
#ifndef OutDir
  #define OutDir "..\dist"
#endif
#ifndef ImageDir
  #define ImageDir "..\dist\.wizard_images"
#endif
#define AppName "Dead Zone"
#define AppExe "Dead Zone.exe"
#define AppVersion GetStringFileInfo(SourceDir + "\" + AppExe, "ProductVersion")
#if AppVersion == ""
  #error Dead Zone.exe has no version. Run dist\build_exe.bat first.
#endif

[Setup]
; AppId не змінювати: за ним Windows упізнає встановлену програму під час оновлення
AppId={{7B0E6B52-6A0B-4C0E-9A53-2D4C1F0A8E31}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Fl1x3R
AppPublisherURL=https://github.com/Fl1x3R/Dead-Zone
VersionInfoVersion={#GetVersionNumbersString(SourceDir + "\" + AppExe)}
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\{#AppName}
DisableProgramGroupPage=yes
; Вибрану теку перевіряє й доповнює NextButtonClick: Inno робив би це до того, як додано «Dead Zone»
AllowRootDirectory=yes
DirExistsWarning=no
MinVersion=10.0
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutDir}
OutputBaseFilename=DeadZone-Setup-{#AppVersion}
SetupIconFile=..\netops\assets\ico\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
WizardStyle=modern
; Створює installer\wizard_images.py зі значка програми
WizardSmallImageFile={#ImageDir}\small-*.png
WizardImageFile={#ImageDir}\large-*.png
Compression=lzma2
SolidCompression=yes
ShowLanguageDialog=auto
; Запущену програму закриває Windows Restart Manager
CloseApplications=force
RestartApplications=no

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "uk"; MessagesFile: "compiler:Languages\Ukrainian.isl"

[CustomMessages]
en.StartMenuIcon=Create a &Start menu shortcut
uk.StartMenuIcon=Створити ярлик у меню «&Пуск»
en.NoWriteAccess=Dead Zone cannot be installed in this folder: Windows does not allow writing there without administrator rights.%n%n%1%n%nPlease choose another folder.
uk.NoWriteAccess=Dead Zone не можна встановити в цю теку: Windows не дозволяє записувати туди без прав адміністратора.%n%n%1%n%nВиберіть, будь ласка, іншу теку.
en.OpenNpcap=Open npcap.com (Npcap is optional: it is needed only for real packet capture)
uk.OpenNpcap=Відкрити npcap.com (Npcap необов'язковий: він потрібен лише для справжнього захоплення пакетів)
en.CloseRunning=Dead Zone is running. Close it and continue uninstalling?
uk.CloseRunning=Dead Zone зараз працює. Закрити її й продовжити видалення?
en.CloseFailed=Could not close Dead Zone. Quit it from the tray menu and try again.
uk.CloseFailed=Не вдалося закрити Dead Zone. Вийдіть з неї через меню в треї та спробуйте ще раз.
en.DeleteData=Also delete your Dead Zone data: settings, network history, saved layouts and the saved router password?%n%nThis cannot be undone. Choose "No" if you plan to install Dead Zone again.
uk.DeleteData=Видалити також ваші дані Dead Zone: налаштування, історію мережі, збережені розміщення та збережений пароль роутера?%n%nСкасувати це не можна. Виберіть «Ні», якщо плануєте встановити Dead Zone знову.

[Tasks]
Name: "startmenuicon"; Description: "{cm:StartMenuIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; Файли бібліотек попередньої версії, яких у новій уже немає
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#SourceDir}\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceDir}\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; Оновлення з програми ярликів не створює: інакше повертались би ті, які користувач видалив
; AppUserModelID - той самий, що в netops\__main__.py: інакше на панелі завдань буде дві піктограми
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "deadzone.netops.app.v1"; Tasks: startmenuicon; Check: not IsSelfUpdate
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "deadzone.netops.app.v1"; Tasks: desktopicon; Check: not IsSelfUpdate

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
Filename: "https://npcap.com/#download"; Description: "{cm:OpenNpcap}"; Flags: shellexec nowait postinstall skipifsilent unchecked; Check: not NpcapInstalled

; Оновлення з самої програми (netops\core\updates.py): після нього запустити нову версію
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: IsSelfUpdate

[Code]
const
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';
  RunValue = 'DeadZone';

var
  InnoNextClick: TNotifyEvent;

function IsSelfUpdate: Boolean;
begin
  Result := ExpandConstant('{param:UPDATE|0}') = '1';
end;

{ Програма завжди лежить у власній теці: «C:» чи «D:\Games» стають «C:\Dead Zone», «D:\Games\Dead Zone». }
function OwnFolder(Dir: String): String;
begin
  Result := RemoveBackslashUnlessRoot(Trim(Dir));
  if (Length(Result) = 2) and (Result[2] = ':') then
    Result := Result + '\';
  if (CompareText(ExtractFileName(Result), '{#AppName}') <> 0) and
     not FileExists(AddBackslash(Result) + '{#AppExe}') then
    Result := AddBackslash(Result) + '{#AppName}';
end;

function CanWrite(Dir: String): Boolean;
var
  Existed: Boolean;
  Probe: String;
begin
  Existed := DirExists(Dir);
  Probe := AddBackslash(Dir) + 'write_test.tmp';
  Result := ForceDirectories(Dir) and SaveStringToFile(Probe, 'x', False);
  DeleteFile(Probe);
  if not Existed then
    RemoveDir(Dir);
end;

{ «C:» без косої риски Inno відхиляє ще до NextButtonClick, тому шлях доповнюється в самій кнопці «Далі». }
procedure NextClick(Sender: TObject);
begin
  if WizardForm.CurPageID = wpSelectDir then
    WizardForm.DirEdit.Text := OwnFolder(WizardForm.DirEdit.Text);
  InnoNextClick(Sender);
end;

procedure InitializeWizard;
begin
  InnoNextClick := WizardForm.NextButton.OnClick;
  WizardForm.NextButton.OnClick := @NextClick;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if CurPageID <> wpSelectDir then
    Exit;
  WizardForm.DirEdit.Text := OwnFolder(WizardForm.DirEdit.Text);
  Result := CanWrite(WizardForm.DirEdit.Text);
  if not Result then
    SuppressibleMsgBox(FmtMessage(CustomMessage('NoWriteAccess'), [WizardForm.DirEdit.Text]), mbError, MB_OK, IDOK);
end;

function NpcapInstalled: Boolean;
begin
  Result := RegKeyExists(HKLM32, 'SOFTWARE\Npcap') or RegKeyExists(HKLM64, 'SOFTWARE\Npcap');
end;

{ Процеси саме цієї встановленої копії: портативна чи стара копія з іншої теки не зачіпається. }
function RunningCopies(Terminate: Boolean): Integer;
var
  Locator, Services, Items: Variant;
  Path: String;
  I: Integer;
begin
  Result := 0;
  try
    Path := ExpandConstant('{app}\{#AppExe}');
    StringChangeEx(Path, '\', '\\', True);
    StringChangeEx(Path, '''', '\''', True);
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    Services := Locator.ConnectServer('.', 'root\CIMV2');
    Items := Services.ExecQuery('SELECT * FROM Win32_Process WHERE ExecutablePath = ''' + Path + '''');
    Result := Items.Count;
    if Terminate then
      for I := 0 to Result - 1 do
        Items.ItemIndex(I).Terminate();
  except
    Log('WMI: ' + GetExceptionMessage);
  end;
end;

function InitializeUninstall: Boolean;
var
  I: Integer;
begin
  Result := True;
  if RunningCopies(False) = 0 then
    Exit;
  if SuppressibleMsgBox(CustomMessage('CloseRunning'), mbConfirmation, MB_YESNO, IDYES) <> IDYES then
  begin
    Result := False;
    Exit;
  end;
  RunningCopies(True);
  for I := 1 to 20 do
  begin
    if RunningCopies(False) = 0 then
      Exit;
    Sleep(250);
  end;
  SuppressibleMsgBox(CustomMessage('CloseFailed'), mbError, MB_OK, IDOK);
  Result := False;
end;

procedure DeleteCredential(const Target: String);
var
  Code: Integer;
begin
  Exec(ExpandConstant('{sys}\cmdkey.exe'), '/delete:' + Target, '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Command: String;
begin
  if CurUninstallStep <> usPostUninstall then
    Exit;

  { Автозапуск прибирається, лише якщо він запускав цю копію }
  if RegQueryStringValue(HKCU, RunKey, RunValue, Command) then
    if Pos(Lowercase(ExpandConstant('"{app}\{#AppExe}"')), Lowercase(Command)) = 1 then
      RegDeleteValue(HKCU, RunKey, RunValue);

  { Дані - лише за явною згодою; у тихому режимі вони лишаються }
  if SuppressibleMsgBox(CustomMessage('DeleteData'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then
  begin
    DelTree(ExpandConstant('{userappdata}\DeadZone'), True, True, True);
    DelTree(ExpandConstant('{localappdata}\DeadZone'), True, True, True);
    { Записи netops\config\secret_store.py: keyring тримає їх під назвами «служба» і «ключ@служба» }
    DeleteCredential('DeadZone');
    DeleteCredential('snmp_community@DeadZone');
    DeleteCredential('router_username@DeadZone');
    DeleteCredential('router_password@DeadZone');
  end;
end;
