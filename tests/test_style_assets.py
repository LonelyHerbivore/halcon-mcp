import hashlib
import json
from pathlib import Path

import pytest

from halcon_mcp.assets import bundled_files
from halcon_mcp.cli.main import main
from halcon_mcp.guidance import BEGIN, END, GUIDANCE_TEXT, update_guidance
from halcon_mcp.installer import lifecycle

ROOT = Path(__file__).parents[1]
def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _skill(path: Path, name: str) -> str:
    content = path.read_text(encoding="utf-8")
    parts = content.split("---", 2)
    assert len(parts) == 3
    assert f"name: {name}" in parts[1]
    return parts[2].lstrip()


@pytest.mark.parametrize("name", ["halcon-style-author", "halcon-style-develop"])
def test_skill_manual_only_frontmatter_and_guard(name: str) -> None:
    content = bundled_files(f"skills/{name}")["SKILL.md"].decode()
    frontmatter = content.split("---", 2)[1]
    assert frontmatter.splitlines()[1] == f"name: {name}"
    description = next(line for line in frontmatter.splitlines() if line.startswith("description:"))
    assert description.startswith("description: MANUAL-ONLY：")
    assert "disable-model-invocation: true" in frontmatter
    body = _skill(ROOT / f"src/halcon_mcp/assets/skills/{name}/SKILL.md", name)
    assert body.splitlines()[0].startswith("守卫：")
    if name == "halcon-style-author":
        assert "无用户显式请求则立即中止，不写文件" in body
        assert "自动开发任务只使用 halcon-style-develop" not in body
        assert "仅用户显式调用或明确要求运行 halcon-style-develop" in body
        assert "不自动链式调用 develop" in body
    else:
        assert body.splitlines()[0] == (
            "守卫：先核对本次用户是否显式调用或明确要求运行 halcon-style-develop；"
            "无用户显式请求则立即中止，不得自行进入审查门流程，按用户当前需求处理。"
        )
        assert "只有用户显式调用或明确要求运行本 Skill 时" in body
        assert "完整 Pre-review 与独立只读审查流程" in body
        assert "默认按最终代码处理" not in body
        assert "创建或修改将保留/交付" not in description
        assert "## 豁免与晋级" in body
        assert "halcon-mcp style use default --dest <项目根>" in body
        assert "reviewed_files" in body and "code_sha256" in body
        assert "最多 3 轮" in body
        assert "REVIEW_DEGRADED" in body


@pytest.mark.parametrize("name", ["halcon-style-author", "halcon-style-develop"])
def test_codex_manual_only_sidecar_is_bundled_and_digested(name: str) -> None:
    files = bundled_files(f"skills/{name}")
    sidecar = files["agents/openai.yaml"].decode("ascii")
    assert sidecar.startswith("interface:\n")
    assert '  display_name: "HALCON Style ' in sidecar
    assert '  short_description: "Manual-only ' in sidecar
    assert "\npolicy:\n  allow_implicit_invocation: false\n" in sidecar
    without_sidecar = {path: data for path, data in files.items() if path != "agents/openai.yaml"}
    assert lifecycle._asset_digest(files) != lifecycle._asset_digest(without_sidecar)


