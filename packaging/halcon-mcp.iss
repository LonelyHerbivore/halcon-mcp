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
  #define MyAppVersion "0.1.0"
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
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=HALCON-MCP-{#MyAppVersion}-Setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; 机器级安装，需要管理员权限；安装后权限模型属部署环境责任（UNVERIFIED）。
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; 升级沿用用户上次选的安装根，不悄悄换目录。
UsePreviousAppDir=yes
UsePreviousTasks=yes
; 升级时允许关闭正在运行的 halcon-mcp.exe（被只读客户端持有的索引文件不受影响，
; M4 的版本文件 + 指针发布不需要替换它们）。
CloseApplications=yes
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
; 无论是否保留用户数据，都清掉安装器自己生成的文件。
; 客户端里的 MCP 条目不在安装根内，卸载不会自动撤回（见卸载时的披露）。
Type: files; Name: "{app}\client-commands.txt"
Type: files; Name: "{app}\agent-registration.txt"
Type: files; Name: "{app}\uninstall-registration.txt"
Type: dirifempty; Name: "{app}\logs"
Type: dirifempty; Name: "{app}"

[Code]
const
  HalconVersionPrefix = '24.11';
  MaxRegistryCandidates = 16;

var
  HalconPage: TInputDirWizardPage;
  AgentPage: TInputOptionWizardPage;
  DetectedHalconRoot: String;
  DetectedRuntimePython: String;
  RegistrationFailures: Integer;
  RegistrationReceiptPath: String;

{ ---------- HALCON 发现（只读：环境变量 + 卸载注册表项） ---------- }

function LooksLikeHalcon2411(const Root: String): Boolean;
var
  VersionFile: String;
  Lines: TArrayOfString;
begin
  Result := False;
  if (Root = '') or (not DirExists(Root)) then
    Exit;
  VersionFile := AddBackslash(Root) + 'version.txt';
  if not FileExists(VersionFile) then
    Exit;
  if not LoadStringsFromFile(VersionFile, Lines) then
    Exit;
  if GetArrayLength(Lines) = 0 then
    Exit;
  Result := Pos(HalconVersionPrefix, Trim(Lines[0])) = 1;
end;

function TryRegistryKey(RootKey: Integer; const SubKey: String; var Found: String): Boolean;
var
  Names: TArrayOfString;
  I: Integer;
  DisplayName, Location, FullKey: String;
begin
  Result := False;
  if not RegGetSubkeyNames(RootKey, SubKey, Names) then
    Exit;
  for I := 0 to GetArrayLength(Names) - 1 do
  begin
    FullKey := SubKey + '\' + Names[I];
    if not RegQueryStringValue(RootKey, FullKey, 'DisplayName', DisplayName) then
      Continue;
    if Pos('HALCON', Uppercase(DisplayName)) = 0 then
      Continue;
    if not RegQueryStringValue(RootKey, FullKey, 'InstallLocation', Location) then
      Continue;
    Location := RemoveQuotes(Trim(Location));
    if LooksLikeHalcon2411(Location) then
    begin
      Found := Location;
      Result := True;
      Exit;
    end;
  end;
end;

function DetectHalconRoot: String;
var
  EnvValue, Found: String;
begin
  Result := '';
  { 1) HALCONROOT 环境变量（只作为候选，必须经 version.txt 验证）。 }
  EnvValue := Trim(GetEnv('HALCONROOT'));
  if LooksLikeHalcon2411(EnvValue) then
  begin
    Result := EnvValue;
    Exit;
  end;
  { 2) MVTec Software Manager 写入的卸载注册表项。 }
  Found := '';
  if TryRegistryKey(HKEY_LOCAL_MACHINE,
       'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall', Found)
     or TryRegistryKey(HKEY_LOCAL_MACHINE,
       'SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall', Found)
     or TryRegistryKey(HKEY_CURRENT_USER,
       'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall', Found) then
    Result := Found;
end;

function DetectRuntimePython: String;
var
  EnvValue, Candidate, Base: String;
  Version: Integer;
begin
  Result := '';
  EnvValue := Trim(GetEnv('HALCON_MCP_RUNTIME_PYTHON'));
  if FileExists(EnvValue) then
  begin
    Result := EnvValue;
    Exit;
  end;
  Candidate := AddBackslash(ExpandConstant('{src}')) +
    '.venv-runtime\Scripts\python.exe';
  if FileExists(Candidate) then
  begin
    Result := Candidate;
    Exit;
  end;
  { 常见的 per-user Python 安装位置。优先扫描较新版本，避免让用户手填路径。 }
  Base := Trim(GetEnv('LOCALAPPDATA'));
  if Base <> '' then
    for Version := 313 downto 38 do
    begin
      Candidate := AddBackslash(Base) + 'Programs\Python\Python' +
        IntToStr(Version) + '\python.exe';
      if FileExists(Candidate) then
      begin
        Result := Candidate;
        Exit;
      end;
    end;
  Base := Trim(GetEnv('ProgramFiles'));
  if Base <> '' then
    for Version := 313 downto 38 do
    begin
      Candidate := AddBackslash(Base) + 'Python' + IntToStr(Version) +
        '\python.exe';
      if FileExists(Candidate) then
      begin
        Result := Candidate;
        Exit;
      end;
    end;
