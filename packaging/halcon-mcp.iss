; HALCON Knowledge MCP — Inno Setup 6 安装脚本（M5）
;
; 构建（不要手工改这里）：使用 packaging/build_installer.sh，它负责
;   1) 用 PyInstaller 冻结 Python 应用；
;   2) 用本脚本编译 Setup.exe；
;   3) 审计产物不含 HALCON 受限内容。
;
; 约束（AGENTS.md / docs/installer-security.md）：
;   - 用户自选唯一安装根；所有程序、配置、索引、日志都在该根内；
;   - 只检测 HALCON，不改 HALCON 安装，不改系统环境变量，不写系统 ACL；
;   - 仅按用户在向导中勾选的 Agent 注册全局 MCP；未勾选的 Agent 不触碰；
;   - 不夹带 MVTec 商业组件、示例源码或受限文档（构建时另有审计）；
;   - 升级保留 data/ config/ users/；卸载默认保留数据，需用户明确选择才删除。

#define MyAppName "HALCON Knowledge MCP"
#ifndef MyAppVersion
  #define MyAppVersion "0.4.0"
#endif
#define MyAppExeName "halcon-mcp.exe"
#define MyAppPublisher "HALCON MCP Project"
; 升级识别用稳定 AppId：跨版本必须保持不变，否则会装成两份而不是升级。
#define MyAppId "{{7C1B4F52-9E3B-4A6E-9F1D-2B6C8A5D4E30}"

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\HALCON-MCP
DisableDirPage=no
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=HALCON-MCP-{#MyAppVersion}-Setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
DisableWelcomePage=no
; 机器级安装，需要管理员权限；安装后权限模型属部署环境责任（UNVERIFIED）。
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; 升级沿用用户上次选的安装根，不悄悄换目录。
UsePreviousAppDir=yes
UsePreviousTasks=yes
; 仅在用户选择先卸载时清理服务进程；覆盖升级交由文件占用提示处理。
CloseApplications=no
RestartApplications=no
ChangesEnvironment=no
SetupLogging=yes
UninstallDisplayName={#MyAppName}
UninstallDisplayIcon={app}\{#MyAppExeName}
VersionInfoVersion={#MyAppVersion}
VersionInfoProductName={#MyAppName}
VersionInfoDescription={#MyAppName} Setup

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Dirs]
; 运行期可写目录：全部在安装根内，不在别处另建可写位置。
Name: "{app}\config"
Name: "{app}\data"
Name: "{app}\users"
Name: "{app}\logs"

[InstallDelete]
; 升级时清掉旧的冻结运行时，避免残留过期的 _internal/pyinstaller 文件。
; 只删程序文件，绝不触碰既有 config/ data/ users/。
Type: filesandordirs; Name: "{app}\_internal"

[Files]
; 只安装本项目冻结产物（Python 运行时 + 本项目代码）。HALCON 官方资料不入包。
Source: "..\build\pyinstaller\dist\halcon-mcp\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Run]
; 安装后初始化：发现 HALCON → 写 config.toml → 建索引 → 自检 → 输出接入命令。
; Agent 全局注册**不放在这里**：[Run] 条目拿不到退出码，无法把每条命令的成败
; 写进安装回执。注册改在 [Code] 的 RegisterSelectedAgents 里显式执行。
; 交互式安装必须完成初始化；静默安装按约定跳过客户端接入与初始化。
Filename: "{app}\{#MyAppExeName}"; Parameters: "setup{code:GetHalconArgs}"; \
  StatusMsg: "正在初始化：发现 HALCON、构建知识索引（可能需要 20-40 秒）…"; \
  Flags: waituntilterminated skipifsilent

[UninstallDelete]
; 清理安装期生成的专用 CPython / venv，升级时保留。
Type: filesandordirs; Name: "{app}\runtime"
; 无论是否保留用户数据，都清掉安装器自己生成的文件。
; 本安装根所拥有的客户端 MCP 由卸载期 lifecycle remove 安全清理；其它项目条目保留。
Type: files; Name: "{app}\client-commands.txt"
Type: files; Name: "{app}\agent-registration.txt"
Type: files; Name: "{app}\dsh-manual-servers.json"
Type: files; Name: "{app}\uninstall-registration.txt"
Type: dirifempty; Name: "{app}\logs"
Type: dirifempty; Name: "{app}"

[Code]
const
  MaxRegistryCandidates = 16;
  McpUninstallKey = 'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\'
    + '{7C1B4F52-9E3B-4A6E-9F1D-2B6C8A5D4E30}_is1';

type
  TPreviousInstallation = record
    RootKey: Integer;
    RegistryLabel, DisplayName, Version, Location, UninstallCommand: String;
    Uninstalled: Boolean;
  end;

var
  PreviousInstallations: array of TPreviousInstallation;
  PreviousInstallPage: TInputOptionWizardPage;
  UpgradeReceipt: TStringList;
  HalconPage: TInputDirWizardPage;
  AgentPage: TInputOptionWizardPage;
  DshProfilePage: TInputOptionWizardPage;
  DshHomePath: String;
  DetectedHalconRoot: String;
  DetectedRuntimePython: String;
  RuntimeSetupSucceeded: Boolean;
  RuntimeBootstrapNote: String;
  RegistrationFailures: Integer;
  RegistrationReceiptPath: String;
  UninstallReceipt: TStringList;
  UninstallReceiptPath: String;

{ ---------- 旧版 HALCON MCP：只读检测，显式选择后卸载 ---------- }

function SetEnvironmentVariable(Name, Value: String): Boolean;
  external 'SetEnvironmentVariableW@kernel32.dll stdcall';

procedure RecordUpgrade(const Line: String);
begin
  UpgradeReceipt.Add(Line);
  Log(Line);
end;

procedure DetectPreviousInstallation(RootKey: Integer; const RegistryLabel: String);
var
  Index: Integer;
begin
  if not RegKeyExists(RootKey, McpUninstallKey) then
    Exit;
  Index := GetArrayLength(PreviousInstallations);
  SetArrayLength(PreviousInstallations, Index + 1);
  PreviousInstallations[Index].RootKey := RootKey;
  PreviousInstallations[Index].RegistryLabel := RegistryLabel;
  RegQueryStringValue(RootKey, McpUninstallKey, 'DisplayName',
    PreviousInstallations[Index].DisplayName);
  RegQueryStringValue(RootKey, McpUninstallKey, 'DisplayVersion',
    PreviousInstallations[Index].Version);
  RegQueryStringValue(RootKey, McpUninstallKey, 'InstallLocation',
    PreviousInstallations[Index].Location);
  RegQueryStringValue(RootKey, McpUninstallKey, 'UninstallString',
    PreviousInstallations[Index].UninstallCommand);
  PreviousInstallations[Index].Location :=
    RemoveQuotes(Trim(PreviousInstallations[Index].Location));
  RecordUpgrade('[DETECTED] ' + RegistryLabel + ': '
    + PreviousInstallations[Index].DisplayName
    + '；版本=' + PreviousInstallations[Index].Version
    + '；路径=' + PreviousInstallations[Index].Location
    + '；卸载命令=' + PreviousInstallations[Index].UninstallCommand);
end;

procedure InitializePreviousInstallPage;
var
  Index: Integer;
  Description: String;
begin
  UpgradeReceipt := TStringList.Create;
  RecordUpgrade('# HALCON MCP 旧版本检测与升级回执');
  DetectPreviousInstallation(HKCU32, 'HKCU32');
  DetectPreviousInstallation(HKLM32, 'HKLM32');
  if IsWin64 then
  begin
    DetectPreviousInstallation(HKCU64, 'HKCU64');
    DetectPreviousInstallation(HKLM64, 'HKLM64');
  end;
  if GetArrayLength(PreviousInstallations) = 0 then
  begin
    RecordUpgrade('[INFO] 未检测到现有 HALCON MCP 安装。');
    Exit;
  end;
  if WizardSilent then
    Exit;
  Description := '';
  for Index := 0 to GetArrayLength(PreviousInstallations) - 1 do
    Description := Description + '检测到已安装 HALCON-MCP「'
      + PreviousInstallations[Index].Version + '」于「'
      + PreviousInstallations[Index].Location + '」（'
      + PreviousInstallations[Index].RegistryLabel + '）' + #13#10;
  Description := Description + #13#10
    + '选择先卸载将结束所有 halcon-mcp.exe 及其子进程，并静默卸载旧版本。'
    + '旧安装的数据保留与归属清理沿用其卸载策略。取消勾选则在原目录覆盖升级。';
  PreviousInstallPage := CreateInputOptionPage(wpWelcome,
    '现有 HALCON MCP 安装', '请选择旧版本处理方式', Description, False, False);
  PreviousInstallPage.Add('先卸载现有版本，再安装新版本');
  PreviousInstallPage.Values[0] := True;
end;

function UninstallPreviousInstallation(Index: Integer): String;
var
  Earlier, ExitCode: Integer;
  CommandLine, Location: String;
  Started, AlreadyUninstalled: Boolean;
begin
  Result := '';
  if PreviousInstallations[Index].Uninstalled then
    Exit;
  Location := PreviousInstallations[Index].Location;
  CommandLine := Trim(PreviousInstallations[Index].UninstallCommand);
  if CommandLine = '' then
  begin
    Result := '旧安装缺少 UninstallString：' + Location + '（'
      + PreviousInstallations[Index].RegistryLabel + '）；卸载退出码=未执行。';
    Exit;
  end;
  AlreadyUninstalled := False;
  for Earlier := 0 to Index - 1 do
    if PreviousInstallations[Earlier].Uninstalled and
      (PreviousInstallations[Earlier].UninstallCommand =
        PreviousInstallations[Index].UninstallCommand) then
      AlreadyUninstalled := True;
  if AlreadyUninstalled then
    RecordUpgrade('[INFO] 该卸载命令已成功执行，复核注册表视图：'
      + PreviousInstallations[Index].RegistryLabel + '；卸载退出码=0')
  else
  begin
    ExitCode := -1;
    try
      { > 交由 Inno 解析完整命令行，保留已有参数与带空格的引号路径。 }
      Started := Exec('>', CommandLine + ' /VERYSILENT /SUPPRESSMSGBOXES /NORESTART',
        '', SW_HIDE, ewWaitUntilTerminated, ExitCode);
    except
      Started := False;
    end;
    if not Started then
    begin
      Result := '无法启动旧版本卸载：' + CommandLine + '；安装路径=' + Location
        + '；错误码=' + IntToStr(ExitCode) + '；卸载退出码=未执行。';
      Exit;
    end;
    RecordUpgrade('[UNINSTALL] 已执行卸载；安装路径=' + Location
      + '；命令=' + CommandLine + '；卸载退出码=' + IntToStr(ExitCode));
    if ExitCode <> 0 then
    begin
      Result := '旧版本卸载失败：' + CommandLine + '；安装路径=' + Location
        + '；卸载退出码=' + IntToStr(ExitCode) + '。';
      Exit;
    end;
  end;
  { 静默卸载通常保留 config/data/logs；注册表项消失也可证明卸载完成。 }
  if RegKeyExists(PreviousInstallations[Index].RootKey, McpUninstallKey)
    and ((Location = '') or DirExists(Location)) then
  begin
    Result := '旧版本卸载后仍检测到安装目录与卸载键：' + Location + '（'
      + PreviousInstallations[Index].RegistryLabel + '）；卸载退出码=0。';
    Exit;
  end;
  PreviousInstallations[Index].Uninstalled := True;
  RecordUpgrade('[OK] 旧安装目录或卸载键已消失：' + Location + '（'
    + PreviousInstallations[Index].RegistryLabel + '）');
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Index, ExitCode: Integer;
  Started: Boolean;
begin
  Result := '';
  if WizardSilent then
  begin
    RecordUpgrade('[SKIPPED] 静默安装：沿用覆盖安装；已执行卸载=否；'
      + '进程清理=未执行；卸载退出码=未执行。');
    Exit;
  end;
  if PreviousInstallPage = nil then
  begin
    RecordUpgrade('[SKIPPED] 无旧版本；已执行卸载=否；'
      + '进程清理=未执行；卸载退出码=未执行。');
    Exit;
  end;
  if not PreviousInstallPage.Values[0] then
  begin
    RecordUpgrade('[SKIPPED] 用户选择覆盖升级；已执行卸载=否；'
      + '进程清理=未执行；卸载退出码=未执行。');
    Exit;
  end;
  RecordUpgrade('[INFO] 用户选择先卸载现有版本，再安装新版本。');
  ExitCode := -1;
  try
    Started := Exec(ExpandConstant('{sys}\taskkill.exe'),
      '/F /IM halcon-mcp.exe /T', '', SW_HIDE, ewWaitUntilTerminated, ExitCode);
  except
    Started := False;
  end;
  if Started and ((ExitCode = 0) or (ExitCode = 128)) then
  begin
    if ExitCode = 0 then
      RecordUpgrade('[OK] 进程清理完成：halcon-mcp.exe 及子进程；taskkill exit=0')
    else
      RecordUpgrade('[OK] 进程清理：无匹配进程；taskkill exit=128');
  end
  else
  begin
    Result := '清理 halcon-mcp.exe 进程失败，已停止安装；taskkill 错误/退出码='
      + IntToStr(ExitCode) + '；已执行卸载=否；卸载退出码=未执行。';
    RecordUpgrade('[FAILED] ' + Result);
    Exit;
  end;
  for Index := 0 to GetArrayLength(PreviousInstallations) - 1 do
  begin
    Result := UninstallPreviousInstallation(Index);
    if Result <> '' then
    begin
      RecordUpgrade('[FAILED] ' + Result);
      Exit;
    end;
  end;
end;

{ ---------- HALCON 发现（只读：环境变量 + 卸载注册表项） ---------- }

function VersionAtLeast2011(const Value: String): Boolean;
var
  Remaining, Part: String;
  DotPosition, ComponentCount, I, Major, Minor, Component: Integer;
begin
  Result := False;
  Remaining := Trim(Value);
  if (Length(Remaining) > 0) and (Remaining[1] = #$FEFF) then
    Delete(Remaining, 1, 1);
  Remaining := Trim(Remaining);
  ComponentCount := 0;
  Major := -1;
  Minor := -1;
  while Remaining <> '' do
  begin
    Inc(ComponentCount);
    if ComponentCount > 4 then
      Exit;
    DotPosition := Pos('.', Remaining);
    if (DotPosition > 0) and (DotPosition = Length(Remaining)) then
      Exit;
    if DotPosition > 0 then
    begin
      Part := Copy(Remaining, 1, DotPosition - 1);
      Delete(Remaining, 1, DotPosition);
    end
    else
    begin
      Part := Remaining;
      Remaining := '';
    end;
    if Part = '' then
      Exit;
    for I := 1 to Length(Part) do
      if (Part[I] < '0') or (Part[I] > '9') then
        Exit;
    Component := StrToIntDef(Part, -1);
    if Component < 0 then
      Exit;
    if ComponentCount = 1 then
      Major := Component
    else if ComponentCount = 2 then
      Minor := Component;
  end;
  Result := (ComponentCount >= 2) and
    ((Major > 20) or ((Major = 20) and (Minor >= 11)));
end;

function LooksLikeHalcon(const Root: String): Boolean;
var
  VersionFile: String;
  Lines: TArrayOfString;
begin
  Result := False;
  if (Root = '') or (not DirExists(Root)) then
    Exit;
  VersionFile := AddBackslash(Root) + 'version.txt';
  if not FileExists(VersionFile) or not LoadStringsFromFile(VersionFile, Lines) then
    Exit;
  if (GetArrayLength(Lines) = 0) or (not VersionAtLeast2011(Lines[0])) then
    Exit;
  Result := DirExists(AddBackslash(Root) + 'bin\x64-win64') and
    DirExists(AddBackslash(Root) + 'doc');
end;

function VersionComponent(const Value: String; ComponentIndex: Integer): Integer;
var
  Remaining, Part: String;
  DotPosition, I: Integer;
begin
  Result := 0;
  Remaining := Trim(Value);
  if (Length(Remaining) > 0) and (Remaining[1] = #$FEFF) then
    Delete(Remaining, 1, 1);
  for I := 1 to ComponentIndex do
  begin
    DotPosition := Pos('.', Remaining);
    if (DotPosition = 0) and (I < ComponentIndex) then
    begin
      Result := 0;
      Exit;
    end;
    if DotPosition > 0 then
    begin
      Part := Copy(Remaining, 1, DotPosition - 1);
      Delete(Remaining, 1, DotPosition);
    end
    else
    begin
      Part := Remaining;
      Remaining := '';
    end;
  end;
  Result := StrToIntDef(Part, 0);
end;

function CompareHalconVersions(const Left, Right: String): Integer;
var
  I, LeftPart, RightPart: Integer;
begin
  for I := 1 to 4 do
  begin
    LeftPart := VersionComponent(Left, I);
    RightPart := VersionComponent(Right, I);
    if LeftPart > RightPart then
    begin
      Result := 1;
      Exit;
    end;
    if LeftPart < RightPart then
    begin
      Result := -1;
      Exit;
    end;
  end;
  Result := 0;
end;

function TryRegistryKey(RootKey: Integer; const SubKey: String; var Found: String): Boolean;
var
  Names, Lines: TArrayOfString;
  I: Integer;
  DisplayName, Location, FullKey, CandidateVersion, BestVersion: String;
begin
  Result := False;
  BestVersion := '';
  Found := '';
  if not RegGetSubkeyNames(RootKey, SubKey, Names) then
    Exit;
  for I := 0 to GetArrayLength(Names) - 1 do
  begin
    FullKey := SubKey + '\' + Names[I];
    if not RegQueryStringValue(RootKey, FullKey, 'DisplayName', DisplayName) then
      Continue;
    if (Pos('HALCON', Uppercase(DisplayName)) = 0)
      or (Pos('HALCON KNOWLEDGE MCP', Uppercase(DisplayName)) > 0) then
      Continue;
    if not RegQueryStringValue(RootKey, FullKey, 'InstallLocation', Location) then
      Continue;
    Location := RemoveQuotes(Trim(Location));
    if not LooksLikeHalcon(Location) then
      Continue;
    if not LoadStringsFromFile(AddBackslash(Location) + 'version.txt', Lines) then
      Continue;
    if GetArrayLength(Lines) = 0 then
      Continue;
    CandidateVersion := Trim(Lines[0]);
    if (Length(CandidateVersion) > 0) and (CandidateVersion[1] = #$FEFF) then
      Delete(CandidateVersion, 1, 1);
    if (BestVersion = '') or (CompareHalconVersions(CandidateVersion, BestVersion) > 0) then
    begin
      BestVersion := CandidateVersion;
      Found := Location;
    end;
  end;
  Result := Found <> '';
end;

function DetectHalconRoot: String;
var
  EnvValue, Found, BestFound, BestVersion, CandidateVersion: String;
  Lines: TArrayOfString;
begin
  Result := '';
  { 1) HALCONROOT 环境变量（只作为候选，必须经 version.txt 验证）。 }
  EnvValue := Trim(GetEnv('HALCONROOT'));
  if LooksLikeHalcon(EnvValue) then
  begin
    Result := EnvValue;
    Exit;
  end;
  { 2) 从全部卸载注册表视图中选最高 HALCON 版本。 }
  BestFound := '';
  BestVersion := '';
  Found := '';
  if TryRegistryKey(HKEY_LOCAL_MACHINE,
       'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall', Found) then
  begin
    if LoadStringsFromFile(AddBackslash(Found) + 'version.txt', Lines) then
      if GetArrayLength(Lines) > 0 then
      begin
        BestFound := Found;
        BestVersion := Trim(Lines[0]);
      end;
  end;
  Found := '';
  if TryRegistryKey(HKEY_LOCAL_MACHINE,
       'SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall', Found) then
  begin
    if LoadStringsFromFile(AddBackslash(Found) + 'version.txt', Lines) then
      if GetArrayLength(Lines) > 0 then
      begin
        CandidateVersion := Trim(Lines[0]);
        if (BestFound = '') or (CompareHalconVersions(CandidateVersion, BestVersion) > 0) then
        begin
          BestFound := Found;
          BestVersion := CandidateVersion;
        end;
      end;
  end;
  Found := '';
  if TryRegistryKey(HKEY_CURRENT_USER,
       'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall', Found) then
  begin
    if LoadStringsFromFile(AddBackslash(Found) + 'version.txt', Lines) then
      if GetArrayLength(Lines) > 0 then
      begin
        CandidateVersion := Trim(Lines[0]);
        if (BestFound = '') or (CompareHalconVersions(CandidateVersion, BestVersion) > 0) then
          BestFound := Found;
      end;
  end;
  Result := BestFound;
end;

function AddPythonCandidate(const Args, Candidate: String): String;
var
  Option: String;
begin
  Result := Args;
  if not FileExists(Candidate) then
    Exit;
  Option := ' --python-candidate "' + Candidate + '"';
  if Pos(Option, Args) = 0 then
    Result := Args + Option;
end;

function RuntimePythonCandidateArgs: String;
var
  EnvValue, Candidate, Base: String;
  Version: Integer;
begin
  Result := '';
  EnvValue := Trim(GetEnv('HALCON_MCP_RUNTIME_PYTHON'));
  Result := AddPythonCandidate(Result, EnvValue);
  Candidate := AddBackslash(ExpandConstant('{src}')) +
    '.venv-runtime\Scripts\python.exe';
  Result := AddPythonCandidate(Result, Candidate);
  Base := Trim(GetEnv('LOCALAPPDATA'));
  if Base <> '' then
  begin
    for Version := 312 downto 311 do
    begin
      Candidate := AddBackslash(Base) + 'Programs\Python\Python' +
        IntToStr(Version) + '\python.exe';
      Result := AddPythonCandidate(Result, Candidate);
    end;
    for Version := 313 downto 38 do
      if (Version <> 312) and (Version <> 311) then
      begin
        Candidate := AddBackslash(Base) + 'Programs\Python\Python' +
          IntToStr(Version) + '\python.exe';
        Result := AddPythonCandidate(Result, Candidate);
      end;
  end;
  Base := Trim(GetEnv('ProgramFiles'));
  if Base <> '' then
  begin
    for Version := 312 downto 311 do
    begin
      Candidate := AddBackslash(Base) + 'Python' + IntToStr(Version) +
        '\python.exe';
      Result := AddPythonCandidate(Result, Candidate);
    end;
    for Version := 313 downto 38 do
      if (Version <> 312) and (Version <> 311) then
      begin
        Candidate := AddBackslash(Base) + 'Python' + IntToStr(Version) +
          '\python.exe';
        Result := AddPythonCandidate(Result, Candidate);
      end;
  end;
end;

{ ---------- 向导页：HALCON 安装根 ---------- }

function DshProfileName(Index: Integer): String;
begin
  case Index of
    0: Result := 'web';
    1: Result := 'desktop';
    2: Result := 'headless';
    3: Result := 'dsh-tui';
  else
    Result := '';
  end;
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (DshProfilePage <> nil) and (PageID = DshProfilePage.ID)
    and (not AgentPage.Values[2]);
end;

procedure InitializeWizard;
var
  AgentAfterPage: Integer;
  ProfileIndex, ExistingCount, OnlyIndex: Integer;
begin
  RegistrationFailures := 0;
  RegistrationReceiptPath := '';
  InitializePreviousInstallPage;
  DetectedHalconRoot := DetectHalconRoot;
  HalconPage := CreateInputDirPage(wpSelectDir,
    'HALCON 安装位置',
    '请确认 HALCON 的安装根目录（version.txt 版本不低于 20.11，且含 bin/doc 目录）。',
    '安装程序用它构建本地知识索引。留空则在安装完成后提示手动指定；' +
    'HALCON 安装内容只会被只读访问，不会被修改。',
    False, '');
  HalconPage.Add('HALCON 安装根：');
  if DetectedHalconRoot <> '' then
    HalconPage.Values[0] := DetectedHalconRoot;
  DetectedRuntimePython := '';
  AgentAfterPage := HalconPage.ID;
  AgentPage := CreateInputOptionPage(AgentAfterPage,
    '全局 MCP 注册',
    '选择要接入 HALCON MCP 的 Agent',
    '可以同时勾选多个 Agent。安装器将注册 halcon（知识服务）与'
    + ' halcon-runtime（执行服务，取决于 Runtime 引导结果），并更新 HALCON MCP 指导区块。'
    + ' DeepSeek Harness 使用官方 MCP Client 自动接入（要求 DSH 0.2.0 及以上）。'
    + ' 未勾选的 Agent 保持不变；静默安装不修改客户端配置。',
    False, False);
  { Exclusive=False：显示多个独立复选框；True 会变成只能选一个的单选按钮。 }
  AgentPage.Add('Codex');
  AgentPage.Add('Claude Code');
  AgentPage.Add('DeepSeek Harness');
  AgentPage.Add('Antigravity');
  { 四项默认均不选；保留显式初始化，防止后续界面重构意外改变默认值。 }
  AgentPage.Values[0] := False;
  AgentPage.Values[1] := False;
  AgentPage.Values[2] := False;
  AgentPage.Values[3] := False;

  DshHomePath := Trim(GetEnv('DSH_HOME'));
  if DshHomePath = '' then
    DshHomePath := AddBackslash(GetEnv('USERPROFILE')) + '.dsh';
  DshProfilePage := CreateInputOptionPage(AgentPage.ID,
    'DeepSeek Harness Profile',
    '选择要安装 HALCON MCP 的 DSH Profile',
    '只向选中的现有 Profile 注册 MCP。四种 Profile 相互独立；'
    + '全局 AGENTS.md 只写一次。若同时有多个 Profile，请按实际需要勾选。',
    False, False);
  DshProfilePage.Add('web');
  DshProfilePage.Add('desktop');
  DshProfilePage.Add('headless');
  DshProfilePage.Add('dsh-tui');
  ExistingCount := 0;
  OnlyIndex := -1;
  for ProfileIndex := 0 to 3 do
  begin
    DshProfilePage.Values[ProfileIndex] := False;
    if FileExists(AddBackslash(DshHomePath) + 'profiles\'
      + DshProfileName(ProfileIndex) + '\package.json') then
    begin
      ExistingCount := ExistingCount + 1;
      OnlyIndex := ProfileIndex;
    end;
  end;
  { 唯一已初始化 Profile 自动选择；多个 Profile 交由用户明确勾选。 }
  if ExistingCount = 1 then
    DshProfilePage.Values[OnlyIndex] := True;
end;

{ Win32_Process 能区分 node.exe 启动的 DSH/Claude 与其它 Node 服务。
  返回位掩码：1 Codex；2 Claude Code；4 DSH；8 Antigravity；16 查询失败。
  不结束任何进程，仅阻止安装时修改正在运行的所选客户端。 }
function RunningAgentMask: Integer;
var
  Script, Params: String;
  ExitCode: Integer;
  Started: Boolean;
begin
  Script := '$ErrorActionPreference=''Stop'';$mask=0;try{'
    + '$items=Get-CimInstance Win32_Process -ErrorAction Stop;'
    + 'foreach($p in $items){'
    + '$n=([string]$p.Name).ToLowerInvariant();'
    + '$c=([string]$p.CommandLine).ToLowerInvariant().Replace(''/'',''\'');'
    + '$js=($n -eq ''node.exe'' -or $n -eq ''bun.exe'');'
    + 'if($n -eq ''codex.exe'' -or ($js -and $c.Contains(''\@openai\codex\''))){$mask=$mask -bor 1};'
    + 'if($n -eq ''claude.exe'' -or ($js -and $c.Contains(''\@anthropic-ai\claude-code\''))){$mask=$mask -bor 2};'
    + 'if($n -eq ''dsh.exe'' -or $n -eq ''deepseek harness.exe'' -or '
    + '($js -and $c.Contains(''\@deepseek-ai\dsh\''))){$mask=$mask -bor 4};'
    + 'if($n -eq ''agy.exe'' -or $n -eq ''antigravity.exe''){$mask=$mask -bor 8};'
    + '};exit $mask}catch{exit 16}';
  Params := '-NoProfile -NonInteractive -Command "' + Script + '"';
  ExitCode := -1;
  try
    Started := Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
      Params, '', SW_HIDE, ewWaitUntilTerminated, ExitCode);
  except
    Started := False;
  end;
  if Started and (ExitCode >= 0) and (ExitCode <= 15) then
    Result := ExitCode
  else
    Result := 16;