def test_default_profile_sections_metadata_and_packaging() -> None:
    files = bundled_files("style/default")
    document = files["HALCON_CODING_STANDARDS.md"].decode()
    headings = [line for line in document.splitlines() if line.startswith("## ")]
    assert headings == [
        "## 1. 命名规范", "## 2. 代码格式", "## 3. 算法实现", "## 4. 参数管理",
        "## 5. 性能规范", "## 6. 稳定性与异常处理", "## 7. 代码维护", "## 8. 最终交付文件",
    ]
    for phrase in ("`**/*.hdev`", "`**/*.hdpl`", "`**/*.hdvp`", "probe_", "diag_", "test_",
                   "* @halcon:probe", "experiments", "logs"):
        assert phrase in document
    metadata = json.loads(files["metadata.json"])
    assert set(metadata) == {
        "schema_version", "name", "version", "updated_at", "halcon_version",
        "source_summary", "skill_version", "origin_sha256", "files", "inherits", "forbidden_operators",
        "template_source",
    }
    assert metadata["schema_version"] == 2
    assert metadata["inherits"] == ["engineering"]
    assert metadata["version"] == "6" and metadata["template_source"] == "default@6"
    assert metadata["files"] == {name: _sha(raw) for name, raw in files.items() if name != "metadata.json"}
    assert json.loads(files["r02.json"])["confirmed"]["indent_width"] == 4
    assert "default v6" in files["templates_and_checklist.md"].decode()
    assert "[r02.json](r02.json)" in document
    assert metadata["name"] == "default"
    assert metadata["files"]["HALCON_CODING_STANDARDS.md"] == _sha(files["HALCON_CODING_STANDARDS.md"])
    assert metadata["origin_sha256"] == metadata["files"]["HALCON_CODING_STANDARDS.md"]
    assert all("\\" not in path and not path.startswith("/") for path in metadata["files"])
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    spec = (ROOT / "packaging/halcon-mcp.spec").read_text(encoding="utf-8")
    assert 'packages = ["src/halcon_mcp"]' in pyproject
    assert "including its non-Python assets" in pyproject
    assert 'ASSET_DIR = os.path.join(SRC, "halcon_mcp", "assets")' in spec
    assert "for current, dirs, files in os.walk(ASSET_DIR):" in spec
    assert "datas=[*WORKER_IMPORT_SOURCES, *ASSET_DATAS," in spec
    assert 'name != "__pycache__"' in spec and '".pyc", ".pyo"' in spec
    assert "metadata.json" not in metadata["files"]
    assert "profile-layout.md" in bundled_files(
        "skills/halcon-style-author/references"
    )
    layout = bundled_files("skills/halcon-style-author/references")["profile-layout.md"].decode()
    assert "default@6" in layout and "r02.json" in layout and "schema 3" in layout
    assert all(key in layout for key in json.loads(files["r02.json"])["confirmed"])
    assert 'style scan "<path>" --samples --format json' in bundled_files("skills/halcon-style-author")["SKILL.md"].decode()
    assert 'style scan "<项目根>" --format json' in bundled_files("skills/halcon-style-develop")["SKILL.md"].decode()


def test_precompiled_skill_scripts_do_not_change_bundled_assets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected = bundled_files("skills/halcon-style-author")
    root = tmp_path / "skills/halcon-style-author"
    for name, raw in expected.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(raw)
    cache = root / "scripts/__pycache__"
    cache.mkdir()
    (cache / "approved_examples.cpython-312.pyc").write_bytes(b"local bytecode")
    (root / "scripts/approved_examples.pyc").write_bytes(b"local bytecode")
    monkeypatch.setattr("halcon_mcp.assets.files", lambda _: tmp_path)
    assert bundled_files("skills/halcon-style-author") == expected


def test_manual_author_evidence_retention_and_develop_consumption() -> None:
    files = bundled_files("skills/halcon-style-author")
    skill = files["SKILL.md"].decode()
    layout = files["references/profile-layout.md"].decode()
    entry = skill.split("## 入口 1")[1].split("## 入口 2")[0]
    for term in (
        "--samples --format json", "原始 JSON", "typography", "read_hdevelop_code",
        "expected_sha256", "排版与注释习惯", "调用", "逗号", "赋值间距", "阶段空行",
        "注释语言、格式、密度、位置", "分母", "置信度", "不一致", "逐项选定", "五要素",
        "未确认", "样本不足", "r02.json", "confirmed", "不自动继承 default R02",
        "3–5 段", "5–20 行", "≤300 行", "逐段批准", "来源说明", "零段", "examples.md",
        "不进入文件、索引、日志或回执", "template_source", "origin_sha256", "r02.mode=project",
    ):
        assert term in entry
    assert "## 排版与注释（必填）" in layout and "## 个人示例（可选）" in layout
    assert "scripts/approved_examples.py" in files and "../scripts/approved_examples.py" in layout
    assert "获批数量" in skill and "全局和项目中实际生成文件" in layout
    develop = bundled_files("skills/halcon-style-develop")["SKILL.md"].decode()
    assert "已确认的个人规则优先于模板" in develop and "零段时无需该文件" in develop
    assert "人工核对空行、注释语言、密度、位置和目的" in develop


