; Инсталлятор FiercyLauncher (Inno Setup 6).  Сборка:  iscc /DAppVersion=1.0.2.10 installer\FiercyLauncher.iss
; Регистрирует приложение в «Параметры → Приложения» (Apps & Features), создаёт ярлыки и деинсталлятор.
; Ставится в профиль пользователя — права администратора не нужны, автообновление работает без UAC.
#ifndef AppVersion
  #define AppVersion "1.0.0.0"
#endif
#define AppName "FiercyLauncher"
#define AppPublisher "Fiercy"
#define AppURL "https://mendi213.github.io/FiercyLauncher/"
#define AppExe "FiercyLauncher.exe"

[Setup]
AppId={{5764C2FA-4BAC-4ADE-9FA0-96302B69F7E0}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
AppUpdatesURL={#AppURL}
VersionInfoVersion={#AppVersion}
VersionInfoCompany={#AppPublisher}
VersionInfoDescription={#AppName} Setup
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\release_assets
OutputBaseFilename=FiercyLauncher-Setup
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
RestartApplications=no
UsePreviousAppDir=yes
#ifdef SignCommand
SignTool=fiercysign $f
SignedUninstaller=yes
#endif

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\FiercyLauncher\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; файлы, добавленные автообновлением, Inno не знает — чистим папку программы целиком
Type: filesandordirs; Name: "{app}"

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    if MsgBox('Удалить также настройки и журналы FiercyLauncher?' + #13#10 +
              'Игровые миры, сборки и папка с играми НЕ будут затронуты.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
    begin
      RegDeleteKeyIncludingSubkeys(HKCU, 'Software\Fiercy');
      DelTree(ExpandConstant('{localappdata}\FiercyLauncherData'), True, True, True);
    end;
  end;
end;
