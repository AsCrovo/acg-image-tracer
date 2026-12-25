; Inno Setup script for ACG Image Tracer PC (Windows x64)
; User data (%LOCALAPPDATA%\AcgImageTracerPC) is strictly preserved across upgrades and uninstalls.

#ifndef AppVersion
  #define AppVersion "1.2.2"
#endif

#ifndef SourceDir
  #define SourceDir "..\dist\AcgImageTracerPC"
#endif

#ifndef OutputDir
  #define OutputDir "..\..\dist"
#endif

#define AppName "ACG Image Tracer PC"
#define AppExeName "AcgImageTracerPC.exe"
#define AppPublisher "AsCrovo"
#define AppURL "https://github.com/AsCrovo/acg-image-tracer"
; NEVER change AppId across versions — Inno Setup relies on it for in-place overwrite upgrades.
#define FixedAppId "{{94B4DCB9-C486-4E41-A993-0978526DEF7D}"

[Setup]
AppId={#FixedAppId}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} v{#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}/issues
AppUpdatesURL={#AppURL}/releases
VersionInfoVersion={#AppVersion}
VersionInfoDescription={#AppName} Setup
VersionInfoProductName={#AppName}
VersionInfoProductVersion={#AppVersion}

; Per-user install by default: no UAC admin prompt, clean overwrite upgrades.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
DefaultDirName={localappdata}\Programs\AcgImageTracerPC
DefaultGroupName={#AppName}
AllowNoIcons=yes
DisableDirPage=no
DisableProgramGroupPage=auto
UsePreviousAppDir=yes

ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

OutputDir={#OutputDir}
OutputBaseFilename=AcgImageTracerPC-v{#AppVersion}-win64-setup
SetupIconFile=..\assets\app_icon.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName}

Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=yes

[Languages]
#if FileExists("ChineseSimplified.isl")
  #define UseChinese 1
  Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"
#elif FileExists(CompilerPath + "Languages\ChineseSimplified.isl")
  #define UseChinese 1
  Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
#else
  #define UseChinese 0
  Name: "english"; MessagesFile: "compiler:Default.isl"
#endif

[CustomMessages]
#if UseChinese
chinesesimplified.CreateDesktopIcon=创建桌面快捷方式(&D)
chinesesimplified.CreateStartMenuIcon=创建开始菜单快捷方式(&M)
chinesesimplified.UninstallProgram=卸载 ACG Image Tracer PC
chinesesimplified.LaunchApp=立即启动 ACG Image Tracer PC
chinesesimplified.DataNotice=用户配置、API Key 与历史记录保存在 %LOCALAPPDATA%\AcgImageTracerPC，覆盖安装或卸载均会完整保留。
#else
english.CreateDesktopIcon=Create a &desktop shortcut
english.CreateStartMenuIcon=Create a Start &Menu shortcut
english.UninstallProgram=Uninstall ACG Image Tracer PC
english.LaunchApp=Launch ACG Image Tracer PC
english.DataNotice=User settings, API keys, and history DB are stored under %LOCALAPPDATA%\AcgImageTracerPC and preserved across upgrades and uninstalls.
#endif

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "startmenuicon"; Description: "{cm:CreateStartMenuIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
; Defense-in-depth exclusions (in addition to build_installer.ps1 privacy audit).
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "pc_config.json,*.db,*.db-wal,*.db-shm,*.sqlite,*.sqlite3,pc_app_error.log,clipboard_cache\*,browser_profile\*,social_browser_profile\*,ascii2d_browser_profile\*,ascii2d_chrome_profile\*,*.env"
; Marker file enables persistent %LOCALAPPDATA%\AcgImageTracerPC storage even for custom install paths.
Source: "installed.marker"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; Tasks: startmenuicon
Name: "{group}\{cm:UninstallProgram}"; Filename: "{uninstallexe}"; Tasks: startmenuicon
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchApp}"; Flags: nowait postinstall skipifsilent

[Code]
procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpFinished then
  begin
    WizardForm.FinishedLabel.Caption :=
      WizardForm.FinishedLabel.Caption + #13#10 + #13#10 +
      ExpandConstant('{cm:DataNotice}');
  end;
end;