def test_hard_cards_engineering_baseline_and_skill_gate_contract() -> None:
    document = bundled_files("style/default")["HALCON_CODING_STANDARDS.md"].decode()
    cards = document.split("**R")[1:]
    assert len(cards) == 13
    for card in cards:
        assert "severity: hard" in card
        for field in ("适用对象", "满足条件", "反例", "所需证据", "PASS·FAIL·UNVERIFIED"):
            assert field in card
    assert "注释替代证明为 FAIL" in document
    baseline = bundled_files("style/engineering")
    metadata = json.loads(baseline["metadata.json"])
    assert metadata["files"]["HALCON_CODING_STANDARDS.md"] == _sha(baseline["HALCON_CODING_STANDARDS.md"])
    body = baseline["HALCON_CODING_STANDARDS.md"].decode()
    for rule in ("E01", "E02", "E03"):
        assert f"## {rule}" in body
    develop = bundled_files("skills/halcon-style-develop")["SKILL.md"].decode()
    for field in ("style_verdict", "execution_status", "accuracy_status", "evidence_status",
                  "gate_verdict", "framework_effectiveness", "approval_source", "parent_budget",
                  "new_budget", "review_round_<n>.md", "review_session", "Pre-review",
                  "rule_self_consistency_acceptance_rate", "golden_accuracy"):
        assert field in develop
    assert "重开次数不设硬上限" in develop
    layout = bundled_files("skills/halcon-style-author/references")["profile-layout.md"].decode()
    assert "scope: universal | project-specific" in layout
    assert "severity: hard | advisory" in layout
    assert "schema 1 → 2 迁移" in layout


def test_guidance_text_is_english_and_style_workflow_is_manual_only() -> None:
    assert GUIDANCE_TEXT.isascii()
    assert "MUST load the `halcon-style-develop` skill" not in GUIDANCE_TEXT
    assert "`halcon-style-develop` and `halcon-style-author` are manual-only skills" in GUIDANCE_TEXT
    assert "only when the user explicitly invokes or requests it" in GUIDANCE_TEXT
    assert "Never auto-load them or start the style workflow on your own" in GUIDANCE_TEXT
    assert "without running `halcon-mcp style use`, creating `halcon-mcp/`" in GUIDANCE_TEXT
    assert "do not run its style scan or start an independent reviewer" in GUIDANCE_TEXT
    assert "report that style acceptance was not performed" in GUIDANCE_TEXT
    assert "When the user explicitly invokes `halcon-style-develop`" in GUIDANCE_TEXT
    assert "Follow the skill's full pre-review and independent read-only review workflow" in GUIDANCE_TEXT


@pytest.mark.parametrize("filename", ["CLAUDE.md", "AGENTS.md"])
def test_guidance_upgrade_replaces_legacy_automatic_style_workflow(
    tmp_path: Path, filename: str,
) -> None:
    path = tmp_path / filename
    prefix, suffix = "user-before\n\n", "\nuser-after\n"
    legacy = "## HALCON Coding Style\nBefore editing, you MUST load the `halcon-style-develop` skill."
    path.write_text(prefix + BEGIN + "\n" + legacy + "\n" + END + "\n" + suffix, encoding="utf-8")
    assert update_guidance(path).status == "updated"
    upgraded = path.read_text(encoding="utf-8")
    assert upgraded == prefix + BEGIN + "\n" + GUIDANCE_TEXT.rstrip() + "\n" + END + "\n" + suffix
    assert legacy not in upgraded
    assert update_guidance(path).status == "unchanged"


