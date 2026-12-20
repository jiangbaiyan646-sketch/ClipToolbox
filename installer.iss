[Setup]
AppId=ClipToolbox.Windows
AppName=切片工具箱
AppVersion={#Version}
AppPublisher=Nikolayevich Vladimir
AppPublisherURL=https://github.com/jiangbaiyan646-sketch
DefaultDirName={localappdata}\Programs\ClipToolbox
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
DisableDirPage=no
WizardStyle=modern
LicenseFile=LICENSE
SetupIconFile=assets\app.ico
UninstallDisplayIcon={app}\ClipToolbox.exe
OutputDir={#Output}
OutputBaseFilename=ClipToolbox-Setup
Compression=lzma2/fast
SolidCompression=yes
CloseApplications=no
RestartApplications=no
AppMutex=Local\ClipToolboxWindowsV3
ArchitecturesAllowed=x64compatible

[Languages]
Name: "chinesesimp"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Messages]
WizardSelectDir=程序及软件数据位置
SelectDirDesc=选择切片工具箱的安装位置
SelectDirLabel3=软件数据保存在安装位置下的 Data 文件夹中。
ReadyMemoDir=程序及软件数据位置：

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"

[Files]
Source: "{#Output}\ClipToolbox\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[INI]
Filename: "{app}\installed.ini"; Section: "Setup"; Key: "Version"; String: "{#Version}"

[UninstallDelete]
Type: files; Name: "{app}\installed.ini"

[Icons]
Name: "{userdesktop}\切片工具箱"; Filename: "{app}\ClipToolbox.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\ClipToolbox.exe"; Description: "立即启动切片工具箱"; Flags: nowait postinstall skipifsilent

[Code]
var
  Folders: TInputDirWizardPage;
  Existing: Boolean;

procedure InitializeWizard;
begin
  Existing := FileExists(ExpandConstant('{localappdata}\切片工具箱\storage-v3.txt')) and
    FileExists(AddBackslash(WizardDirValue)+'installed.ini');
  Folders := CreateInputDirPage(wpSelectDir,'录制文件位置','选择视频保存位置',
    '完整录播、实时切片和下载完成的回放都将保存到此处。',False,'');
  Folders.Add('录制文件位置');
  Folders.Values[0] := ExpandConstant('{%USERPROFILE}\Videos\切片工具箱');
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := Existing and ((PageID = Folders.ID) or (PageID = wpSelectDir));
end;

function Overlap(A, B: String): Boolean;
begin
  A := Lowercase(AddBackslash(ExpandFileName(A)));
  B := Lowercase(AddBackslash(ExpandFileName(B)));
  Result := (Pos(A,B)=1) or (Pos(B,A)=1);
end;

function NextButtonClick(PageID: Integer): Boolean;
var
  P, R: String;
  Find: TFindRec;
begin
  Result := True;
  if PageID <> Folders.ID then exit;
  if Existing then exit;
  P := AddBackslash(WizardDirValue)+'Data';
  R := Folders.Values[0];
  if (R='') or Overlap(R,WizardDirValue) then begin
    MsgBox('请在程序目录之外选择独立的录制文件夹。',mbError,MB_OK);
    Result := False;
  end else if FindFirst(AddBackslash(P)+'*',Find) then begin
    try
      repeat
        if (Find.Name<>'.') and (Find.Name<>'..') then begin
          MsgBox('此处的 Data 文件夹不为空，请更换程序安装位置。',mbError,MB_OK);
          Result := False;
          break;
        end;
      until not FindNext(Find);
    finally
      FindClose(Find);
    end;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Code: Integer;
  Recording: String;
begin
  Recording := Folders.Values[0];
  if (CurStep=ssPostInstall) and not Existing then
    if not Exec(ExpandConstant('{app}\ClipToolbox.exe'),
       '--configure "' + ExpandConstant('{app}\Data') + '" "' + Recording + '"',
       '',SW_SHOWNORMAL,ewWaitUntilTerminated,Code) or (Code<>0) then
      RaiseException('无法初始化软件数据，请检查目录权限和剩余空间。');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Code: Integer;
  Args: String;
begin
  if CurUninstallStep=usUninstall then begin
    Args := '--remove-data';
    if UninstallSilent then Args := Args+' --quiet';
    if not Exec(ExpandConstant('{app}\ClipToolbox.exe'),Args,'',SW_SHOWNORMAL,
        ewWaitUntilTerminated,Code) or (Code<>0) then Abort;
  end;
end;