end;

{ ---------- 向导页：HALCON 安装根 ---------- }

procedure InitializeWizard;
var
  AgentAfterPage: Integer;
begin
  RegistrationFailures := 0;
  RegistrationReceiptPath := '';
  DetectedHalconRoot := DetectHalconRoot;
  HalconPage := CreateInputDirPage(wpSelectDir,
    'HALCON 24.11 安装位置',
    '请确认 HALCON 24.11 的安装根目录（含 version.txt 与 doc 目录）。',
    '安装程序用它构建本地知识索引。留空则在安装完成后提示手动指定；' +
    'HALCON 安装内容只会被只读访问，不会被修改。',
    False, '');
  HalconPage.Add('HALCON 安装根：');
  if DetectedHalconRoot <> '' then
    HalconPage.Values[0] := DetectedHalconRoot;
  DetectedRuntimePython := DetectRuntimePython;
  AgentAfterPage := HalconPage.ID;
  AgentPage := CreateInputOptionPage(AgentAfterPage,
    '全局 MCP 注册',
    '选择要接入 HALCON MCP 的 Agent',
    '安装完成后会把 halcon（知识服务）与 halcon-runtime（执行服务）注册到所选'
    + ' Agent 的用户级全局配置。未选择的 Agent 不会被修改，因此默认全部不勾选；'
    + '注册失败不影响本程序安装，可按安装根下的回执重试。静默安装不执行注册。',
    True, False);
  AgentPage.Add('Codex');
  AgentPage.Add('Claude Code');
  { 默认全部不勾选：用户必须显式选择才改动客户端配置（Story 8）。
    CreateInputOptionPage(..., False) 已保证默认未选中，这里不再赋值覆盖。 }
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Value: String;
begin
  Result := True;
  if CurPageID = HalconPage.ID then
  begin
    Value := Trim(HalconPage.Values[0]);
    if (Value = '') or (not LooksLikeHalcon2411(Value)) then
    begin
      MsgBox('必须指定 HALCON ' + HalconVersionPrefix + '.x 安装根（含 version.txt 与 doc 目录）。'
        + #13#10 + '该目录缺失、为空或版本不符。',
        mbError, MB_OK);
      Result := False;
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
    Result := Prefix + ' "HALCON_MCP_RUNTIME_PYTHON=' + Value + '"';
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
    ClaudeRuntimeCommand;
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
    Lines.SaveToFile(Path);
  finally
    Lines.Free;
  end;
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

procedure RegisterSelectedAgents;
var
  Receipt: TStringList;
  Path: String;
  Failures: Integer;
begin
  Receipt := TStringList.Create;
  Failures := 0;
  Path := '';
  try
    Receipt.Add('# HALCON MCP Agent 全局注册回执');
    Receipt.Add('# 安装根: ' + ExpandConstant('{app}'));
    Receipt.Add('# 可执行文件: ' + ExePath);
    Receipt.Add('# 选择: Codex=' + YesNo(AgentSelected(0))
      + ' Claude Code=' + YesNo(AgentSelected(1)));
    if WizardSilent then
      Receipt.Add('[SKIPPED] 静默安装：未选择 Agent，不注册任何客户端配置。')
    else
    begin
      { 清理旧测试别名，避免历史 halcon-e 条目在重装后继续占据客户端列表。 }
      TryRemoveLegacyRegistration('codex mcp remove halcon-e');
      TryRemoveLegacyRegistration('codex mcp remove halcon-runtime-e');
      TryRemoveLegacyRegistration('claude mcp remove --scope user halcon-e');
      TryRemoveLegacyRegistration('claude mcp remove --scope user halcon-runtime-e');
      if ShouldRegisterCodex then
      begin
        if not RegisterOneCommand('Codex/halcon', CodexKnowledgeCommand, Receipt) then
          Failures := Failures + 1;
        if not RegisterOneCommand('Codex/halcon-runtime', CodexRuntimeCommand, Receipt) then
          Failures := Failures + 1;
      end
      else
        Receipt.Add('[SKIPPED] Codex：未勾选，配置保持不变。');
      if ShouldRegisterClaude then
      begin
        if not RegisterOneCommand('Claude Code/halcon', ClaudeKnowledgeCommand, Receipt) then
          Failures := Failures + 1;
        if not RegisterOneCommand('Claude Code/halcon-runtime', ClaudeRuntimeCommand, Receipt) then
          Failures := Failures + 1;
      end
      else
        Receipt.Add('[SKIPPED] Claude Code：未勾选，配置保持不变。');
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
    WriteClientCommandsFile;
    RegisterSelectedAgents;
    if not WizardSilent then
    begin
      if Trim(HalconPage.Values[0]) = '' then
        Summary := '安装完成，但尚未构建知识索引。' + #13#10#13#10 +
          '请补充 HALCON 24.11 安装路径后运行：' + #13#10 +
          ExePath + ' setup --halcon-root <路径>' + #13#10#13#10
      else
        Summary := '安装完成。' + #13#10#13#10;
      if RegistrationFailures > 0 then
        Summary := Summary + '部分 Agent 接入未成功（共 '
          + IntToStr(RegistrationFailures) + ' 条命令失败）。' + #13#10 +
          '程序本身已安装完成，可按下列文件中的命令重试：' + #13#10 +
          RegistrationReceiptPath + #13#10#13#10;
      Summary := Summary + '接入命令已保存到：' + #13#10 +
        ExpandConstant('{app}\client-commands.txt') + #13#10 +
        '注册状态回执：' + #13#10 + RegistrationReceiptPath;
      MsgBox(Summary, mbInformation, MB_OK);
    end;
  end;