def test_guidance_create_idempotent_update_remove_preserves_outside(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "CLAUDE.md"
    prefix, suffix = "user-before" + chr(10), chr(10) + "user-after" + chr(10)
    path.write_text(prefix + suffix, encoding="utf-8")
    result = update_guidance(path)
    assert result.status == "updated"
    first = path.read_text(encoding="utf-8")
    assert first.startswith(prefix) and suffix in first
    assert first.count(BEGIN) == first.count(END) == 1
    assert "## HALCON Coding Style" in first
    assert "MUST load the `halcon-style-develop` skill" not in first
    assert "manual-only skills" in first
    assert "report that style acceptance was not performed" in first
    assert "halcon-mcp style use default --dest" in first
    assert "independent reviewer" in first
    assert update_guidance(path).status == "unchanged"
    assert path.read_text(encoding="utf-8") == first

    monkeypatch.setattr("halcon_mcp.guidance.GUIDANCE_TEXT", GUIDANCE_TEXT + "\n升级路由测试")
    assert update_guidance(path).status == "updated"
    updated = path.read_text(encoding="utf-8")
    assert "升级路由测试" in updated
    assert updated.startswith(prefix) and suffix in updated
    assert update_guidance(path, "remove").status == "removed"
    assert path.read_text(encoding="utf-8") == prefix + suffix
    monkeypatch.setattr("halcon_mcp.guidance.GUIDANCE_TEXT", GUIDANCE_TEXT)
    block = BEGIN + chr(10) + GUIDANCE_TEXT.rstrip() + chr(10) + END
    path.write_text(prefix + chr(10) + block + chr(10) + suffix, encoding="utf-8")
    assert update_guidance(path).status == "unchanged"
    assert update_guidance(path, "remove").status == "removed"
    assert path.read_text(encoding="utf-8") == prefix + suffix
    assert update_guidance(path, "remove").status == "missing"


def test_original_user_paths_and_custom_harness_roots(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    profile = tmp_path / "logged-in-user"
    codex = tmp_path / "codex-home"
    claude = tmp_path / "claude-config"
    dsh = tmp_path / "dsh-home"
    monkeypatch.setenv("USERPROFILE", str(profile))
    monkeypatch.setenv("CODEX_HOME", str(codex))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude))
    monkeypatch.delenv("DSH_HOME", raising=False)
    assert lifecycle._skills_root("codex") == codex / "skills"
    assert lifecycle._skills_root("claude") == claude / "skills"
    assert lifecycle._skills_root("antigravity") == profile / ".gemini" / "config" / "skills"
    assert lifecycle._skills_root("dsh") == profile / ".dsh" / "skills"
    monkeypatch.setenv("DSH_HOME", str(dsh))
    assert lifecycle._skills_root("dsh") == dsh / "skills"
    assert profile / ".halcon-mcp" / "style" / "default" == Path(
        str(profile / ".halcon-mcp" / "style" / "default")
    )


def test_skills_install_upgrade_owner_checksums_and_uninstall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = tmp_path / "user"
    root = tmp_path / "install"
    monkeypatch.setenv("USERPROFILE", str(user))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    skill_root = user / ".agents" / "skills"

    first = lifecycle.sync_assets("codex", root)
    assert first["results"] == {
        "halcon-style-author": "installed", "halcon-style-develop": "installed", "default": "installed",
    }
    owners_path = root / lifecycle.OWNERS_FILE
    owners = json.loads(owners_path.read_text(encoding="utf-8"))
    for name in ("halcon-style-author", "halcon-style-develop"):
        record = owners["assets"]["skills"]["codex"][name]
        assert Path(record["path"]) == skill_root / name
        assert record["sha256"] == lifecycle._asset_digest(bundled_files(f"skills/{name}"))
        assert record["sha256"] == lifecycle._asset_digest(lifecycle._directory_files(skill_root / name) or {})
    author = bundled_files("skills/halcon-style-author")
    for relative in ("references/profile-layout.md", "scripts/approved_examples.py"):
        assert (skill_root / "halcon-style-author" / relative).read_bytes() == author[relative]
        assert lifecycle._asset_digest(author) != lifecycle._asset_digest(
            {key: raw for key, raw in author.items() if key != relative}
        )
    default_path = user / ".halcon-mcp/style/default"
    default_record = owners["assets"]["default"]
    assert default_record["sha256"] == lifecycle._asset_digest(bundled_files("style/default"))
    assert (default_path / "r02.json").read_bytes() == bundled_files("style/default")["r02.json"]
    assert Path(default_record["path"]) == default_path
    assert default_record["sha256"] == lifecycle._asset_digest(lifecycle._directory_files(default_path) or {})

    develop_path = skill_root / "halcon-style-develop"
    old_develop = {"SKILL.md": (develop_path / "SKILL.md").read_bytes()}
    (develop_path / "agents/openai.yaml").unlink()
    (develop_path / "agents").rmdir()
    owners["assets"]["skills"]["codex"]["halcon-style-develop"]["sha256"] = (
        lifecycle._asset_digest(old_develop)
    )
    owners_path.write_text(json.dumps(owners), encoding="utf-8")
    migrated = lifecycle.sync_assets("codex", root)
    assert migrated["results"]["halcon-style-develop"] == "updated"
    assert not migrated["backups"]
    assert (develop_path / "agents/openai.yaml").is_file()
    assert not list(skill_root.glob("*.bak-*"))
    migrated_owners = json.loads(owners_path.read_text(encoding="utf-8"))
    migrated_record = migrated_owners["assets"]["skills"]["codex"]["halcon-style-develop"]
    assert migrated_record["sha256"] == lifecycle._asset_digest(
        lifecycle._directory_files(develop_path) or {}
    )
    assert lifecycle.verify_assets("codex", root)["ok"]

    (develop_path / "agents/openai.yaml").unlink()
    (develop_path / "agents").rmdir()
    modified_old = old_develop["SKILL.md"] + b"\nmanual edit\n"
    (develop_path / "SKILL.md").write_bytes(modified_old)
    modified_upgrade = lifecycle.sync_assets("codex", root)
    assert modified_upgrade["results"]["halcon-style-develop"] == "updated_with_backup"
    modified_backup = Path(modified_upgrade["backups"]["halcon-style-develop"])
    assert lifecycle._directory_files(modified_backup) == {"SKILL.md": modified_old}
    assert (develop_path / "agents/openai.yaml").is_file()
    assert lifecycle.verify_assets("codex", root)["ok"]

    repeated = lifecycle.sync_assets("codex", root)
    assert repeated["results"] == {
        "halcon-style-author": "updated", "halcon-style-develop": "updated", "default": "unchanged",
    }
    assert repeated["backups"] == {}
    assert list((user / ".halcon-mcp").glob(".bak-*")) == [modified_backup.parent.parent]
    assert set(repeated["skill_receipts"].values()) == {"直接更新"}
    assert not list(skill_root.glob("*.bak-*"))

    original = lifecycle._read_skill_files
    monkeypatch.setattr(
        lifecycle, "_read_skill_files",
        lambda name: {**original(name), "SKILL.md": original(name)["SKILL.md"] + b"\nupgrade\n"}
        if name == "halcon-style-develop" else original(name),
    )
    upgrade = lifecycle.sync_assets("codex", root)
    assert upgrade["results"]["halcon-style-develop"] == "updated"
    assert "upgrade" in (skill_root / "halcon-style-develop/SKILL.md").read_text(encoding="utf-8")
    removed = lifecycle.remove_assets(root)["results"]
    assert removed == {
        "codex/halcon-style-author": "removed",
        "codex/halcon-style-develop": "removed",
        "default": "removed",
    }
    assert not (skill_root / "halcon-style-author").exists()
    assert not (skill_root / "halcon-style-develop").exists()
    assert not (skill_root / "halcon-style-develop/agents").exists()
    assert not (user / ".halcon-mcp/style/default").exists()
    assert lifecycle.remove_assets(root)["results"] == {}


