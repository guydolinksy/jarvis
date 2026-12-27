[Setup]
AppId=JarvisAlfred
AppName=Alfred
AppVersion={#Release}
DefaultDirName={localappdata}\Alfred
PrivilegesRequired=lowest
DisableDirPage=yes
DisableProgramGroupPage=yes
OutputBaseFilename=Alfred-Setup
Compression=lzma2
SolidCompression=yes
UninstallDisplayIcon={app}\Alfred.exe

[Files]
Source: "..\dist\Alfred.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\Alfred"; Filename: "{app}\Alfred.exe"

[Run]
Filename: "{app}\Alfred.exe"; Description: "Open Alfred"; Flags: postinstall nowait skipifsilent

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "JarvisAlfred"; Flags: dontcreatekey uninsdeletevalue
