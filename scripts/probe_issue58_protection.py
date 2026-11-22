#!/usr/bin/env python
"""#58：官方 HDevelop 转换 PoC；仅操作本票自行制作的 D 盘样本。"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / 'src'))

from halcon_mcp.writers.hdevelop import (  # noqa: E402
    BodyItem,
    Parameter,
    ProcedureSpec,
    render,
    render_program,
)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def isolated_env(work: Path) -> tuple[dict[str, str], dict[str, str]]:
    names = {'TEMP': 'Temp', 'TMP': 'Temp', 'TMPDIR': 'Temp', 'HOME': 'Home',
             'USERPROFILE': 'Home', 'APPDATA': 'Roaming', 'LOCALAPPDATA': 'Local'}
    env = {k: v for k, v in os.environ.items() if k.upper() not in names}
    for name, directory in names.items():
        target = work / 'profile' / directory
        target.mkdir(parents=True, exist_ok=True)
        env[name] = str(target)
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    return env, names


def verify_hrun(hrun: Path, source: Path, work: Path, *, private: bool = False) -> dict:
    if source.suffix == '.hdev':
        driver = source
    else:
        call = ('issue58_private (10, Result)' if private else
                'issue58_public (Image, ImageOut, 10, Result)' if source.suffix == '.hdpl'
                else 'Issue58Proc (Image, ImageOut, 10, Result)')
        other = 'issue58_other (10, Other)' if source.suffix == '.hdpl' else 'Other := 12'
        driver = work / ('private-driver.hdev' if private else 'driver.hdev')
        statements = (f"import '{source.as_posix()}'",
                      "gen_image_const (Image, 'byte', 1, 1)", call, other,
                      'Check := Result == 11 and Other == 12')
        driver.write_text(render_program(statements=statements), encoding='utf-8')
    before = sha(source)
    args = [str(hrun), '-b', '-P', '--check=Check', '--dump=Result', '--dump=Other', str(driver)]
    result = subprocess.run(args, cwd=work, env=isolated_env(work)[0],
                            capture_output=True, timeout=60, check=False)
    return {'argv': args, 'returncode': result.returncode, 'source_sha256': before,
            'source_unchanged': sha(source) == before,
            'stdout': result.stdout.decode('utf-8', errors='replace'),
            'stderr': result.stderr.decode('utf-8', errors='replace')}


def convert(command: list[str], source: Path, output: Path, work: Path, * ,
            mode: str | None = None, password: str | None = None,
            timeout: float = 30) -> dict:
    """转换到独立候选；失败删除候选，回执中口令脱敏。"""
    work, source, output = work.resolve(), source.resolve(), output.resolve()
    if (work.drive.upper() != 'D:' or not source.is_relative_to(work)
            or not output.is_relative_to(work) or source == output or output.exists()):
        raise ValueError('需要 D 盘受控目录内的源文件和全新独立候选')
    if mode not in (None, 'protect', 'unprotect') or bool(mode) != bool(password):
        raise ValueError('保护操作与测试口令须同时提供')
    before = sha(source)
    profile = work / 'profile'
    env, names = isolated_env(work)
    output.parent.mkdir(parents=True, exist_ok=True)
    args = [*command, '-use_preferences', str(profile / 'hdevelop.preferences')]
    if mode:
        args.append(f'-{mode}:{password}')
    args.extend(['-convert', str(source), str(output), '-no_msg_box'])
    timed_out, ok = False, False
    proc = None
    kill_status = None

    def stop_process() -> int | None:
        status = None
        try:
            if proc.poll() is None:
                killed = subprocess.run(['taskkill.exe', '/PID', str(proc.pid), '/T', '/F'],
                                        capture_output=True, env=env, timeout=15, check=False)
                status = killed.returncode
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=15)
        return status

    def redact(text: str) -> str:
        return text.replace(password, '[REDACTED]') if password else text

    try:
        proc = subprocess.Popen(args, cwd=source.parent, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            kill_status = stop_process()
            stdout, stderr = proc.communicate(timeout=15)
        unchanged = sha(source) == before
        produced = output.is_file() and output.stat().st_size > 0
        output_sha = sha(output) if output.is_file() else None
        ok = proc.returncode == 0 and not timed_out and unchanged and produced
        return {'ok': ok, 'pid': proc.pid, 'returncode': proc.returncode,
                'timed_out': timed_out, 'taskkill_returncode': kill_status,
                'argv': [redact(arg) for arg in args], 'test_password_used': bool(password),
                'source': str(source), 'output': str(output), 'source_sha256': before,
                'source_unchanged': unchanged, 'produced': produced,
                'output_sha256': output_sha, 'candidate_retained': ok and output.exists(),
                'stdout': redact(stdout.decode('utf-8', errors='replace')),
                'stderr': redact(stderr.decode('utf-8', errors='replace')),
                'child_environment_paths': {name: env[name] for name in names}}
    finally:
        try:
            if proc is not None and proc.poll() is None:
                stop_process()
        finally:
            if not ok:
                output.unlink(missing_ok=True)


def make_samples(work: Path) -> dict[str, Path]:
    """用已有生成器建明文种子；HALCON 转换后的文件才作为真实保存样本。"""
    import xml.etree.ElementTree as ET

    def proc(name: str, statements: tuple[str, ...], iconic: bool = False) -> ProcedureSpec:
        parameters = ((Parameter('Image', 'iconic', 'in'),
                       Parameter('ImageOut', 'iconic', 'out')) if iconic else ())
        return ProcedureSpec(name, parameters + (Parameter('Limit'),
                             Parameter('Result', direction='out')),
                             (BodyItem('comment', '* 中文文档 <测试> & 保真'),) +
                             tuple(BodyItem('statement', line) for line in statements))

    public = proc('issue58_public', ('copy_image (Image, ImageOut)',
                                    'issue58_private (Limit, Result)'), True)
    private = proc('issue58_private', ('tuple_add (Limit, 1, Result)',))
    other = proc('issue58_other', ('tuple_add (Limit, 2, Result)',))
    program = render_program(statements=('issue58_local (10, Result)', 'Other := 12',
                                         'Check := Result == 11 and Other == 12'),
                             extra_procedures=(proc('issue58_local',
                                                   ('tuple_add (Limit, 1, Result)',)),))
    procedure = proc('Issue58Proc', ('copy_image (Image, ImageOut)',
                                     'tuple_add (Limit, 1, Result)'), True)
    documents = {'Issue58Program.hdev': program, 'Issue58Proc.hdvp': render((procedure,)),
                 'Issue58Library.hdpl': render((public, private, other))}
    result = {}
    for name, text in documents.items():
        root = ET.fromstring(text)
        if name.endswith('.hdpl'):
            root.insert(0, ET.Element('library'))
            root.find("procedure[@name='issue58_private']").set('access', 'local')
        for element in root.findall('procedure'):
            ET.SubElement(element.find('docu'), 'abstract', {'lang': 'en_US'}).text = (
                'Issue58 自制合成夹具，中文 < > &；无用户业务源码。')
        target = work / 'seeds' / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as handle:
            handle.write(ET.tostring(root, encoding='utf-8', xml_declaration=True))
        result[name] = target
    return result


def main() -> int:
    import argparse
    import json
    import xml.etree.ElementTree as ET
    from datetime import UTC, datetime

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--halcon-root', type=Path, required=True)
    parser.add_argument('--workdir', type=Path, required=True)
    args = parser.parse_args()
    project = Path(__file__).resolve().parent.parent
    work = args.workdir.resolve()
    if work.drive.upper() != 'D:' or not work.is_relative_to(project / 'tmp'):
        parser.error('workdir 须为本工作树 tmp 内全新 D 盘目录')
    work.mkdir(parents=True, exist_ok=False)
    version = (args.halcon_root / 'version.txt').read_text(encoding='utf-8').strip()
    if not version.startswith('24.11.'):
        parser.error('需要 HALCON 24.11.x')
    converter = args.halcon_root / 'bin/x64-win64/hdevelop.exe'
    hrun = args.halcon_root / 'bin/x64-win64/hrun.exe'
    manifest = {'started_at': datetime.now(UTC).isoformat(),
                'halcon_version': version, 'workdir': str(work),
                'probe_script_sha256': sha(Path(__file__)),
                'baseline_status': 'RUNNING',
                'password_operations': 'UNVERIFIED: 等待用户正式处理调用权限',
                'conversions': [], 'executions': [], 'samples': []}

    def save() -> None:
        (work / 'manifest.json').write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False), encoding='utf-8')

    save()
    for name, source in make_samples(work).items():
        target = work / 'saved' / name
        outcome = convert([str(converter)], source, target, work)
        manifest['conversions'].append(outcome)
        save()
        if not outcome['ok']:
            print(json.dumps({'status': 'FAIL', 'stage': 'convert', 'sample': name}))
            return 1
        sample = ET.parse(target).getroot()
        manifest['samples'].append({'path': str(target), 'sha256': sha(target),
            'root': sample.tag, 'attributes': sample.attrib,
            'library': sample.find('library') is not None,
            'procedures': [{'attributes': p.attrib,
                            'interface': ET.tostring(p.find('interface'), encoding='unicode'),
                            'documentation': ET.tostring(p.find('docu'), encoding='unicode')}
                           for p in sample.findall('procedure')]})
        case_dir = work / 'verification' / target.stem
        case_dir.mkdir(parents=True)
        execution = verify_hrun(hrun, target, case_dir)
        manifest['executions'].append(execution)
        save()
        if execution['returncode'] != 0 or not execution['source_unchanged']:
            print(json.dumps({'status': 'FAIL', 'stage': 'hrun', 'sample': name}))
            return 1
        if target.suffix == '.hdpl':
            private = verify_hrun(hrun, target, case_dir, private=True)
            private['expected_private_rejection'] = (private['returncode'] != 0 and
                'unresolved procedure call' in private['stdout'] and
                'issue58_private' in private['stdout'] and private['source_unchanged'])
            manifest['executions'].append(private)
            save()
            if not private['expected_private_rejection']:
                return 1
    manifest['baseline_status'] = 'PASS'
    manifest['finished_at'] = datetime.now(UTC).isoformat()
    save()
    print(json.dumps({'status': 'PASS', 'scope': 'unprotected_baseline_only',
                      'manifest': str(work / 'manifest.json')}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