@pytest.mark.parametrize("modified", [False, True])
def test_skill_receipt_and_backup_root_follow_actual_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
    modified: bool,
) -> None:
    user, root = tmp_path / "user", tmp_path / "install"
    product_home = user / ".halcon-mcp"
    monkeypatch.setenv("USERPROFILE", str(user))
    monkeypatch.setenv("HALCON_MCP_STYLE_HOME", str(product_home / "style"))
    monkeypatch.setenv("HALCON_MCP_SKILL_BACKUP_RUN", "receipt-run")
    monkeypatch.delenv("CODEX_HOME", raising=False)
    lifecycle.sync_assets("codex", root)
    assert not list(product_home.glob(".bak-*"))
    if modified:
        path = user / ".agents/skills/halcon-style-develop/SKILL.md"
        path.write_bytes(b"user modified skill")
    assert main([
        "--home", str(root), "lifecycle", "skills-sync", "--client", "codex", "--asset-report",
    ]) == 0
    capsys.readouterr()
    text = (root / "logs/skills-sync-result.json").read_text(encoding="utf-8")
    report = json.loads(text)
    assert ("备份" in text) == modified
    assert report["skill_receipts"]["halcon-style-author"] == "直接更新"
    backup_roots = list(product_home.glob(".bak-*"))
    if modified:
        assert len(backup_roots) == 1
        assert [path.name for path in backup_roots[0].iterdir()] == ["codex"]
        backup = backup_roots[0] / "codex/halcon-style-develop"
        assert [path.name for path in backup.parent.iterdir()] == ["halcon-style-develop"]
        assert (backup / "SKILL.md").read_bytes() == b"user modified skill"
        assert report["backups"] == {"halcon-style-develop": str(backup)}
        assert str(backup) in report["skill_receipts"]["halcon-style-develop"]
    else:
        assert backup_roots == [] and report["backups"] == {}
        assert set(report["skill_receipts"].values()) == {"直接更新"}
    script = (ROOT / "packaging/halcon-mcp.iss").read_text(encoding="utf-8")
    summary = script.split("if (Client = 'codex')", 1)[1].split("Result := True;", 1)[0]
    assert "备份" not in summary


