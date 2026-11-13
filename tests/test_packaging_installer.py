"""M5：发行元数据、冻结产物审计与安装器脚本静态约束。

这里**不运行 Setup.exe、不安装软件、不访问网络**：只验证
- 元数据不含开发机固定盘符；
- 审计能拒绝夹带 HALCON 受限内容/运行库的产物树；
- Inno Setup 脚本保留升级/卸载数据策略、按勾选注册 Agent（含回执与失败降级）、
  卸载披露残留客户端条目，且不夹带 HALCON。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path

import pytest

from halcon_mcp import packaging

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ISS = PROJECT_ROOT / "packaging" / "halcon-mcp.iss"
SPEC = PROJECT_ROOT / "packaging" / "halcon-mcp.spec"
BUILD_SH = PROJECT_ROOT / "packaging" / "build_installer.sh"


def test_frozen_release_probe_matches_runtime_tool_contract() -> None:
    """Release gate must track the live Runtime tools, including read/edit."""
    import asyncio
    import runpy

    from halcon_mcp.server.runtime_mcp_server import build_context, create_server

    probe = runpy.run_path(str(PROJECT_ROOT / "scripts" / "probe_frozen_runtime.py"))
    expected = probe["EXPECTED_RUNTIME_TOOL_NAMES"]
    actual = asyncio.run(create_server(build_context()).list_tools())
    assert {tool.name for tool in actual} == expected
    assert {"read_hdevelop_code", "edit_hdevelop_code"} <= expected


def _iss_code() -> str:
    """去掉纯注释行后的安装脚本（注释里允许提到 config/data 等词）。"""
    lines = [
        line
        for line in ISS.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith(";")
    ]
    return "\n".join(lines)


def _staging(root: Path) -> Path:
    """构造一个最小的合法 onedir 产物树。"""
    (root / "_internal").mkdir(parents=True)
    (root / "halcon-mcp.exe").write_bytes(b"MZ fake")
    (root / "_internal" / "python312.dll").write_bytes(b"MZ fake")
    for source in packaging.REQUIRED_WORKER_SOURCES:
        packaged = root / source
        packaged.parent.mkdir(parents=True, exist_ok=True)
        packaged.write_text("# test worker source fixture", encoding="utf-8")
    return root


def test_build_metadata_has_no_developer_paths() -> None:
    metadata = packaging.build_metadata(python_version="3.12")
    text = " ".join(str(value) for value in metadata.values())
    assert "D:\\" not in text and "F:\\" not in text
    assert metadata["bundled_python"] is True
    assert metadata["bundles_halcon_content"] is False
    assert metadata["modifies_client_config"] is True
    assert metadata["installer"].endswith("-Setup.exe")


def test_build_metadata_app_id_is_stable() -> None:
    # 升级识别依赖 AppId 跨版本不变；改变它会让新版本装成第二份。
    assert packaging.build_metadata()["app_id"] == packaging.APP_ID
    assert packaging.APP_ID.startswith("{{") and packaging.APP_ID.endswith("}}")


def test_audit_accepts_clean_staging(workdir: Path) -> None:
    assert packaging.audit_staging(_staging(workdir / "dist")) == []


@pytest.mark.parametrize(
    "relative",
    ["examples/threshold_demo.hdev", "doc/solution_guide_i.pdf", "procedures/foo.hdvp"],
)
def test_audit_rejects_bundled_official_content(workdir: Path, relative: str) -> None:
    dist = _staging(workdir / "dist")
    target = dist / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"restricted")

    problems = packaging.audit_staging(dist)

    assert any(relative.split("/")[-1] in problem for problem in problems)


@pytest.mark.parametrize("library", ["halcon.dll", "halconcpp.dll", "hdevengine.dll"])
def test_audit_rejects_halcon_runtime_libraries(workdir: Path, library: str) -> None:
    dist = _staging(workdir / "dist")
    (dist / "_internal" / library).write_bytes(b"MZ")

    assert any(library in problem for problem in packaging.audit_staging(dist))


def test_audit_rejects_runtime_data_directories(workdir: Path) -> None:
    dist = _staging(workdir / "dist")
    (dist / "data").mkdir()

    assert any("data/" in problem for problem in packaging.audit_staging(dist))


def test_audit_rejects_incomplete_staging(workdir: Path) -> None:
    dist = workdir / "dist"
    dist.mkdir()
    (dist / "halcon-mcp.exe").write_bytes(b"MZ")

    problems = packaging.audit_staging(dist)
    assert any("_internal" in problem for problem in problems)


def test_audit_missing_directory_is_reported(workdir: Path) -> None:
    assert packaging.audit_staging(workdir / "absent")


def test_packaging_module_cli_audit_exit_codes(
    workdir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clean = _staging(workdir / "clean")
    assert packaging.main(["audit", str(clean), "--json"]) == 0
    assert '"ok": true' in capsys.readouterr().out

    dirty = _staging(workdir / "dirty")
    (dirty / "x.hdev").write_bytes(b"restricted")
    assert packaging.main(["audit", str(dirty)]) == 1
    assert "PACKAGING_AUDIT: FAIL" in capsys.readouterr().out


def test_packaging_module_metadata_cli(capsys: pytest.CaptureFixture[str]) -> None:
    assert packaging.main(["metadata", "--json"]) == 0
    assert '"product"' in capsys.readouterr().out


# ---- 许可证审计与发行清单（M6） ----


def test_runtime_licenses_exclude_dev_only_dependencies() -> None:
    rows = packaging.runtime_licenses()
    names = {str(row["name"]).lower() for row in rows}
    # 运行时闭包必须覆盖真正随发行包分发的两个直接依赖。
    assert {"mcp", "pypdf"} <= names
    # 只在开发/构建期用的工具不得算进运行时闭包（PyInstaller 自身是 GPL+例外）。
    assert not names & {"pytest", "ruff", "mypy", "pyinstaller"}


def test_runtime_licenses_are_all_permissive() -> None:
    # 发行包内的依赖必须允许再分发；未知许可证同样判为阻塞。
    assert packaging.audit_licenses() == []


def test_audit_licenses_flags_copyleft_and_unknown() -> None:
    rows: list[dict[str, object]] = [
        {"name": "gplpkg", "version": "1.0", "license": "GPL-3.0-only"},
        {"name": "agplpkg", "version": "1.0", "license": "AGPL-3.0"},
        {"name": "mystery", "version": "1.0", "license": "UNKNOWN"},
        {"name": "fine", "version": "1.0", "license": "MIT"},
    ]
    problems = packaging.audit_licenses(rows)
    assert len(problems) == 3
    assert any("gplpkg" in problem for problem in problems)
    assert any("mystery" in problem for problem in problems)
    assert not any("fine" in problem for problem in problems)


def test_release_manifest_records_every_file_hash(workdir: Path) -> None:
    staged = _staging(workdir / "frozen")
    installer = workdir / "HALCON-MCP-0.1.0-Setup.exe"
    installer.write_bytes(b"MZ installer")
    manifest = packaging.release_manifest(staged, installer)

    paths = {str(item["path"]) for item in manifest["frozen_root_files"]}  # type: ignore[union-attr]
    assert paths == {
        "halcon-mcp.exe",
        "_internal/python312.dll",
        *packaging.REQUIRED_WORKER_SOURCES,
    }
    assert manifest["frozen_root_bytes"] == sum(
        file.stat().st_size for file in staged.rglob("*") if file.is_file()
    )
    installer_entry = manifest["installer"]
    assert isinstance(installer_entry, dict)
    assert installer_entry["bytes"] == len(b"MZ installer")
    assert installer_entry["sha256"] == hashlib.sha256(b"MZ installer").hexdigest()
    # 没有签名块时必须是 False，绝不能默认说已签名。
    assert installer_entry["signed"] is False
    # 清单本身不得把开发机盘符写进去。
    assert "F:\\" not in json.dumps(manifest, ensure_ascii=False)


def test_release_manifest_cli_writes_file_and_reports_failures(
    workdir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    staged = _staging(workdir / "frozen")
    installer = workdir / "HALCON-MCP-0.1.0-Setup.exe"
    installer.write_bytes(b"MZ installer")
    out = workdir / "release-manifest.json"

    rc = packaging.main(
        ["manifest", "--frozen", str(staged), "--installer", str(installer), "--out", str(out)]
    )
    assert rc == 0
    assert out.is_file()
    captured = capsys.readouterr()
    assert captured.out.startswith("{")
    assert "sha256" in captured.out

    # 冻结产物夹带受限内容时清单必须判失败（退出码非 0），而不是照样发版。
    (staged / "leak.pdf").write_bytes(b"restricted")
    rc = packaging.main(
        ["manifest", "--frozen", str(staged), "--installer", str(installer), "--out", str(out)]
    )
    assert rc == 1
    assert json.loads(out.read_text(encoding="utf-8"))["ok"] is False


def test_license_cli_reports_pass(capsys: pytest.CaptureFixture[str]) -> None:
    assert packaging.main(["licenses"]) == 0
    assert "LICENSE_AUDIT: PASS" in capsys.readouterr().out


# ---- 安装器脚本静态约束 ----


def test_installer_writes_client_commands_contract() -> None:
    """安装器生成的手动命令必须与 install.py 的契约逐字一致（且绝不执行）。"""
    from halcon_mcp.install import client_commands

    text = ISS.read_text(encoding="utf-8")
    code = _iss_code()
    # 文件里同时出现两条命令的前缀、并以 serve 结尾。
    assert "codex mcp add halcon" in text
    assert "claude mcp add --transport stdio --scope user halcon" in text
    assert "codex mcp add halcon-runtime" in text
    assert "claude mcp add --transport stdio --scope user halcon-runtime" in text
    # RuntimePythonEnvArg 必须在选项前补空格，否则会把 halcon 拼成 halcon-e。
    assert "Result := ' ' + Prefix + ' \"HALCON_MCP_RUNTIME_PYTHON=" in text
    # 生成逻辑必须写文件而不是调用 Run 段执行命令。
    assert "procedure WriteClientCommandsFile" in code
    assert "Lines.SaveToFile(Path)" in code
    # 安装阶段只注册用户选择的 Agent，不主动清理历史客户端别名。
    registration_block = code.split("procedure RegisterSelectedAgents", 1)[1].split(
        "procedure CurStepChanged", 1
    )[0]
    assert "TryRemoveLegacyRegistration(" not in registration_block
    # 卸载时必须删除安装器自己生成的文件与注册回执。
    uninstall_delete = code.split("[UninstallDelete]", 1)[1].split("\n[", 1)[0]
    assert "client-commands.txt" in uninstall_delete
    assert "agent-registration.txt" in uninstall_delete

    # Python 侧的同一契约：四条命令、都指向同一个可执行文件。
    commands = client_commands(Path(r"C:\Tools\HALCON-MCP\halcon-mcp.exe"))
    assert [(item.client, item.server) for item in commands] == [
        ("codex", "halcon"),
        ("claude", "halcon"),
        ("codex", "halcon-runtime"),
        ("claude", "halcon-runtime"),
    ]
    for item in commands:
        assert '"C:\\Tools\\HALCON-MCP\\halcon-mcp.exe"' in item.command
    assert commands[0].command == (
        'codex mcp add halcon -- "C:\\Tools\\HALCON-MCP\\halcon-mcp.exe" serve'
    )
    assert commands[1].command == (
        "claude mcp add --transport stdio --scope user halcon -- "
        '"C:\\Tools\\HALCON-MCP\\halcon-mcp.exe" serve'
    )
    assert commands[2].command == (
        'codex mcp add halcon-runtime -- "C:\\Tools\\HALCON-MCP\\halcon-mcp.exe" runtime serve'
    )
    assert commands[3].command == (
        "claude mcp add --transport stdio --scope user halcon-runtime -- "
        '"C:\\Tools\\HALCON-MCP\\halcon-mcp.exe" runtime serve'
    )
    configured = client_commands(
        Path(r"C:\Tools\HALCON-MCP\halcon-mcp.exe"),
        Path(r"C:\Python312\python.exe"),
    )
    assert all(
        "HALCON_MCP_RUNTIME_PYTHON=C:\\Python312\\python.exe" in item.command for item in configured
    )
    assert configured[0].command.startswith(
        'codex mcp add halcon --env "HALCON_MCP_RUNTIME_PYTHON='
    )
    assert configured[1].command.startswith(
        "claude mcp add --transport stdio --scope user halcon -e "
    )


def test_installer_script_exists_and_is_parameterized() -> None:
    text = ISS.read_text(encoding="utf-8")

    assert "PrivilegesRequired=admin" in text
    # 升级安装也必须允许用户重新选择程序安装根目录。
    assert "DisableDirPage=no" in text
    # 版本号由构建脚本注入，不写死在安装脚本里。
    assert "#define MyAppVersion" in text and "MyAppVersion" in text
    # 不得把开发机盘符写进发行脚本。
    assert not re.search(r"[A-Za-z]:\\\\", text)
    assert "F:\\" not in text and "F:/" not in text and "D:\\" not in text


def test_installer_registers_only_selected_agents() -> None:
    """注册由用户勾选驱动，未勾选的 Agent 不产生任何注册动作。"""
    text = _iss_code()

    # 向导提供 Agent 多选页，三项：Codex、Claude Code、DeepSeek Harness。
    assert "CreateInputOptionPage" in text
    assert "AgentPage.Add('Codex')" in text
    assert "AgentPage.Add('Claude Code')" in text
    assert "AgentPage.Add('DeepSeek Harness')" in text
    # 勾选判定按索引区分 Codex(0) / Claude(1) / DSH(2)。
    assert "function ShouldRegisterCodex" in text
    assert "function ShouldRegisterClaude" in text
    assert "AgentSelected(0)" in text and "AgentSelected(1)" in text
    assert "AgentSelected(2)" in text
    assert "function ShouldRegisterDsh" in text
    assert "if ShouldRegisterDsh then" in text
    assert "SyncSelectedDsh(DshProfileName(ProfileIndex), Receipt)" in text
    assert "for ProfileIndex := 0 to 3 do" in text
    # 注册不在 [Run] 段执行（那里拿不到退出码，无法记录成败）。
    run_section = text.split("[Run]", 1)[1].split("\n[", 1)[0]
    assert "codex" not in run_section.lower()
    assert "claude" not in run_section.lower()
    assert "setup" in run_section and "skipifsilent" in run_section
    assert "[Tasks]" not in text
    assert "procedure RegisterSelectedAgents" in text
    assert "HALCON_MCP_RUNTIME_PYTHON" in text
    assert "DetectRuntimePython" in text
    assert "RuntimePythonPage" not in text
    # 不修改 HALCON 安装：只有只读检测（读 version.txt / 注册表）。
    assert "ChangesEnvironment=no" in text
    files_section = text.split("[Files]", 1)[1].split("\n[", 1)[0]
    assert "Halcon" not in files_section and "MVTec" not in files_section


def test_installer_agent_checkboxes_default_to_unselected() -> None:
    """默认不勾选：用户必须显式选择，才改动客户端配置（Story 8）。"""
    text = _iss_code()

    wizard = text.split("procedure InitializeWizard", 1)[1].split("procedure NextButtonClick", 1)[0]
    assert "AgentPage.Add('Codex')" in wizard
    assert "AgentPage.Add('Claude Code')" in wizard
    assert "AgentPage.Add('DeepSeek Harness')" in wizard
    # Inno 的 Exclusive=True 是单选 radio；三种 Agent 必须是相互独立的复选框。
    assert re.search(
        r"AgentPage\s*:=\s*CreateInputOptionPage\(.*?False,\s*False\s*\);",
        wizard,
        re.DOTALL,
    ), "Exclusive 必须为 False，才会显示三个可同时勾选的 checkbox"
    # 默认都不勾选，避免用户直接下一步就修改任何 Agent。
    for index in range(3):
        assert f"AgentPage.Values[{index}] := True" not in wizard
        assert f"AgentPage.Values[{index}] := False" in wizard
    assert "仅探测官方 Manager" not in wizard
    assert "官方 MCP Client" in wizard


def test_four_dsh_profiles_have_separate_selector_and_registration() -> None:
    code = _iss_code()
    wizard = code.split("procedure InitializeWizard", 1)[1].split(
        "function RunningAgentMask", 1
    )[0]
    assert "DshProfilePage := CreateInputOptionPage(AgentPage.ID" in wizard
    for name in ("web", "desktop", "headless", "dsh-tui"):
        assert f"DshProfilePage.Add('{name}')" in wizard
    assert "ExistingCount = 1" in wizard
    assert "DshProfilePage.Values[OnlyIndex] := True" in wizard
    assert "function ShouldSkipPage(PageID: Integer)" in code
    assert "PageID = DshProfilePage.ID" in code
    checks = code.split("function NextButtonClick", 1)[1].split(
        "function TrimTrailingBackslash", 1
    )[0]
    assert "CurPageID = DshProfilePage.ID" in checks
    assert "Selected = 0" in checks
    assert "DSH Profile 未初始化" in checks
    lifecycle = code.split("function SyncSelectedDsh", 1)[1].split(
        "procedure RegisterSelectedAgents", 1
    )[0]
    assert "--dsh-profile ' + ProfileName" in lifecycle
    assert "--dsh-home " in lifecycle
    registration = code.split("procedure RegisterSelectedAgents", 1)[1].split(
        "\nend;", 1
    )[0]
    assert "for ProfileIndex := 0 to 3 do" in registration
    assert "DshProfilePage.Values[ProfileIndex]" in registration
    assert "SyncSelectedDsh(DshProfileName(ProfileIndex), Receipt)" in registration
    assert "# DSH Profile 选择:" in registration


def test_installer_rejects_running_selected_agents_before_install() -> None:
    code = _iss_code()
    wizard = code.split("function RunningAgentMask", 1)[1].split(
        "function TrimTrailingBackslash", 1
    )[0]
    assert "Get-CimInstance Win32_Process" in wizard
    assert "codex.exe" in wizard
    assert "claude.exe" in wizard
    assert "node.exe" in wizard and "bun.exe" in wizard
    assert "deepseek harness.exe" in wizard
    assert "@deepseek-ai\\dsh\\" in wizard
    assert "@anthropic-ai\\claude-code\\" in wizard
    assert "WindowsPowerShell\\v1.0\\powershell.exe" in wizard
    assert "if (CurPageID = AgentPage.ID)" in wizard
    for i, bit in enumerate((1, 2, 4)):
        assert f"AgentPage.Values[{i}] and ((Mask and {bit}) <> 0)" in wizard
    assert "请完全退出后再安装" in wizard
    assert "Result := False" in wizard
    # 不能主动杀掉用户的进程，用户关闭后由 NextButtonClick 重新检查。
    assert "Stop-Process" not in wizard
    assert "taskkill" not in wizard.lower()


def test_dsh_installer_surfaces_failure_reason_and_minimum_version() -> None:
    code = _iss_code()
    assert "DSH 0.2.0 及以上" in code
    wizard = code.split("function DshVersionPreflightCode", 1)[1].split(
        "function TrimTrailingBackslash", 1
    )[0]
    assert "Get-Command dsh.cmd" in wizard
    assert "DeepSeekHarness" in wizard
    assert "InstallLocation" in wizard and "DisplayIcon" in wizard
    assert "Test-Path -LiteralPath $candidate" in wizard
    assert "--version" in wizard
    assert "ExecAsOriginalUser(" in wizard
    assert "DshCheck := DshVersionPreflightCode" in wizard
    assert "DSH 版本低于 0.2.0" in wizard
    assert "未找到 dsh 命令" in wizard
    sync = code.split("function SyncSelectedDsh", 1)[1].split(
        "procedure RegisterSelectedAgents", 1
    )[0]
    assert "lifecycle dsh-sync" in sync
    assert "LoadStringsFromFile(DetailPath, DetailLines)" in sync
    assert "dsh-sync-error.txt" in sync
    assert "[DETAIL] DeepSeek Harness" in sync


def test_installer_installs_guidance_by_default_for_selected_agent() -> None:
    """既有 Agent 选择框决定范围；勾选后自动附带指导，无第二次确认。"""
    code = _iss_code()
    wizard = code.split("procedure InitializeWizard", 1)[1].split("procedure NextButtonClick", 1)[0]
    assert "AgentPage.Add('Codex')" in wizard
    assert "AgentPage.Add('Claude Code')" in wizard
    assert "HALCON MCP 指导区块" in wizard
    register = code.split("procedure RegisterSelectedAgents", 1)[1].split("\nend;", 1)[0]
    assert "SyncSelectedAgent('Codex', 'codex', Receipt)" in register
    assert "SyncSelectedAgent('Claude Code', 'claude', Receipt)" in register
    assert "RunAgentGuidance('Codex', 'install', 'codex', Receipt)" in register
    assert "RunAgentGuidance('Claude Code', 'install', 'claude', Receipt)" in register
    assert "if WizardSilent then" in register
    assert (
        "RunAgentGuidance" not in register.split("if WizardSilent then", 1)[1].split("else", 1)[0]
    )
    assert "CreateInputOptionPage" in wizard


def test_installer_guidance_uses_original_user_and_supports_removal() -> None:
    code = _iss_code()
    helper = code.split("function RunAgentGuidance", 1)[1].split("\nend;", 1)[0]
    assert "ExecAsOriginalUser(ExePath," in helper
    assert "'guidance ' + Action + ' --client ' + Client" in helper
    uninstall = code.split("procedure RemoveClientRegistrations", 1)[1].split("\nend;", 1)[0]
    assert "RemoveTrackedClient('Codex', 'codex', UninstallReceipt)" in uninstall
    assert "RemoveTrackedClient('Claude Code', 'claude', UninstallReceipt)" in uninstall
    assert "ExecAsOriginalUser" not in code.split("function RunLifecycleUninstall", 1)[1]
    assert "指导区块" in code.split("function RunLifecycleUninstall", 1)[1]
    assert '" guidance install --client codex' in code
    assert '" guidance install --client claude' in code


def test_installer_uses_documented_command_shell() -> None:
    """注册命令必须用已文档化的 {sys} 常量，而不是未定义的 {cmd}。"""
    text = _iss_code()

    assert "ExpandConstant('{sys}\\cmd.exe')" in text
    # 未在 Inno 标准常量表中定义的简写不得出现在可执行位置。
    assert '"{cmd}"' not in text


def test_installer_registers_in_original_user_context() -> None:
    """管理员安装进程直接执行会把用户级配置写进管理员账户。"""
    text = _iss_code()

    register_body = text.split("function RegisterOneCommand", 1)[1].split("\nend;", 1)[0]
    assert "ExecAsOriginalUser(ExpandConstant('{sys}\\cmd.exe')" in register_body
    # 静默安装不得因默认勾选而写配置：两个判定函数都排除 WizardSilent。
    codex_fn = text.split("function ShouldRegisterCodex", 1)[1].split("end;", 1)[0]
    claude_fn = text.split("function ShouldRegisterClaude", 1)[1].split("end;", 1)[0]
    assert "WizardSilent" in codex_fn and "WizardSilent" in claude_fn


def test_installer_records_registration_receipt_and_failure_retry() -> None:
    """回执必须含选择结果、逐条状态与可重试命令；失败不回滚安装。"""
    text = _iss_code()
    register = text.split("procedure RegisterSelectedAgents", 1)[1].split("\nend;", 1)[0]

    # 回执写到安装根，含选择结果与逐条状态（[OK]/[FAILED] 在单条执行函数里）。
    assert "agent-registration.txt" in register
    assert "Receipt.Add('# 选择: Codex='" in register
    assert "[SKIPPED]" in register
    assert "可重试命令" in register
    one_command = text.split("function RegisterOneCommand", 1)[1].split("\nend;", 1)[0]
    assert "Receipt.Add('[OK] '" in one_command
    assert "Receipt.Add('[FAILED] '" in one_command
    # 失败只累加计数，不中断安装。
    assert "RegistrationFailures := Failures" in register
    # 完成页在存在失败时披露失败条数与可重试文件路径。
    step = text.split("procedure CurStepChanged", 1)[1]
    assert "RegistrationFailures > 0" in step
    assert "RegistrationReceiptPath" in step


def test_installer_silent_install_skips_registration_receipt_state() -> None:
    """静默安装必须在回执中留下 SKIPPED，且不执行任何注册命令。"""
    text = _iss_code()
    register = text.split("procedure RegisterSelectedAgents", 1)[1].split("\nend;", 1)[0]

    assert "if WizardSilent then" in register
    assert "[SKIPPED] 静默安装" in register
    # 静默分支里不得调用注册执行函数。
    silent_branch = register.split("if WizardSilent then", 1)[1].split("else", 1)[0]
    assert "RegisterOneCommand" not in silent_branch


def test_installer_completion_popup_points_to_receipts() -> None:
    text = _iss_code()
    step = text.split("procedure CurStepChanged", 1)[1]
    assert "接入命令已保存到：" in step
    assert "RegistrationReceiptPath" in step
    assert "Summary := Summary + '接入命令：'" not in step


def test_uninstall_checks_processes_and_cleans_only_tracked_registrations() -> None:
    """卸载前进程预检，注册清理执行在受支持的卸载上下文。"""
    text = _iss_code()
    uninstall_code = text.split(
        "{ ---------- 卸载：先清理可验证的本安装进程和原始用户注册 ---------- }", 1
    )[1]
    assert "function InitializeUninstall: Boolean" in uninstall_code
    assert "RunLifecycleUninstall('processes'" in uninstall_code
    assert "RunLifecycleUninstall('stop --force'" in uninstall_code
    assert "Result := False" in uninstall_code
    assert "RemoveTrackedClient('Codex', 'codex', UninstallReceipt)" in uninstall_code
    assert "RemoveTrackedClient('Claude Code', 'claude', UninstallReceipt)" in uninstall_code
    assert "logs\\uninstall-registration.txt" in uninstall_code
    assert "ExecAsOriginalUser" not in uninstall_code
    assert "if CurUninstallStep = usUninstall then" in uninstall_code
    assert "if CurUninstallStep <> usPostUninstall then" in uninstall_code
    assert "if UninstallSilent then" in uninstall_code


def test_uninstall_never_recursively_deletes_user_chosen_install_root() -> None:
    """安装根由用户自选，可能是 D:\\Tools 这类已含无关文件的目录。

    卸载「删除数据」只允许删本产品的 config/data/users/logs 子目录；对 {app}
    只能 RemoveDir（仅空目录才移除），不得 DelTree 递归。
    """
    text = _iss_code()
    uninstall_code = text.split(
        "{ ---------- 卸载：先清理可验证的本安装进程和原始用户注册 ---------- }", 1
    )[1]

    assert "RemoveDir(AppDir)" in uninstall_code
    assert "DelTree(AppDir," not in uninstall_code
    for sub in ("data", "config", "users", "logs"):
        assert f"DelTree(AddBackslash(AppDir) + '{sub}'" in uninstall_code


def test_installer_declares_upgrade_and_uninstall_data_policy() -> None:
    text = _iss_code()

    assert "UsePreviousAppDir=yes" in text
    assert "AppId={#MyAppId}" in text
    # 升级只清程序运行时，不删既有 config/data/users。
    install_delete = text.split("[InstallDelete]", 1)[1].split("\n[", 1)[0]
    assert "_internal" in install_delete
    assert "config" not in install_delete and "data" not in install_delete
    # 卸载默认保留数据：默认按钮是「否」，且静默卸载直接保留。
    assert "MB_DEFBUTTON2" in text
    assert "UninstallSilent" in text


def test_installer_discovers_halcon_without_hardcoding() -> None:
    text = ISS.read_text(encoding="utf-8")

    assert "HALCONROOT" in text
    assert "version.txt" in text
    assert "24.11" in text
    # InstallLocation 来自注册表，不是写死路径。
    assert "InstallLocation" in text


def test_installer_strips_trailing_backslash_from_halcon_root() -> None:
    """`"...\\HALCON\\"` 的尾部反斜杠会转义收尾引号，子进程收到损坏的路径。"""
    text = ISS.read_text(encoding="utf-8")

    assert "function TrimTrailingBackslash" in text
    # 传给 setup 的参数必须先经过裁剪函数，否则回归会悄悄失效。
    assert "TrimTrailingBackslash(Trim(HalconPage.Values[0]))" in text


def test_pyinstaller_spec_is_onedir_and_excludes_dev_tools() -> None:
    text = SPEC.read_text(encoding="utf-8")

    assert "COLLECT(" in text, "发行版必须是 onedir（onefile 每次启动解压更慢）"
    assert "pytest" in text and "excludes" in text
    assert "D:/" not in text and "D:\\\\" not in text


def test_build_script_is_parameterized_and_never_runs_installer() -> None:
    text = BUILD_SH.read_text(encoding="utf-8")

    assert "HALCON_MCP_ISCC" in text
    assert "HALCON_MCP_PY" in text
    # 构建脚本只编译，不执行安装包。
    assert "Setup.exe" in text
    assert not re.search(r"^\s*(start|cmd\s+/c|\")\s*.*Setup\.exe", text, re.MULTILINE)
    assert "frozen-only" in text


def test_build_script_audits_before_compiling() -> None:
    text = BUILD_SH.read_text(encoding="utf-8")
    audit_at = text.index('step "audit')
    compile_at = text.index('step "compile')
    assert audit_at < compile_at, "必须先审计冻结产物再编译安装包"


def test_pyinstaller_spec_ships_external_python_runtime_worker() -> None:
    """独立 HALCON Python 通过 -m 启动，不能依赖 PyInstaller PYZ 内的模块。

    发行包需要在 _internal/worker_source/halcon_mcp/{__init__.py,runtime/*.py}
    保留可直接导入的项目源文件；官方 halcon 绑定仍不随包分发。
    """
    text = SPEC.read_text(encoding="utf-8")
    assert "WORKER_IMPORT_SOURCES" in text
    assert "datas=WORKER_IMPORT_SOURCES" in text
    assert 'filename.endswith(".py")' in text
    assert '"worker_source/halcon_mcp/runtime"' in text
    assert 'os.path.join(SRC, "halcon_mcp", "__init__.py")' in text
    assert 'excludes=["pytest", "ruff", "mypy", "tests", "halcon"]' in text


def test_frozen_worker_pythonpath_excludes_pyinstaller_extensions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The external HALCON Python must not see the frozen Python's _ctypes.pyd."""
    from halcon_mcp.runtime.controller import dll_env

    internal = tmp_path / "_internal"
    internal.mkdir()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(internal), raising=False)
    env = dll_env({"PATH": "", "PYTHONPATH": ""})
    assert env["PYTHONPATH"].split(os.pathsep)[0] == str(internal / "worker_source")
    assert str(internal) not in env["PYTHONPATH"].split(os.pathsep)


def test_audit_rejects_missing_external_runtime_worker(workdir: Path) -> None:
    """发行包主 exe 即使能展示 MCP 工具，缺独立 Worker 模块也须拒绝发布。"""
    staging = _staging(workdir / "frozen")
    (staging / "_internal/worker_source/halcon_mcp/runtime/worker.py").unlink()
    problems = packaging.audit_staging(staging)
    assert any("Worker" in problem and "worker.py" in problem for problem in problems)


def test_build_requires_frozen_runtime_e2e_before_compiling() -> None:
    """冻结主 EXE 能启动不足以放行 Setup，必须真实启动外部 Worker。"""
    script = BUILD_SH.read_text(encoding="utf-8")
    assert script.index("probe_frozen_runtime.py") < script.index('step "compile (Inno Setup)"')
    assert 'if [ "$STATUS" -ne 0 ]; then' in script
    assert "PACKAGING_BUILD: FAIL (release gate)" in script


def test_spec_worker_sources_are_importable_without_checkout(workdir: Path) -> None:
    """按真实 spec 数据清单装配源码，外部 Python 只从发行目录导入。"""
    import shutil

    namespace: dict[str, object] = {"SPECPATH": str(SPEC.parent)}
    source = SPEC.read_text(encoding="utf-8").split("\na = Analysis(", 1)[0]
    exec(compile(source, str(SPEC), "exec"), namespace)
    staging = workdir / "frozen"
    staging.mkdir()
    (staging / "halcon-mcp.exe").write_bytes(b"MZ fake")
    for origin, destination in namespace["WORKER_IMPORT_SOURCES"]:
        target = staging / "_internal" / destination / Path(origin).name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(origin, target)
    assert packaging.audit_staging(staging, runtime_python=Path(sys.executable)) == []


@pytest.mark.parametrize("damage", ["missing", "invalid_python", "missing_dependency", "early_exit"])
def test_external_worker_audit_rejects_unusable_parser(workdir: Path, damage: str) -> None:
    """文件齐全仍需用隔离的外部 Python 验证诊断依赖能实际导入。"""
    staging = _staging(workdir / "frozen")
    parser = staging / "_internal/worker_source/halcon_mcp/readers/source.py"
    parser.parent.mkdir(parents=True, exist_ok=True)
    if damage == "missing":
        parser.unlink(missing_ok=True)
    else:
        parser.write_text(
            {
                "invalid_python": "def broken(:",
                "missing_dependency": "import missing_worker_dependency",
                "early_exit": "raise SystemExit(0)",
            }[damage],
            encoding="utf-8",
        )
    problems = packaging.audit_staging(staging, runtime_python=Path(sys.executable))
    assert problems
    if damage == "early_exit":
        assert any("未完成" in problem for problem in problems)
    else:
        assert any("source.py" in problem or "readers.source" in problem for problem in problems)
