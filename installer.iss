#define AppName "BOOM TOWN VISION"
#define AppExe "BoomTownVision.exe"

[Setup]
AppId={{1F243C19-F09B-40E9-AE36-DA5B225BAAC7}
AppName={#AppName}
AppVersion={#AppVersion}
DefaultDirName={autopf}\BOOM TOWN VISION
DefaultGroupName={#AppName}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
OutputDir=installer-output
OutputBaseFilename=BoomTownVision-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\{#AppExe}

[Files]
Source: "dist\BoomTownVision\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "build\tesseract-setup.exe"; Flags: dontcopy

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"

[Run]
Filename: "{app}\{#AppExe}"; Description: "Launch BOOM TOWN VISION"; Flags: nowait postinstall skipifsilent
Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Flags: nowait runasoriginaluser skipifnotsilent; Check: IsAppUpdate

[Code]
function UpdateSignalPath: String;
var
  I: Integer;
  Prefix: String;
begin
  Result := '';
  Prefix := '/BOOMTOWNUPDATE=';
  for I := 1 to ParamCount do
    if CompareText(Copy(ParamStr(I), 1, Length(Prefix)), Prefix) = 0 then
    begin
      Result := Copy(ParamStr(I), Length(Prefix) + 1, MaxInt);
      exit;
    end;
end;

function IsAppUpdate: Boolean;
begin
  Result := UpdateSignalPath <> '';
end;

function InitializeSetup: Boolean;
var
  SignalPath: String;
begin
  Result := True;
  SignalPath := UpdateSignalPath;
  if SignalPath <> '' then
  begin
    Result := SaveStringToFile(SignalPath + '.tmp', 'approved', False);
    if Result then
      Result := RenameFile(SignalPath + '.tmp', SignalPath);
    if not Result then
      MsgBox('Could not signal that the update was approved.', mbError, MB_OK);
  end;
end;

function TesseractAvailable: Boolean;
begin
  Result := FileExists(ExpandConstant('{commonpf}\Tesseract-OCR\tesseract.exe')) and
    FileExists(ExpandConstant('{commonpf}\Tesseract-OCR\tessdata\eng.traineddata'));
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  Result := '';
  if TesseractAvailable then
    exit;
  ExtractTemporaryFile('tesseract-setup.exe');
  if not Exec(ExpandConstant('{tmp}\tesseract-setup.exe'), '/S', '', SW_HIDE,
    ewWaitUntilTerminated, ResultCode) then
    Result := 'Could not start the Tesseract installer.'
  else if ResultCode <> 0 then
    Result := 'Tesseract installation failed with exit code ' + IntToStr(ResultCode) + '.'
  else if not TesseractAvailable then
    Result := 'Tesseract was installed but its executable or English language data was not found.';
end;