def test_user_skills_are_backed_up_before_update_and_uninstall_preserves_backups(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = tmp_path / "user"
    root = tmp_path / "install"
    monkeypatch.setenv("USERPROFILE", str(user))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    skill_root = user / ".agents/skills"
    custom = skill_root / "halcon-style-author/SKILL.md"
    custom.parent.mkdir(parents=True)
    custom.write_text("user custom skill", encoding="utf-8")

    result = lifecycle.sync_assets("codex", root)
    assert result["results"]["halcon-style-author"] == "updated_with_backup"
    custom_backup = Path(result["backups"]["halcon-style-author"])
    assert custom_backup.parent.name == "codex"
    assert custom_backup.parent.parent.parent == user / ".halcon-mcp"
    assert not list(skill_root.glob("*.bak-*"))
    assert (custom_backup / "SKILL.md").read_text(encoding="utf-8") == "user custom skill"
    assert custom.read_bytes() == lifecycle._read_skill_files("halcon-style-author")["SKILL.md"]
    owned = skill_root / "halcon-style-develop/SKILL.md"
    modified = owned.read_bytes() + b"\nuser edit"
    owned.write_bytes(modified)
    updated = lifecycle.sync_assets("codex", root)
    assert updated["results"]["halcon-style-develop"] == "updated_with_backup"
    owned_backup = Path(updated["backups"]["halcon-style-develop"])
    assert (owned_backup / "SKILL.md").read_bytes() == modified
    assert owned.read_bytes() == lifecycle._read_skill_files("halcon-style-develop")["SKILL.md"]
    owners = json.loads((root / lifecycle.OWNERS_FILE).read_text(encoding="utf-8"))
    record = owners["assets"]["skills"]["codex"]["halcon-style-develop"]
    assert record["backup_path"] == str(owned_backup)
    assert record["sha256"] == lifecycle._asset_digest(lifecycle._read_skill_files("halcon-style-develop"))
    owned.write_bytes(modified)
    removed = lifecycle.remove_assets(root)["results"]
    assert removed["codex/halcon-style-author"] == "removed"
    assert removed["codex/halcon-style-develop"] == "preserved_modified"
    assert removed["default"] == "removed"
    assert not custom.exists() and owned.exists()
    assert (custom_backup / "SKILL.md").is_file() and (owned_backup / "SKILL.md").is_file()


@pytest.mark.parametrize("kind", ["file", "symlink", "dangling_symlink"])
def test_same_name_skill_file_or_link_is_backed_up(
    tmp_path: Path, kind: str,
) -> None:
    path = tmp_path / "halcon-style-develop"
    target = tmp_path / "original"
    if kind == "file":
        path.write_bytes(b"user skill file")
    else:
        if kind == "symlink":
            target.mkdir()
            (target / "SKILL.md").write_bytes(b"linked skill")
        try:
            path.symlink_to(target, target_is_directory=True)
        except OSError as exc:
            pytest.skip(f"当前账户无法创建符号链接: {exc}")
        original_link = path.readlink()
    files = {"SKILL.md": b"bundled skill"}
    status, record = lifecycle._install_skill(
        path, files, None, lambda name: tmp_path / ".halcon-mcp/.bak-20261201123456/codex" / name,
    )
    assert status == "updated_with_backup" and record is not None
    backup = Path(record["backup_path"])
    assert path.is_dir() and not path.is_symlink()
    assert (path / "SKILL.md").read_bytes() == files["SKILL.md"]
    if kind == "file":
        assert backup.read_bytes() == b"user skill file"
    else:
        assert backup.is_symlink() and backup.readlink() == original_link
        if kind == "symlink":
            assert (target / "SKILL.md").read_bytes() == b"linked skill"
        else:
            assert not target.exists()


def test_skill_backup_collision_and_failure_preserve_original(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(lifecycle.time, "strftime", lambda _: "20261201123456")
    monkeypatch.setenv("HALCON_MCP_STYLE_HOME", str(tmp_path / "product/style"))
    monkeypatch.delenv("HALCON_MCP_SKILL_BACKUP_RUN", raising=False)
    path = tmp_path / "halcon-style-author"
    path.mkdir()
    (path / "custom.txt").write_bytes(b"user content")
    collision = tmp_path / "product/.bak-20261201123456"
    collision.mkdir(parents=True)
    backup_root = lifecycle._skill_backup_root({})
    assert backup_root.name == collision.name + "-1"
    status, record = lifecycle._install_skill(
        path, {"SKILL.md": b"new"}, None, lambda name: backup_root / "codex" / name,
    )
    assert status == "updated_with_backup" and record is not None
    backup = Path(record["backup_path"])
    assert (backup / "custom.txt").read_bytes() == b"user content"
    assert collision.is_dir()

    def fail_move(src: str, dst: str) -> str:
        raise OSError("备份失败测试")

    monkeypatch.setattr(lifecycle.shutil, "move", fail_move)
    with pytest.raises(lifecycle.LifecycleError, match="skill 备份失败"):
        lifecycle._install_skill(
            path, {"SKILL.md": b"next"}, None,
            lambda name: lifecycle._skill_backup_root({}) / "codex" / name,
        )
    assert (path / "SKILL.md").read_bytes() == b"new"
    assert (backup / "custom.txt").read_bytes() == b"user content"


def test_selected_clients_share_install_backup_root_and_leave_other_clients_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, root = tmp_path / "user", tmp_path / "install"
    product_home = tmp_path / "custom-product"
    monkeypatch.setenv("USERPROFILE", str(user))
    monkeypatch.setenv("HALCON_MCP_STYLE_HOME", str(product_home / "style"))
    monkeypatch.setenv("HALCON_MCP_SKILL_BACKUP_RUN", "installation-run")
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    selected_roots = (user / ".agents/skills", user / ".claude/skills")
    for skill_root in selected_roots:
        for name in ("halcon-style-author", "halcon-style-develop"):
            path = skill_root / name / "SKILL.md"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"user skill")
    unselected = user / ".dsh/skills/halcon-style-develop/SKILL.md"
    unselected.parent.mkdir(parents=True)
    unselected.write_bytes(b"unselected skill")
    codex = lifecycle.sync_assets("codex", root)
    claude = lifecycle.sync_assets("claude", root)
    backup_roots = {
        Path(path).parent.parent
        for result in (codex, claude) for path in result["backups"].values()
    }
    assert len(backup_roots) == 1
    backup_root = backup_roots.pop()
    assert backup_root.parent == product_home
    assert sorted(path.name for path in backup_root.iterdir()) == ["claude", "codex"]
    for result in (codex, claude):
        assert set(result["backups"]) == {"halcon-style-author", "halcon-style-develop"}
        for path in result["backups"].values():
            assert (Path(path) / "SKILL.md").read_bytes() == b"user skill"
    for skill_root in selected_roots:
        assert not list(skill_root.glob("*.bak-*"))
    assert unselected.read_bytes() == b"unselected skill"
    lifecycle.remove_assets(root)
    assert unselected.read_bytes() == b"unselected skill"
    assert len(list(backup_root.glob("*/*/SKILL.md"))) == 4


def test_partial_skill_failure_keeps_ownership_and_shared_backup_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, root = tmp_path / "user", tmp_path / "install"
    monkeypatch.setenv("USERPROFILE", str(user))
    monkeypatch.setenv("HALCON_MCP_SKILL_BACKUP_RUN", "partial-installation")
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    for directory in (user / ".agents/skills", user / ".claude/skills"):
        path = directory / "halcon-style-author/SKILL.md"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"custom author")
    original = lifecycle._read_skill_files

    def fail_develop(name: str) -> dict[str, bytes]:
        if name == "halcon-style-develop":
            raise lifecycle.LifecycleError("第二个 skill 失败测试")
        return original(name)

    monkeypatch.setattr(lifecycle, "_read_skill_files", fail_develop)
    with pytest.raises(lifecycle.LifecycleError, match="第二个 skill 失败"):
        lifecycle.sync_assets("codex", root)
    owners = json.loads((root / lifecycle.OWNERS_FILE).read_text(encoding="utf-8"))
    installed = owners["assets"]["skills"]["codex"]["halcon-style-author"]
    assert installed["sha256"] == lifecycle._asset_digest(original("halcon-style-author"))
    first_backup = Path(installed["backup_path"])
    assert (first_backup / "SKILL.md").read_bytes() == b"custom author"
    monkeypatch.setattr(lifecycle, "_read_skill_files", original)
    result = lifecycle.sync_assets("claude", root)
    assert Path(result["backups"]["halcon-style-author"]).parent.parent == first_backup.parent.parent