end;

{ 在用户环境中从 PATH、Desktop 默认目录或卸载注册信息发现 DSH CLI；
  18=未找到，19=启动失败，20=输出非法，21=版本低于 0.2.0。
  仅校验版本，不启动 DSH Host，不修改系统 PATH。 }
function DshVersionPreflightCode: Integer;
var
  Script, Params: String;
  ExitCode: Integer;
  Started: Boolean;
begin
  Script := '$ErrorActionPreference=''Stop'';'
    + '$d=Get-Command dsh.cmd -ErrorAction SilentlyContinue;'
    + 'if(-not $d){$d=Get-Command dsh.exe -ErrorAction SilentlyContinue};'
    + 'if(-not $d){$d=Get-Command dsh -ErrorAction SilentlyContinue};'
    + 'if(-not $d){'
    + '$roots=@();'
    + 'if($env:LOCALAPPDATA){'
    + '$roots+=(Join-Path $env:LOCALAPPDATA ''Programs\DeepSeek Harness'');'
    + '$roots+=(Join-Path $env:LOCALAPPDATA ''Programs\DeepSeekHarness'')};'
    + '$regPaths=@(''HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*'','
    + '''HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*'','
    + '''HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*'');'
    + 'foreach($reg in $regPaths){'
    + 'foreach($item in @(Get-ItemProperty -Path $reg -ErrorAction SilentlyContinue)){'
    + '$name=([string]$item.DisplayName -replace '' '','''');'
    + 'if($name -match ''(?i)^deepseekharness''){'
    + 'if($item.InstallLocation){$roots+=([string]$item.InstallLocation).Trim([char]34)};'
    + 'if($item.DisplayIcon){'
    + '$icon=([string]$item.DisplayIcon).Split('','')[0].Trim([char]34);'
    + 'if($icon){$roots+=(Split-Path -Path $icon -Parent)}}}}};'
    + 'foreach($root in $roots){'
    + '$candidate=Join-Path $root ''resources\runtime\cli\bin\dsh.cmd'';'
    + 'if(Test-Path -LiteralPath $candidate -PathType Leaf){'
    + '$d=[pscustomobject]@{Source=$candidate};break}}};'
    + 'if(-not $d){exit 18};'
    + 'try{$v=& $d.Source --version}catch{exit 19};'
    + 'if($LASTEXITCODE -ne 0){exit 19};'
    + '$m=[regex]::Match(([string]$v).Trim(),''^(\d+)\.(\d+)\.(\d+)(?:[-+].+)?$'');'
    + 'if(-not $m.Success){exit 20};'
    + '$a=[int]$m.Groups[1].Value;$b=[int]$m.Groups[2].Value;'
    + 'if($a -eq 0 -and $b -lt 2){exit 21};exit 0';
  Params := '-NoProfile -NonInteractive -Command "' + Script + '"';
  ExitCode := -1;
  try
    Started := ExecAsOriginalUser(
      ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
      Params, '', SW_HIDE, ewWaitUntilTerminated, ExitCode);
  except
    Started := False;
  end;
  if Started then
    Result := ExitCode
  else
    Result := 19;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Value, RunningList, Name: String;
  Mask, DshCheck, Index, Selected: Integer;
begin
  Result := True;
  if CurPageID = HalconPage.ID then
  begin
    Value := Trim(HalconPage.Values[0]);
    if (Value = '') or (not LooksLikeHalcon(Value)) then
    begin
      MsgBox('必须指定 HALCON 20.11 或更高版本的安装根（含可解析 version.txt 与 bin/doc 目录）。'
        + #13#10 + '该目录缺失、为空或版本低于官方 Python 绑定支持范围。',
        mbError, MB_OK);
      Result := False;
    end;
  end;
  if (CurPageID = AgentPage.ID) and (not WizardSilent) then
  begin
    if AgentPage.Values[0] or AgentPage.Values[1] or AgentPage.Values[2] or AgentPage.Values[3] then
    begin
      Mask := RunningAgentMask;
      if Mask = 16 then
      begin
        MsgBox('无法检查 Codex / Claude Code / DeepSeek Harness / Antigravity 的进程状态。'
          + #13#10 + '请检查 Windows Management Instrumentation 服务后重试。',
          mbError, MB_OK);
        Result := False;
        Exit;
      end;
      RunningList := '';
      if AgentPage.Values[0] and ((Mask and 1) <> 0) then
        RunningList := RunningList + 'Codex' + #13#10;
      if AgentPage.Values[1] and ((Mask and 2) <> 0) then
        RunningList := RunningList + 'Claude Code' + #13#10;
      if AgentPage.Values[2] and ((Mask and 4) <> 0) then
        RunningList := RunningList + 'DeepSeek Harness' + #13#10;
      if AgentPage.Values[3] and ((Mask and 8) <> 0) then
        RunningList := RunningList + 'Antigravity' + #13#10;
      if RunningList <> '' then
      begin
        MsgBox('以下已选 Agent 正在运行，请完全退出后再安装：'
          + #13#10#13#10 + RunningList + #13#10
          + '包括相关后台进程。关闭后再次点击“下一步”即可重新检测。',
          mbError, MB_OK);
        Result := False;
        Exit;
      end;
      if AgentPage.Values[2] then
      begin
        DshCheck := DshVersionPreflightCode;
        if DshCheck <> 0 then
        begin
          case DshCheck of
            18: Value := '未找到 dsh 命令。请确认 DeepSeek Harness Desktop 已安装，或通过桌面端将 CLI 加入 PATH。';
            21: Value := 'DSH 版本低于 0.2.0，请升级 DeepSeek Harness 后重试。';
          else
            Value := '无法检查 DSH 版本（诊断码 '
              + IntToStr(DshCheck) + '），请运行 dsh --version 确认。';
          end;
          MsgBox(Value, mbError, MB_OK);
          Result := False;
          Exit;
        end;
      end;
    end;
  end;
  if (CurPageID = DshProfilePage.ID) and (not WizardSilent) then
  begin
    Selected := 0;
    for Index := 0 to 3 do
    begin
      if DshProfilePage.Values[Index] then
      begin
        Selected := Selected + 1;
        Name := DshProfileName(Index);
        if not FileExists(AddBackslash(DshHomePath) + 'profiles\'
          + Name + '\package.json') then
        begin
          MsgBox('DSH Profile 未初始化：' + Name + #13#10
            + '请先启动该 DSH 环境并创建 Profile，然后重新选择。',
            mbError, MB_OK);
          Result := False;
          Exit;
        end;
      end;
    end;
    if Selected = 0 then
    begin
      MsgBox('至少选择一个现有 DSH Profile。', mbError, MB_OK);
      Result := False;
      Exit;
    end;
  end;
end;

function TrimTrailingBackslash(Value: String): String;
begin
  { Windows 命令行里 "C:\path\" 的尾部反斜杠会转义收尾引号，子进程收到的路径
    变成 C:\path"，发现必然失败。这里统一去掉尾部反斜杠（保留盘符根 C:\）。 }
  Result := Value;
  while (Length(Result) > 3) and (Result[Length(Result)] = '\') do
    Delete(Result, Length(Result), 1);
end;

function GetHalconArgs(Param: String): String;
var
  Value: String;
begin
  Value := TrimTrailingBackslash(Trim(HalconPage.Values[0]));
  if Value = '' then
    Result := ''
  else
    Result := ' --halcon-root "' + Value + '"';
end;

{ ---------- 接入命令：Knowledge 与 Runtime 共用同一 exe，只差启动参数 ---------- }

function ExePath: String;
begin
  Result := ExpandConstant('{app}\{#MyAppExeName}');
end;

function RuntimePythonEnvArg(const Prefix: String): String;
var
  Value: String;
begin
  Value := DetectedRuntimePython;
  if Value = '' then
    Result := ''
  else
    Result := ' ' + Prefix + ' "HALCON_MCP_RUNTIME_PYTHON=' + Value + '"';
end;

function ReadBootstrapPython(var Python: String): Boolean;
var
  ReceiptPath, RuntimePythonPath, OutputPath, Script, Params: String;
  Lines: TArrayOfString;
  ResultCode: Integer;
  Started: Boolean;
begin
  Result := False;
  Python := '';
  RuntimePythonPath := ExpandConstant('{app}\runtime\runtime-python.txt');
  if LoadStringsFromFile(RuntimePythonPath, Lines) then
    if GetArrayLength(Lines) > 0 then
    begin
      Python := Trim(Lines[0]);
      if (Python <> '') and (Python[1] = #$FEFF) then
        Delete(Python, 1, 1);
      if (Python <> '') and FileExists(Python) then
      begin
        Result := True;
        Exit;
      end;
    end;
  Python := '';
  ReceiptPath := ExpandConstant('{app}\runtime\bootstrap-result.json');
  OutputPath := ExpandConstant('{tmp}\halcon-runtime-python.txt');
  DeleteFile(OutputPath);
  StringChangeEx(ReceiptPath, '''', '''''', True);
  StringChangeEx(OutputPath, '''', '''''', True);
  Script := '$ErrorActionPreference=''Stop'';'
    + '$j=Get-Content -LiteralPath ''' + ReceiptPath
    + ''' -Raw -Encoding UTF8|ConvertFrom-Json;'
    + 'if($null -eq $j -or $j -is [string] -or $j -is [System.Array] -or '
    + '$j.ok -ne $true -or $j.python -isnot [string]){exit 2};'
    + '[System.IO.File]::WriteAllText(''' + OutputPath
    + ''',[string]$j.python,[System.Text.UTF8Encoding]::new($true))';
  Params := '-NoProfile -NonInteractive -Command "' + Script + '"';
  ResultCode := -1;
  try
    Started := Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
      Params, '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  except
    Started := False;
  end;
  if Started and (ResultCode = 0) and LoadStringsFromFile(OutputPath, Lines)
    and (GetArrayLength(Lines) > 0) then
  begin
    Python := Trim(Lines[0]);
    if (Python <> '') and (Python[1] = #$FEFF) then
      Delete(Python, 1, 1);
    Result := (Python <> '') and FileExists(Python);
  end;
  DeleteFile(OutputPath);
end;


{ Runtime is registered only after a real HDevelop bootstrap and execution gate. }
function BootstrapRuntime: Boolean;
var
  ResultCode: Integer;
  CommandLine, Value: String;
begin
  Result := False;
  RuntimeBootstrapNote := '';
  if WizardSilent then
  begin
    RuntimeBootstrapNote := '静默安装：可手动执行 runtime bootstrap';
    Exit;
  end;
  Value := TrimTrailingBackslash(Trim(HalconPage.Values[0]));
  if Value = '' then
  begin
    RuntimeBootstrapNote := '缺少 HALCON 安装根';
    Exit;
  end;
  CommandLine := 'runtime bootstrap --halcon-root "' + Value + '"'
    + RuntimePythonCandidateArgs;
  ResultCode := -1;
  try
    Result := Exec(ExePath, CommandLine, ExpandConstant('{app}'),
      SW_HIDE, ewWaitUntilTerminated, ResultCode);
  except
    Result := False;
  end;
  if Result and (ResultCode = 0) then
  begin
    Result := ReadBootstrapPython(DetectedRuntimePython);
  end
  else
    Result := False;
  if Result then
    RuntimeBootstrapNote := 'Runtime 自检通过：' + DetectedRuntimePython
  else
  begin
    DetectedRuntimePython := '';
    RuntimeBootstrapNote := 'Runtime 引导失败 (exit='
      + IntToStr(ResultCode) + ')，详见 '
      + ExpandConstant('{app}\runtime\bootstrap-result.json');
  end;
end;

function CodexKnowledgeCommand: String;
begin
  Result := 'codex mcp add halcon' + RuntimePythonEnvArg('--env')
    + ' -- "' + ExePath + '" serve';
end;

function CodexRuntimeCommand: String;
begin
  Result := 'codex mcp add halcon-runtime' + RuntimePythonEnvArg('--env')
    + ' -- "' + ExePath + '" runtime serve';
end;

function ClaudeKnowledgeCommand: String;
begin
  Result := 'claude mcp add --transport stdio --scope user halcon'
    + RuntimePythonEnvArg('-e') + ' -- "' + ExePath + '" serve';
end;

function ClaudeRuntimeCommand: String;
begin
  Result := 'claude mcp add --transport stdio --scope user halcon-runtime'
    + RuntimePythonEnvArg('-e') + ' -- "' + ExePath + '" runtime serve';
end;

function ManualCommands: String;
begin
  Result :=
    CodexKnowledgeCommand + #13#10 +
    CodexRuntimeCommand + #13#10 +
    ClaudeKnowledgeCommand + #13#10 +
    ClaudeRuntimeCommand + #13#10 +
    'agy mcp add halcon "' + ExePath + '" serve' + #13#10 +
    'agy mcp add' + RuntimePythonEnvArg('--env')
      + ' halcon-runtime "' + ExePath + '" runtime serve';
end;

function AgentSelected(Index: Integer): Boolean;
begin
  Result := (AgentPage <> nil) and AgentPage.Values[Index];
end;

{ 静默安装不猜测 Agent：无人值守安装绝不修改客户端配置（Story 19）。 }
function ShouldRegisterCodex: Boolean;
begin
  Result := (not WizardSilent) and AgentSelected(0);
end;

function ShouldRegisterClaude: Boolean;
begin
  Result := (not WizardSilent) and AgentSelected(1);
end;

function ShouldRegisterDsh: Boolean;
begin
  Result := (not WizardSilent) and AgentSelected(2);
end;

function YesNo(Value: Boolean): String;
begin
  if Value then Result := '是' else Result := '否';
end;

procedure WriteClientCommandsFile;
var
  Lines: TStringList;
  Path: String;
begin
  Path := ExpandConstant('{app}\client-commands.txt');
  Lines := TStringList.Create;
  try
    Lines.Add('# HALCON MCP — 接入命令（halcon=知识服务，halcon-runtime=执行服务）');
    Lines.Add('# 安装器按向导勾选注册 Agent；下列命令可用于复核或手动重试。');
    Lines.Add(ManualCommands);
    Lines.Add('# 指导文件重试命令（按选中的 Agent 执行）：');
    Lines.Add('"' + ExePath + '" guidance install --client codex');
    Lines.Add('"' + ExePath + '" guidance install --client claude');
    Lines.Add('# DSH >=0.2.0：按当前使用的 Profile 独立注册，确保对应 Host 已退出。');
    Lines.Add('# 可选 Profile：web / desktop / headless / dsh-tui。');
    Lines.Add('"' + ExePath + '" --home "' + ExpandConstant('{app}')
      + '" lifecycle dsh-sync --dsh-profile <Profile>'
      + ' --dsh-home "' + DshHomePath + '"');
    if RuntimeSetupSucceeded and (DetectedRuntimePython <> '') then
      Lines.Add('# Runtime 通过时，以上命令追加：--runtime-python "'
        + DetectedRuntimePython + '"');
    Lines.Add('"' + ExePath + '" guidance install --client dsh');
    Lines.Add('# Antigravity 桌面端及 CLI：关闭客户端后统一同步；仅 Knowledge 时省略 Runtime 参数。');
    if RuntimeSetupSucceeded and (DetectedRuntimePython <> '') then
      Lines.Add('"' + ExePath + '" --home "' + ExpandConstant('{app}')
        + '" lifecycle sync --client antigravity --runtime-python "' + DetectedRuntimePython + '"')
    else
      Lines.Add('"' + ExePath + '" --home "' + ExpandConstant('{app}')
        + '" lifecycle sync --client antigravity');
    Lines.Add('"' + ExePath + '" guidance install --client antigravity');
    Lines.Add('# Skills：Codex ~/.agents/skills；Claude Code ~/.claude/skills。其他 harness 请先核实用户级 skills 根目录，再手动复制完整目录且保留同名自定义 skill。');
    Lines.Add('# 来源：' + ExpandConstant('{app}')
      + '\_internal\halcon_mcp\assets\skills\halcon-style-author 与 halcon-style-develop');
    Lines.Add('"' + ExePath + '" --home "' + ExpandConstant('{app}')
      + '" lifecycle skills-sync --client codex');
    Lines.Add('"' + ExePath + '" --home "' + ExpandConstant('{app}')
      + '" lifecycle skills-sync --client claude');
    Lines.SaveToFile(Path);
  finally
    Lines.Free;
  end;
end;

{ ---------- 全局指导区块：由同一 exe 在原始用户上下文安全更新 ---------- }

function RunAgentGuidance(ClientLabel, Action, Client: String;
  Receipt: TStringList): Boolean;
var
  ResultCode: Integer;
begin
  ResultCode := -1;
  try
    Result := ExecAsOriginalUser(ExePath,
      'guidance ' + Action + ' --client ' + Client,
      '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  except
    Result := False;
  end;
  if Result and (ResultCode = 0) then
  begin
    Receipt.Add('[OK] ' + ClientLabel + '/guidance ' + Action);
    Result := True;
  end
  else
  begin
    if Result then
      Receipt.Add('[FAILED] ' + ClientLabel + '/guidance ' + Action
        + ' (exit code ' + IntToStr(ResultCode) + ')')
    else
      Receipt.Add('[FAILED] ' + ClientLabel + '/guidance ' + Action
        + ' (无法启动 halcon-mcp.exe)');
    Result := False;
  end;
end;

function SyncSelectedSkills(ClientLabel, Client: String;
  Receipt: TStringList): Boolean;
var
  ResultCode, Index, VerifyResultCode: Integer;
  CheckUser, CommandLine, ReportPath, VerifyReportPath, VerifyReceiptPath: String;
  DetailLines: TArrayOfString;
  SameUser, Started, VerifyStarted, VerifyReceiptLoaded: Boolean;
begin
  Result := False;
  CheckUser := '--home "' + ExpandConstant('{app}')
    + '" lifecycle same-user --profile "' + GetEnv('USERPROFILE') + '"';
  ResultCode := -1;
  try
    SameUser := ExecAsOriginalUser(ExePath, CheckUser, '',
      SW_HIDE, ewWaitUntilTerminated, ResultCode);
  except
    SameUser := False;
  end;
  if not SameUser or (ResultCode <> 0) then
  begin
    Receipt.Add('[FAILED] ' + ClientLabel
      + '/skills：无法确认原始登录用户，保留其全局目录。');
    Exit;
  end;
  { 各所选客户端的独立子进程共用本次安装的备份运行标识。 }
  if not SetEnvironmentVariable('HALCON_MCP_SKILL_BACKUP_RUN', ExpandConstant('{tmp}')) then
  begin
    Receipt.Add('[FAILED] ' + ClientLabel + '/skills：无法设置本次安装的技能同步运行标识。');
    Exit;
  end;
  CommandLine := '--home "' + ExpandConstant('{app}')
    + '" lifecycle skills-sync --client ' + Client + ' --asset-report';
  ResultCode := -1;
  try
    Started := Exec(ExePath, CommandLine, ExpandConstant('{app}'),
      SW_HIDE, ewWaitUntilTerminated, ResultCode);
  except
    Started := False;
  end;
  if Started and (ResultCode = 0) then
  begin
    ReportPath := ExpandConstant('{app}\logs\skills-sync-result.json');
    if not FileExists(ReportPath) or not LoadStringsFromFile(ReportPath, DetailLines) then
    begin
      Receipt.Add('[FAILED] ' + ClientLabel + '/skills-sync：无法读取资源归属结果。');
      Exit;
    end;
    for Index := 0 to GetArrayLength(DetailLines) - 1 do
      Receipt.Add('[INFO] ' + DetailLines[Index]);
    DeleteFile(ReportPath);

    VerifyReportPath := GetEnv('USERPROFILE') + '\.halcon-mcp\assets-verify-' + Client + '.json';
    VerifyReceiptPath := ChangeFileExt(VerifyReportPath, '.txt');
    DeleteFile(VerifyReportPath);
    DeleteFile(VerifyReceiptPath);
    CommandLine := '--home "' + ExpandConstant('{app}')
      + '" lifecycle assets-verify --client ' + Client
      + ' --asset-report --asset-report-path "' + VerifyReportPath + '"';
    VerifyResultCode := -1;
    try
      VerifyStarted := ExecAsOriginalUser(ExePath, CommandLine, ExpandConstant('{app}'),
        SW_HIDE, ewWaitUntilTerminated, VerifyResultCode);
    except
      VerifyStarted := False;
    end;
    VerifyReceiptLoaded := False;
    if VerifyStarted and FileExists(VerifyReceiptPath) then
      VerifyReceiptLoaded := LoadStringsFromFile(VerifyReceiptPath, DetailLines);
    if VerifyReceiptLoaded then
      for Index := 0 to GetArrayLength(DetailLines) - 1 do
        Receipt.Add(DetailLines[Index]);
    DeleteFile(VerifyReportPath);
    DeleteFile(VerifyReceiptPath);
    if not VerifyStarted or (VerifyResultCode <> 0) or not VerifyReceiptLoaded then
    begin
      if not VerifyReceiptLoaded then
        Receipt.Add('[FAILED] ' + ClientLabel
          + '/assets-verify：无法读取原始用户可读性校验回执。');
      if VerifyStarted and (VerifyResultCode <> 0) then
        Receipt.Add('[FAILED] ' + ClientLabel + '/assets-verify (exit='
          + IntToStr(VerifyResultCode) + ')');
      Exit;
    end;
    if (Client = 'codex') or (Client = 'claude')
      or (Client = 'antigravity') or (Client = 'dsh') then
      Receipt.Add('[OK] ' + ClientLabel
        + '/skills-sync：技能与 default profile 均可读且 SHA-256 与归属记录匹配。')
    else
      Receipt.Add('[MANUAL] ' + ClientLabel
        + ' 未核实全局 skills 目录；default 规范已同步。'
        + '请参考 client-commands.txt 手动安装两个 skill。');
    Result := True;
  end
  else
    Receipt.Add('[FAILED] ' + ClientLabel + '/skills-sync (exit='
      + IntToStr(ResultCode) + ')；请检查安装根资源与用户目录权限。');
end;

{ ---------- Agent 全局注册（按勾选、逐条记录状态） ---------- }

{ 以**原始用户**身份执行一条注册命令。

  必须用原始用户上下文：管理员安装进程直接执行时，Codex/Claude Code 的用户级
  配置会写进管理员账户，而不是实际使用者的账户（Story 9）。

  可执行文件用已文档化的 sys 常量（指向 System32）下的 cmd.exe，而不是未在
  官方常量表中定义的 cmd 简写。返回 True 表示命令执行成功且退出码为 0。 }
function RegisterOneCommand(ClientLabel, CommandLine: String;
  Receipt: TStringList): Boolean;
var
  ResultCode: Integer;
begin
  ResultCode := -1;
  try
    Result := ExecAsOriginalUser(ExpandConstant('{sys}\cmd.exe'), '/C ' + CommandLine,
      '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  except
    Result := False;
  end;
  if Result and (ResultCode = 0) then
  begin
    Receipt.Add('[OK] ' + ClientLabel);
    Result := True;
  end
  else
  begin
    { 失败只记状态：程序文件已经装好，不能让注册失败回滚安装（Story 10）。 }
    if Result then
      Receipt.Add('[FAILED] ' + ClientLabel + ' (exit code ' + IntToStr(ResultCode) + '): '
        + CommandLine)
    else
      Receipt.Add('[FAILED] ' + ClientLabel + ' (无法启动 cmd.exe): ' + CommandLine);
    Result := False;
  end;
end;

procedure TryRemoveLegacyRegistration(const CommandLine: String);
var
  ResultCode: Integer;
begin
  ResultCode := -1;
  try
    ExecAsOriginalUser(ExpandConstant('{sys}\cmd.exe'), '/C ' + CommandLine,
      '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  except
    { Legacy aliases are best-effort cleanup and must not block installation. }
  end;
end;

{ ---------- 安装/升级：原始用户上下文中的归属校验及无冲突迁移 ---------- }

function SyncSelectedAgent(ClientLabel, Client: String;
  Receipt: TStringList): Boolean;
var
  ResultCode: Integer;
  CommandLine, CheckUser: String;
  SameUser: Boolean;
begin
  { 原始用户与管理员身份一致时，由提权的安装器安全写入安装根内的
    归属记录；避免在 Program Files 下由普通用户写文件导致注册失败。
    账户不同则保留已有客户端配置并报告，不跨用户误写。 }
  CheckUser := '--home "' + ExpandConstant('{app}')
    + '" lifecycle same-user --profile "' + GetEnv('USERPROFILE') + '"';
  ResultCode := -1;
  try
    SameUser := ExecAsOriginalUser(ExePath, CheckUser, '',
      SW_HIDE, ewWaitUntilTerminated, ResultCode);
  except
    SameUser := False;
  end;
  if not SameUser or (ResultCode <> 0) then
  begin
    Receipt.Add('[FAILED] ' + ClientLabel +
      '/lifecycle：提权账户与原始用户不一致，跳过自动注册以保护用户配置。');
    Result := False;
    Exit;
  end;
  CommandLine := '--home "' + ExpandConstant('{app}') + '" lifecycle sync --client '
    + Client + ' --runtime-python "' + DetectedRuntimePython + '"';
  ResultCode := -1;
  try
    Result := Exec(ExePath, CommandLine, ExpandConstant('{app}'),
      SW_HIDE, ewWaitUntilTerminated, ResultCode);
  except
    Result := False;
  end;
  if Result and (ResultCode = 0) then
  begin
    Receipt.Add('[OK] ' + ClientLabel + '/halcon + halcon-runtime（归属校验/迁移成功）');
    Result := True;
  end
  else
  begin
    Receipt.Add('[FAILED] ' + ClientLabel
      + '/lifecycle sync (exit=' + IntToStr(ResultCode)
      + ')：仅允许更新本安装根拥有的同名条目；请查看客户端配置。');
    Result := False;
  end;
end;
{ DSH 0.2.x 的官方 Manager 未发布到 npm；使用官方 dsh-mcp-client
  Bundle，通过 dsh plugin CLI 安装和持久挂载，不直接改用户 Profile。 }
function SyncSelectedDsh(ProfileName: String; Receipt: TStringList): Boolean;
var
  ResultCode: Integer;
  CheckUser, CommandLine, DetailPath: String;
  DetailLines: TArrayOfString;
  SameUser, Started: Boolean;
begin
  Result := False;
  CheckUser := '--home "' + ExpandConstant('{app}')
    + '" lifecycle same-user --profile "' + GetEnv('USERPROFILE') + '"';
  ResultCode := -1;
  try
    SameUser := ExecAsOriginalUser(ExePath, CheckUser, '',
      SW_HIDE, ewWaitUntilTerminated, ResultCode);
  except
    SameUser := False;
  end;
  if not SameUser or (ResultCode <> 0) then
  begin
    Receipt.Add('[FAILED] DeepSeek Harness：安装账户与原始用户不一致，拒绝修改 DSH Profile。');
    Exit;
  end;
  CommandLine := '--home "' + ExpandConstant('{app}')
    + '" lifecycle dsh-sync --dsh-home "' + DshHomePath
    + '" --dsh-profile ' + ProfileName;
  if RuntimeSetupSucceeded and (DetectedRuntimePython <> '') then
    CommandLine := CommandLine + ' --runtime-python "' + DetectedRuntimePython + '"';
  ResultCode := -1;
  try
    Started := Exec(ExePath, CommandLine, ExpandConstant('{app}'),
      SW_HIDE, ewWaitUntilTerminated, ResultCode);
  except
    Started := False;
  end;
  if Started and (ResultCode = 0) then
  begin
    Receipt.Add('[OK] DeepSeek Harness/' + ProfileName
      + '：通过官方 CLI 注册 halcon；halcon-runtime 取决于 Runtime 引导。'
      + '已更新 DSH 全局指导词；重新启动对应 DSH Host 使插件生效。');
    Result := True;
  end
  else
  begin
    Receipt.Add('[FAILED] DeepSeek Harness/' + ProfileName
      + '：官方 Bundle 接入失败 (exit='
      + IntToStr(ResultCode) + ')。未覆盖原有同名服务。');
    DetailPath := ExpandConstant('{app}\logs\dsh-sync-error.txt');
    if FileExists(DetailPath) then
    begin
      if LoadStringsFromFile(DetailPath, DetailLines) then
      begin
        if GetArrayLength(DetailLines) > 0 then
          Receipt.Add('[DETAIL] DeepSeek Harness/' + ProfileName + '：' + DetailLines[0]);
      end;
    end;
    Receipt.Add('诊断路径：' + DetailPath
      + '；确认 DSH 0.2.0 及以上及 ' + ProfileName + ' Profile 后重试。');
  end;
end;
function SyncSelectedAntigravity(Receipt: TStringList): Boolean;
var
  ResultCode: Integer;
  CommandLine, CheckUser, DetailPath: String;
  DetailLines: TArrayOfString;
  SameUser, Started: Boolean;
begin
  Result := False;
  CheckUser := '--home "' + ExpandConstant('{app}')
    + '" lifecycle same-user --profile "' + GetEnv('USERPROFILE') + '"';
  ResultCode := -1;
  try
    SameUser := ExecAsOriginalUser(ExePath, CheckUser, '',
      SW_HIDE, ewWaitUntilTerminated, ResultCode);
  except
    SameUser := False;
  end;
  if not SameUser or (ResultCode <> 0) then
  begin
    Receipt.Add('[FAILED] Antigravity：安装账户与原始用户不一致，保留配置。');
    Exit;
  end;
  if (RunningAgentMask and 24) <> 0 then
  begin
    Receipt.Add('[FAILED] Antigravity：客户端仍在运行或进程检查失败，请退出后手动重试。');
    Exit;
  end;
  CommandLine := '--home "' + ExpandConstant('{app}')
    + '" lifecycle sync --client antigravity';
  if RuntimeSetupSucceeded and (DetectedRuntimePython <> '') then
    CommandLine := CommandLine + ' --runtime-python "' + DetectedRuntimePython + '"';
  ResultCode := -1;
  try
    Started := Exec(ExePath, CommandLine, ExpandConstant('{app}'),
      SW_HIDE, ewWaitUntilTerminated, ResultCode);
  except
    Started := False;
  end;
  if Started and (ResultCode = 0) then
  begin
    Receipt.Add('[OK] Antigravity/halcon：共享配置注册成功。');
    if RuntimeSetupSucceeded then
      Receipt.Add('[OK] Antigravity/halcon-runtime：共享配置注册成功。')
    else
      Receipt.Add('[FAILED] Antigravity/halcon-runtime: ' + RuntimeBootstrapNote);
    Result := RunAgentGuidance('Antigravity', 'install', 'antigravity', Receipt);
    if not RuntimeSetupSucceeded then
      Result := False;
  end
  else
  begin
    Receipt.Add('[FAILED] Antigravity/lifecycle sync (exit=' + IntToStr(ResultCode) + ')');
    DetailPath := ExpandConstant('{app}\logs\antigravity-sync-error.txt');
    if FileExists(DetailPath) and LoadStringsFromFile(DetailPath, DetailLines) then
      if GetArrayLength(DetailLines) > 0 then
        Receipt.Add('[DETAIL] ' + DetailLines[0]);
    Receipt.Add('请查看 client-commands.txt；诊断路径：' + DetailPath);
  end;
end;

procedure RegisterSelectedAgents;
var
  Receipt: TStringList;
  Path: String;
  Failures, ProfileIndex: Integer;
begin
  Receipt := TStringList.Create;
  Failures := 0;
  Path := '';
  try
    Receipt.Add('# HALCON MCP Agent 全局注册回执');
    Receipt.AddStrings(UpgradeReceipt);
    Receipt.Add('# 安装根: ' + ExpandConstant('{app}'));
    Receipt.Add('# 可执行文件: ' + ExePath);
    Receipt.Add('# Runtime 引导: ' + RuntimeBootstrapNote);
    Receipt.Add('# 选择: Codex=' + YesNo(AgentSelected(0))
      + ' Claude Code=' + YesNo(AgentSelected(1))
      + ' DeepSeek Harness=' + YesNo(AgentSelected(2))
      + ' Antigravity=' + YesNo(AgentSelected(3)));
    if AgentSelected(2) and not WizardSilent then
      Receipt.Add('# DSH Profile 选择: web=' + YesNo(DshProfilePage.Values[0])
        + ' desktop=' + YesNo(DshProfilePage.Values[1])
        + ' headless=' + YesNo(DshProfilePage.Values[2])
        + ' dsh-tui=' + YesNo(DshProfilePage.Values[3]));
    if WizardSilent then
      Receipt.Add('[SKIPPED] 静默安装：未选择 Agent，不注册任何客户端配置。')
    else
    begin
      if ShouldRegisterCodex then
      begin
        if RuntimeSetupSucceeded then
        begin
          if not SyncSelectedAgent('Codex', 'codex', Receipt) then
            Failures := Failures + 1;
        end
        else
        begin
          if not RegisterOneCommand('Codex/halcon', CodexKnowledgeCommand, Receipt) then
            Failures := Failures + 1;
          Receipt.Add('[FAILED] Codex/halcon-runtime: ' + RuntimeBootstrapNote);
          Failures := Failures + 1;
        end;
        if not RunAgentGuidance('Codex', 'install', 'codex', Receipt) then
          Failures := Failures + 1;
        if not SyncSelectedSkills('Codex', 'codex', Receipt) then
          Failures := Failures + 1;
      end
      else
        Receipt.Add('[SKIPPED] Codex：未勾选，配置保持不变。');
      if ShouldRegisterClaude then
      begin
        if RuntimeSetupSucceeded then
        begin
          if not SyncSelectedAgent('Claude Code', 'claude', Receipt) then
            Failures := Failures + 1;
        end
        else
        begin
          if not RegisterOneCommand('Claude Code/halcon', ClaudeKnowledgeCommand, Receipt) then
            Failures := Failures + 1;
          Receipt.Add('[FAILED] Claude Code/halcon-runtime: ' + RuntimeBootstrapNote);
          Failures := Failures + 1;
        end;
        if not RunAgentGuidance('Claude Code', 'install', 'claude', Receipt) then
          Failures := Failures + 1;
        if not SyncSelectedSkills('Claude Code', 'claude', Receipt) then
          Failures := Failures + 1;
      end
      else
        Receipt.Add('[SKIPPED] Claude Code：未勾选，配置保持不变。');
      if ShouldRegisterDsh then
      begin
        for ProfileIndex := 0 to 3 do
          if DshProfilePage.Values[ProfileIndex] then
            if not SyncSelectedDsh(DshProfileName(ProfileIndex), Receipt) then
              Failures := Failures + 1;
        if not SyncSelectedSkills('DeepSeek Harness', 'dsh', Receipt) then
          Failures := Failures + 1;
      end
      else
        Receipt.Add('[SKIPPED] DeepSeek Harness：未勾选，配置保持不变。');
      if AgentSelected(3) then
      begin
        if not SyncSelectedAntigravity(Receipt) then
          Failures := Failures + 1;
        if not SyncSelectedSkills('Antigravity', 'antigravity', Receipt) then
          Failures := Failures + 1;
      end
      else
        Receipt.Add('[SKIPPED] Antigravity：未勾选，配置保持不变。');
    end;
    Receipt.Add('');
    Receipt.Add('# 可重试命令（客户端命令缺失或注册失败时手动执行）：');
    Receipt.Add(ManualCommands);
    Path := ExpandConstant('{app}\agent-registration.txt');
    try
      Receipt.SaveToFile(Path);
    except
      { 回执写不下去不能让安装失败：完成页仍会给出同一组命令。 }
    end;
  finally
    RegistrationFailures := Failures;
    RegistrationReceiptPath := Path;
    Receipt.Free;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Summary: String;
begin
  if CurStep = ssPostInstall then
  begin
    RuntimeSetupSucceeded := BootstrapRuntime;
    WriteClientCommandsFile;
    RegisterSelectedAgents;
    if not WizardSilent then
    begin
      if Trim(HalconPage.Values[0]) = '' then
        Summary := '安装完成，但尚未构建知识索引。' + #13#10#13#10 +
          '请补充 HALCON 20.11 或更高版本的安装路径后运行：' + #13#10 +
          ExePath + ' setup --halcon-root <路径>' + #13#10#13#10
      else
        Summary := '安装完成。' + #13#10#13#10;
      if RegistrationFailures > 0 then
        Summary := Summary + '部分 Agent 接入未完成（共 '
          + IntToStr(RegistrationFailures) + ' 个失败或需手动处理项）。' + #13#10 +
          '程序本身已安装完成，请查看回执与手动接入说明：' + #13#10 +
          RegistrationReceiptPath + #13#10#13#10;
      Summary := Summary + '接入命令已保存到：' + #13#10 +
        ExpandConstant('{app}\client-commands.txt') + #13#10 +
        '注册状态回执：' + #13#10 + RegistrationReceiptPath;
      MsgBox(Summary, mbInformation, MB_OK);
    end;
  end;
end;

procedure DeinitializeSetup;
begin
  if UpgradeReceipt <> nil then
    UpgradeReceipt.Free;
end;

{ ---------- 卸载：先清理可验证的本安装进程和原始用户注册 ---------- }

function RunLifecycleUninstall(const Action: String; var ResultCode: Integer): Boolean;
begin
  ResultCode := -1;
  try
    Result := Exec(ExePath,
      '--home "' + ExpandConstant('{app}') + '" lifecycle ' + Action,
      ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ResultCode);
  except
    Result := False;
  end;
end;

{ 在开始删除文件前检查。静默卸载如存在活跃进程则中止，避免破坏运行中服务。 }
function InitializeUninstall: Boolean;
var
  ResultCode, Choice: Integer;
  Started: Boolean;
begin
  Result := True;
  if not FileExists(ExePath) then
    Exit;
  Started := RunLifecycleUninstall('antigravity-tracked', ResultCode);
  if not Started or ((ResultCode <> 0) and (ResultCode <> 10)) then
  begin
    if not UninstallSilent then
      MsgBox('无法检查 Antigravity 注册归属，请检查安装配置后重试。', mbError, MB_OK);
    Result := False;
    Exit;
  end;
  if ResultCode = 10 then
  begin
    while (RunningAgentMask and 24) <> 0 do
    begin
      if UninstallSilent then
      begin
        Result := False;
        Exit;
      end;
      Choice := MsgBox('Antigravity 正在运行或进程状态无法确认。请退出桌面端和 CLI，或取消卸载。',
        mbConfirmation, MB_RETRYCANCEL);
      if Choice <> IDRETRY then
      begin
        Result := False;
        Exit;
      end;
    end;
  end;
  while True do
  begin
    Started := RunLifecycleUninstall('processes', ResultCode);
    if not Started or ((ResultCode <> 0) and (ResultCode <> 10)) then
    begin
      if not UninstallSilent then
        MsgBox('HALCON MCP 无法检查正在运行的进程，已取消卸载以避免文件损坏。'
          + #13#10 + '请检查 PowerShell 与安装目录，再重试。', mbError, MB_OK);
      Result := False;
      Exit;
    end;
    if ResultCode = 0 then
      Exit;
    if UninstallSilent then
    begin
      Result := False;
      Exit;
    end;
    Choice := MsgBox(
      '发现正在运行的 HALCON MCP 服务或属于本安装目录的 Runtime Python。'
      + #13#10 + '请先关闭相关 Codex / Claude Code / DeepSeek Harness / Antigravity 会话。'
      + #13#10#13#10
      + '【是】强制停止本安装目录中的服务进程，可能中断正在进行的任务。'
      + #13#10 + '【否】我已经自行关闭，重新检查。'
      + #13#10 + '【取消】取消卸载。',
      mbConfirmation, MB_YESNOCANCEL or MB_DEFBUTTON2);
    if Choice = IDCANCEL then
    begin
      Result := False;
      Exit;
    end;
    if Choice = IDYES then
    begin
      Started := RunLifecycleUninstall('stop --force', ResultCode);
      if not Started or (ResultCode <> 0) then
      begin
        MsgBox('停止 HALCON MCP 进程失败；卸载已经取消。'
          + #13#10 + '请手动关闭相关客户端后重试。', mbError, MB_OK);
        Result := False;
        Exit;
      end;
    end;
  end;
end;

procedure RemoveTrackedClient(ClientLabel, Client: String; Receipt: TStringList);
var
  ResultCode: Integer;
  Started: Boolean;
begin
  Started := RunLifecycleUninstall('remove --client ' + Client, ResultCode);
  if Started and (ResultCode = 0) then
    Receipt.Add('[OK] ' + ClientLabel + '：已验证归属并清理对应客户端配置与指导区块。')
  else
    Receipt.Add('[FAILED] ' + ClientLabel + '：未能完成安全清理 (exit='
      + IntToStr(ResultCode) + ')；检查 config\installer-agent-owners.json。');
end;

procedure RemoveTrackedDsh(Receipt: TStringList);
var
  ResultCode: Integer;
  Started: Boolean;
begin
  ResultCode := -1;
  Started := RunLifecycleUninstall('dsh-remove', ResultCode);
  if Started and (ResultCode = 0) then
    Receipt.Add('[OK] DeepSeek Harness：官方 DSH CLI 已清理当前安装根托管的 Bundle 和指导词。')
  else
    Receipt.Add('[FAILED] DeepSeek Harness：受管 Bundle 清理失败 (exit='
      + IntToStr(ResultCode) + ')；保留用户其它插件及官方 MCP Client。');
end;

procedure RemoveTrackedAssets(Receipt: TStringList);
var
  ResultCode: Integer;
  Started: Boolean;
begin
  ResultCode := -1;
  Started := RunLifecycleUninstall('assets-remove', ResultCode);
  if Started and (ResultCode = 0) then
    Receipt.Add('[OK] HALCON skills/default：按资源校验和清理归属目录，用户修改内容保留。')
  else
    Receipt.Add('[FAILED] HALCON skills/default 清理失败 (exit='
      + IntToStr(ResultCode) + ')；请检查 installer-agent-owners.json。');
end;

procedure RemoveClientRegistrations(const AppDir: String);
begin
  UninstallReceipt := TStringList.Create;
  UninstallReceipt.Add('# HALCON MCP 卸载注册清理回执');
  UninstallReceipt.Add('# 只清理由本安装根登记且启动路径可验证的客户端条目');
  RemoveTrackedClient('Codex', 'codex', UninstallReceipt);
  RemoveTrackedClient('Claude Code', 'claude', UninstallReceipt);
  RemoveTrackedDsh(UninstallReceipt);
  RemoveTrackedClient('Antigravity', 'antigravity', UninstallReceipt);
  RemoveTrackedAssets(UninstallReceipt);
  UninstallReceiptPath := AddBackslash(AppDir) + 'logs\uninstall-registration.txt';
  try
    { 卸载删除文件之前立即写回执，默认保留在安装根 logs 中。 }
    UninstallReceipt.SaveToFile(UninstallReceiptPath);
  except
    if not UninstallSilent then
      MsgBox('卸载回执写入失败：' + UninstallReceiptPath,
        mbError, MB_OK);
  end;
  UninstallReceipt.Free;
  UninstallReceipt := nil;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  AppDir: String;
begin
  AppDir := ExpandConstant('{app}');
  if CurUninstallStep = usUninstall then
  begin
    { 同一安装器注册的客户端被安全删除；异项目同名配置保留。 }
    RemoveClientRegistrations(AppDir);
    Exit;
  end;
  if CurUninstallStep <> usPostUninstall then
    Exit;
  if UninstallSilent then
    Exit;
  if MsgBox('是否同时删除知识索引、配置与日志数据？' + #13#10#13#10 +
      '默认保留（否），以便重新安装后继续使用已有索引。' + #13#10 +
      '选择删除后，卸载回执也会随 logs 目录删除。' + #13#10 +
      '配置与数据目录：' + AppDir + '\config、\data、\users、\logs',
      mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
  begin
    DelTree(AddBackslash(AppDir) + 'data', True, True, True);
    DelTree(AddBackslash(AppDir) + 'config', True, True, True);
    DelTree(AddBackslash(AppDir) + 'users', True, True, True);
    DelTree(AddBackslash(AppDir) + 'logs', True, True, True);
    RemoveDir(AppDir);
  end;
end;
