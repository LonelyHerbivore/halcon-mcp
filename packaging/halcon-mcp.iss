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

[Tasks]
Name: "runsetup"; Description: "安装后立即发现 HALCON 并构建知识索引"; GroupDescription: "初始化:"; Flags: checkedonce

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
; 随后的 [Run] 条目仅按用户勾选注册 Agent 全局 MCP。
; 只有确认了 HALCON 安装根才运行，避免把「找不到 HALCON」变成安装失败。
Filename: "{app}\{#MyAppExeName}"; Parameters: "setup{code:GetHalconArgs}"; \
  StatusMsg: "正在初始化：发现 HALCON、构建知识索引（可能需要 20-40 秒）…"; \
  Flags: waituntilterminated skipifsilent; Check: ShouldRunInit
Filename: "{cmd}"; Parameters: "/C codex mcp add halcon -- ""{app}\{#MyAppExeName}"" serve"; \
  StatusMsg: "正在注册 Codex 的 HALCON Knowledge MCP…"; \
  Flags: waituntilterminated runhidden runasoriginaluser skipifsilent; Check: ShouldRegisterCodex
Filename: "{cmd}"; Parameters: "/C codex mcp add halcon-runtime -- ""{app}\{#MyAppExeName}"" runtime serve"; \
  StatusMsg: "正在注册 Codex 的 HALCON Runtime MCP…"; \
  Flags: waituntilterminated runhidden runasoriginaluser skipifsilent; Check: ShouldRegisterCodex
Filename: "{cmd}"; Parameters: "/C claude mcp add --transport stdio --scope user halcon -- ""{app}\{#MyAppExeName}"" serve"; \
  StatusMsg: "正在注册 Claude Code 的 HALCON Knowledge MCP…"; \
  Flags: waituntilterminated runhidden runasoriginaluser skipifsilent; Check: ShouldRegisterClaude
Filename: "{cmd}"; Parameters: "/C claude mcp add --transport stdio --scope user halcon-runtime -- ""{app}\{#MyAppExeName}"" runtime serve"; \
  StatusMsg: "正在注册 Claude Code 的 HALCON Runtime MCP…"; \
  Flags: waituntilterminated runhidden runasoriginaluser skipifsilent; Check: ShouldRegisterClaude

[UninstallDelete]
; 无论是否保留用户数据，都清掉安装器自己生成的文件。
Type: files; Name: "{app}\client-commands.txt"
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

{ ---------- 向导页：HALCON 安装根 ---------- }

procedure InitializeWizard;
begin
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
  AgentPage := CreateInputOptionPage(HalconPage.ID,
    '全局 MCP 注册',
    '选择要注册 HALCON MCP 的 Agent',
    '安装完成后将把 halcon 与 halcon-runtime 注册到所选 Agent 的全局配置。' +
    '未选择的 Agent 不会被修改。',
    True, False);
  AgentPage.Add('Codex');
  AgentPage.Add('Claude Code');
  AgentPage.Values[0] := True;
  AgentPage.Values[1] := True;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Value: String;
begin
  Result := True;
  if (CurPageID = HalconPage.ID) and (Trim(HalconPage.Values[0]) <> '') then
  begin
    Value := Trim(HalconPage.Values[0]);
    if not LooksLikeHalcon2411(Value) then
    begin
      MsgBox('该目录不是 HALCON ' + HalconVersionPrefix + '.x 安装根（缺少 version.txt 或版本不符）。'
        + #13#10 + '可以留空继续安装，之后再运行 halcon-mcp setup --halcon-root <路径>。',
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

{ 没有可用 HALCON 时不要执行初始化：把「资料缺失」变成安装失败会让用户以为
  安装本身坏了。此时只提示如何在安装后手动指定路径。 }
function ShouldRunInit: Boolean;
begin
  Result := WizardIsTaskSelected('runsetup') and (Trim(HalconPage.Values[0]) <> '');
end;

{ ---------- 安装完成：写入接入命令回执 ---------- }

function ManualCommands: String;
var
  Exe: String;
begin
  Exe := ExpandConstant('{app}\{#MyAppExeName}');
  Result :=
    'codex mcp add halcon -- "' + Exe + '" serve' + #13#10 +
    'codex mcp add halcon-runtime -- "' + Exe + '" runtime serve' + #13#10 +
    'claude mcp add --transport stdio --scope user halcon -- "' + Exe + '" serve' + #13#10 +
    'claude mcp add --transport stdio --scope user halcon-runtime -- "' + Exe + '" runtime serve';
end;

function ShouldRegisterCodex: Boolean;
begin
  Result := (AgentPage <> nil) and AgentPage.Values[0];
end;

function ShouldRegisterClaude: Boolean;
begin
  Result := (AgentPage <> nil) and AgentPage.Values[1];
end;

procedure WriteClientCommandsFile;
var
  Lines: TStringList;
  Path: String;
begin
  Path := ExpandConstant('{app}\client-commands.txt');
  Lines := TStringList.Create;
  try
    Lines.Add('# HALCON Knowledge MCP — 接入命令');
    Lines.Add('# 安装器按向导选择注册 Agent；以下命令也可手动复核或重试。');
    Lines.Add(ManualCommands);
    Lines.SaveToFile(Path);
  finally
    Lines.Free;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    WriteClientCommandsFile;
    if not WizardSilent then
    begin
      if Trim(HalconPage.Values[0]) = '' then
        MsgBox('安装完成，但尚未构建知识索引。' + #13#10#13#10 +
          '请补充 HALCON 24.11 安装路径后运行：' + #13#10 +
          ExpandConstant('{app}\{#MyAppExeName}') + ' setup --halcon-root <路径>' + #13#10#13#10 +
          '接入命令：' + #13#10 + ManualCommands,
          mbInformation, MB_OK)
      else
        MsgBox('安装完成。接入命令：' + #13#10#13#10 +
          ManualCommands + #13#10#13#10 +
          '同样的命令已保存到 ' + ExpandConstant('{app}\client-commands.txt') + '。',
          mbInformation, MB_OK);
    end;
  end;
end;

{ ---------- 卸载：数据默认保留 ---------- }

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