def test_unverified_harness_gets_manual_guidance_and_default_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = tmp_path / "user"
    root = tmp_path / "install"
    monkeypatch.setenv("USERPROFILE", str(user))
    result = lifecycle.sync_assets("unknown-harness", root)
    assert result["results"] == {"skills": "manual_install_required", "default": "installed"}
    assert result["skills_root"] is None
    assert (user / ".halcon-mcp/style/default/HALCON_CODING_STANDARDS.md").is_file()


def test_antigravity_and_dsh_skills_install_to_configured_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = tmp_path / "user"
    root = tmp_path / "install"
    dsh_home = tmp_path / "custom-dsh"
    monkeypatch.setenv("USERPROFILE", str(user))
    monkeypatch.delenv("DSH_HOME", raising=False)

    antigravity_skills = user / ".gemini" / "config" / "skills"
    antigravity = lifecycle.sync_assets("antigravity", root)
    assert antigravity["skills_root"] == str(antigravity_skills)
    assert antigravity["results"] == {
        "halcon-style-author": "installed",
        "halcon-style-develop": "installed",
        "default": "installed",
    }
    for name in ("halcon-style-author", "halcon-style-develop"):
        assert (antigravity_skills / name / "SKILL.md").is_file()

    monkeypatch.setenv("DSH_HOME", str(dsh_home))
    dsh_skills = dsh_home / "skills"
    dsh = lifecycle.sync_assets("dsh", root)
    assert dsh["skills_root"] == str(dsh_skills)
    assert dsh["results"] == {
        "halcon-style-author": "installed",
        "halcon-style-develop": "installed",
        "default": "unchanged",
    }
    for name in ("halcon-style-author", "halcon-style-develop"):
        assert (dsh_skills / name / "SKILL.md").is_file()

    owners = json.loads((root / lifecycle.OWNERS_FILE).read_text(encoding="utf-8"))
    skills = owners["assets"]["skills"]
    assert set(skills) == {"antigravity", "dsh"}
    assert Path(skills["antigravity"]["halcon-style-author"]["path"]) == (
        antigravity_skills / "halcon-style-author"
    )
    assert Path(skills["dsh"]["halcon-style-develop"]["path"]) == (
        dsh_skills / "halcon-style-develop"
    )

    removed = lifecycle.remove_assets(root)["results"]
    for client in ("antigravity", "dsh"):
        for name in ("halcon-style-author", "halcon-style-develop"):
            assert removed[f"{client}/{name}"] == "removed"
    assert removed["default"] == "removed"
    for skill_root in (antigravity_skills, dsh_skills):
        assert not (skill_root / "halcon-style-author").exists()
        assert not (skill_root / "halcon-style-develop").exists()


