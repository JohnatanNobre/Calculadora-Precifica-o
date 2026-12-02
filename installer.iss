#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{95EC3F5B-C01C-4D0A-8528-60886FA6766C}}
AppName=Forja Nobre 3D
AppVersion={#AppVersion}
AppVerName=Forja Nobre 3D {#AppVersion}
AppPublisher=Forja Nobre 3D
DefaultDirName={localappdata}\Programs\ForjaNobre3D
DefaultGroupName=Forja Nobre 3D
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=dist\installer
OutputBaseFilename=ForjaNobre3D-Setup-{#AppVersion}
SetupIconFile=ForjaNobre3D.ico
UninstallDisplayName=Forja Nobre 3D
UninstallDisplayIcon={app}\ForjaNobre3D.exe
CloseApplications=yes
RestartApplications=no
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "Criar um atalho na área de trabalho"; Flags: unchecked

[Files]
Source: "dist\ForjaNobre3D.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "VERSION"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\Forja Nobre 3D"; Filename: "{app}\ForjaNobre3D.exe"
Name: "{autodesktop}\Forja Nobre 3D"; Filename: "{app}\ForjaNobre3D.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\ForjaNobre3D.exe"; Description: "Abrir Forja Nobre 3D"; Flags: nowait postinstall skipifsilent