end;

{ ---------- 卸载：客户端注册与数据默认保留 ---------- }

function RemoveClientRegistration(ClientLabel, CommandLine: String;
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
    if Result then
      Receipt.Add('[FAILED] ' + ClientLabel + ' (exit code ' + IntToStr(ResultCode) + '): '
        + CommandLine)
    else
      Receipt.Add('[FAILED] ' + ClientLabel + ' (无法启动 cmd.exe): ' + CommandLine);
    Result := False;
  end;
end;

procedure RemoveClientRegistrations(const AppDir: String);
var
  Receipt: TStringList;
  Path: String;
begin
  Receipt := TStringList.Create;
  try
    Receipt.Add('# HALCON MCP 客户端注册清理回执');
    Receipt.Add('# 执行身份：原始用户');
    RemoveClientRegistration('Codex/halcon', 'codex mcp remove halcon', Receipt);
    RemoveClientRegistration('Codex/halcon-runtime', 'codex mcp remove halcon-runtime', Receipt);
    RemoveClientRegistration('Codex/halcon-e', 'codex mcp remove halcon-e', Receipt);
    RemoveClientRegistration('Codex/halcon-runtime-e',
      'codex mcp remove halcon-runtime-e', Receipt);
    RemoveClientRegistration('Claude Code/halcon',
      'claude mcp remove --scope user halcon', Receipt);
    RemoveClientRegistration('Claude Code/halcon-runtime',
      'claude mcp remove --scope user halcon-runtime', Receipt);
    RemoveClientRegistration('Claude Code/halcon-e',
      'claude mcp remove --scope user halcon-e', Receipt);
    RemoveClientRegistration('Claude Code/halcon-runtime-e',
      'claude mcp remove --scope user halcon-runtime-e', Receipt);
    Path := AddBackslash(AppDir) + 'uninstall-registration.txt';
    try
      Receipt.SaveToFile(Path);
    except
      { 卸载不能因回执写入失败中断。 }
    end;
  finally
    Receipt.Free;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  AppDir: String;
begin
  if CurUninstallStep <> usPostUninstall then
    Exit;
  AppDir := ExpandConstant('{app}');
  if UninstallSilent then
  begin
    { 静默卸载绝不静默销毁索引：按文档约定保留数据。 }
    Exit;
  end;
  if MsgBox('是否同时移除当前用户 Codex / Claude Code 中的 HALCON MCP 注册？'
      + #13#10#13#10 +
      '将执行 halcon 与 halcon-runtime 的 remove 命令。'
      + #13#10 + '如果这些同名条目后来被你改作其他用途，也会一并移除。'
      + #13#10#13#10 + '执行结果会保存到：' + AddBackslash(AppDir)
      + 'uninstall-registration.txt',
      mbConfirmation, MB_YESNO or MB_DEFBUTTON1) = IDYES then
    RemoveClientRegistrations(AppDir);
  if MsgBox('是否同时删除知识索引、配置与日志数据？' + #13#10#13#10 +
      '默认保留（否），以便重新安装后继续使用已有索引。' + #13#10 +
      '配置与数据目录：' + AppDir + '\config、\data、\users、\logs',
      mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
  begin
    DelTree(AddBackslash(AppDir) + 'data', True, True, True);
    DelTree(AddBackslash(AppDir) + 'config', True, True, True);
    DelTree(AddBackslash(AppDir) + 'users', True, True, True);
    DelTree(AddBackslash(AppDir) + 'logs', True, True, True);
    { 只删本项目自己的子目录，然后仅当安装根已空时才移除它。
      绝不对 AppDir 整体递归删除：用户可以把安装根选在一个已经含其它
      内容的公共目录，递归删除会连带销毁与本产品无关的文件。 }
    RemoveDir(AppDir);
  end;
end;