def test_default_upgrade_preserves_user_edits_and_lifecycle_cli_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    user, root = tmp_path / "user", tmp_path / "install"
    monkeypatch.setenv("USERPROFILE", str(user))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    lifecycle.sync_assets("claude", root)
    document = user / ".halcon-mcp/style/default/HALCON_CODING_STANDARDS.md"
    document.write_text(document.read_text(encoding="utf-8") + "\n林爷的本地修改\n", encoding="utf-8")
    added_file = document.parent / "user-notes.md"
    added_file.write_text("用户自有文件", encoding="utf-8")
    assert lifecycle.sync_assets("claude", root)["results"]["default"] == "preserved_modified"
    assert "林爷的本地修改" in document.read_text(encoding="utf-8")
    assert added_file.read_text(encoding="utf-8") == "用户自有文件"

    assert main([
        "--home", str(root), "lifecycle", "skills-sync", "--client", "claude", "--asset-report",
    ]) == 0
    capsys.readouterr()
    report = json.loads((root / "logs/skills-sync-result.json").read_text(encoding="utf-8"))
    assert report["results"]["default"] == "preserved_modified"
    assert (user / ".claude/skills/halcon-style-author/SKILL.md").is_file()
    assert main(["--home", str(root), "lifecycle", "assets-remove"]) == 0
    capsys.readouterr()
    assert document.exists()
