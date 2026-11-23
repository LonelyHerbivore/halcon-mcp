#!/usr/bin/env python
"""#58：专用随机合成口令的官方转换与原保护策略恢复实验。"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import secrets
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

from probe_issue58_protection import convert, make_samples, sha, verify_hrun


def snapshot(path: Path) -> dict:
    root = ET.parse(path).getroot()
    result = {}
    for proc in root.findall('procedure'):
        result[proc.attrib['name']] = {
            'protected': proc.find('xb') is not None,
            'attributes': proc.attrib,
            'interface': ET.tostring(proc.find('interface'), encoding='unicode'),
            'documentation': ET.tostring(proc.find('docu'), encoding='unicode'),
            'body_sha256': hashlib.sha256(ET.tostring(
                proc.find('xb') if proc.find('xb') is not None else proc.find('body')
            )).hexdigest(),
        }
    return result


def edit_candidate(source: Path, target: Path) -> None:
    root = ET.parse(source).getroot()
    count = 0
    for line in root.findall('.//body/l'):
        if line.text == 'tuple_add (Limit, 1, Result)':
            line.text = 'tuple_add (Limit, 3, Result)'
            count += 1
        elif line.text == 'Check := Result == 11 and Other == 12':
            line.text = 'Check := Result == 13 and Other == 12'
    if count != 1:
        raise ValueError('预期恰有一个可编辑合成语句')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(ET.tostring(root, encoding='utf-8', xml_declaration=True))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--halcon-root', type=Path, required=True)
    parser.add_argument('--workdir', type=Path, required=True)
    args = parser.parse_args()
    work = args.workdir.resolve()
    project = Path(__file__).resolve().parent.parent
    if work.drive.upper() != 'D:' or not work.is_relative_to(project / 'tmp'):
        parser.error('workdir 须为本工作树 tmp 内全新 D 盘目录')
    version = (args.halcon_root / 'version.txt').read_text(encoding='utf-8').strip()
    if not version.startswith('24.11.'):
        parser.error('需要 HALCON 24.11.x')
    work.mkdir(parents=True, exist_ok=False)
    tool = args.halcon_root / 'bin/x64-win64'
    passwords = [secrets.token_hex(16) for _ in range(3)]
    transient = work / 'transient'
    manifest = {'started_at': datetime.now(UTC).isoformat(), 'halcon_version': version,
                'probe_script_sha256': sha(Path(__file__)),
                'baseline_script_sha256': sha(project / 'scripts/probe_issue58_protection.py'),
                'status': 'RUNNING', 'conversions': [], 'executions': [], 'cases': []}

    def save() -> None:
        (work / 'manifest.json').write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')

    def conversion(source: Path, target: Path, mode=None, password=None,
                   required: bool = True) -> Path:
        result = convert([str(tool / 'hdevelop.exe')], source, target, work,
                         mode=mode, password=password)
        manifest['conversions'].append(result)
        save()
        if not result['source_unchanged']:
            manifest['failure'] = {'kind': 'source_integrity'}
            raise RuntimeError('转换期间源文件身份变化')
        if result.get('cancelled'):
            raise KeyboardInterrupt
        if result['timed_out']:
            manifest['failure'] = {'kind': 'timeout'}
            raise TimeoutError('官方转换超时，保护能力待验证')
        if required and not result['ok']:
            raise RuntimeError('官方转换失败，详见脱敏回执')
        return target

    def execute(source: Path, name: str, expected: int) -> None:
        directory = work / 'verification' / name
        directory.mkdir(parents=True)
        main_hidden = source.suffix == '.hdev' and snapshot(source)['main']['protected']
        result = verify_hrun(tool / 'hrun.exe', source, directory, expected_result=expected,
                             check_controls=not main_hidden)
        manifest['executions'].append(result)
        save()
        if result['cancelled']:
            raise KeyboardInterrupt
        if result['timed_out'] or result['returncode'] != 0 or not result['source_unchanged']:
            raise RuntimeError('独立 hrun 验证失败')

    save()
    try:
        seeds = make_samples(work)
        protected = {}
        for name, seed in seeds.items():
            saved = conversion(seed, work / 'saved' / name)
            protected[name] = conversion(saved, work / 'protected' / name,
                                         'protect', passwords[0])
        library = 'Issue58Library.hdpl'
        second = conversion(work / 'saved' / library, work / 'protected-second' / library,
                            'protect', passwords[1])
        cases = [('hdev-whole', protected['Issue58Program.hdev']),
                 ('hdvp-single', protected['Issue58Proc.hdvp']),
                 ('hdpl-whole', protected[library])]
        # 仅拼接自行制作样本的完整 Procedure XML 节点，xb 内容保持不透明。
        for label, name, names in (
            ('hdev-local', 'Issue58Program.hdev', ('issue58_local',)),
            ('hdpl-mixed', library, ('issue58_private',)),
            ('hdpl-multi', library, ('issue58_private', 'issue58_other')),
        ):
            root = ET.parse(work / 'saved' / name).getroot()
            encrypted = ET.parse(protected[name]).getroot()
            for proc_name in names:
                source_root = ET.parse(second).getroot() if (
                    label == 'hdpl-multi' and proc_name == 'issue58_other') else encrypted
                plain_proc = root.find(f"procedure[@name='{proc_name}']")
                position = list(root).index(plain_proc)
                root.remove(plain_proc)
                root.insert(position, copy.deepcopy(
                    source_root.find(f"procedure[@name='{proc_name}']")))
            seed = work / 'layout-seeds' / label / name
            seed.parent.mkdir(parents=True)
            seed.write_bytes(ET.tostring(root, encoding='utf-8', xml_declaration=True))
            # 组合样本经下面的独立 hrun 真实加载；无口令重存可能等待密码对话框。
            cases.append((label, seed))

        for label, source in cases:
            case = {'layout': label, 'source': str(source), 'source_sha256': sha(source),
                    'original': snapshot(source), 'status': 'RUNNING'}
            manifest['cases'].append(case)
            save()
            execute(source, label + '-original', 11)
            case['original_execution'] = 'PASS'
            case['wrong_password_preserved'] = None
            if label == 'hdvp-single':
                wrong = conversion(source, transient / label / 'wrong' / source.name,
                                   'unprotect', passwords[2], required=False)
                case['wrong_password_preserved'] = (
                    snapshot(wrong) == case['original'] if wrong.exists() else None)
                case['wrong_password_conversion'] = manifest['conversions'][-1]['ok']
            plain = conversion(source, transient / label / 'plain' / source.name,
                               'unprotect', passwords[0], required=label != 'hdpl-multi')
            if not plain.exists():
                case.update({'status': 'UNSUPPORTED', 'conversion': 'FAIL',
                    'edit': 'UNVERIFIED', 'reprotect': 'UNVERIFIED',
                    'original_password_reopen': 'UNVERIFIED',
                    'source_unchanged': sha(source) == case['source_sha256'],
                    'reason': '单密码 unprotect 转换多密码库失败；未生成明文候选'})
                save()
                continue
            case['unprotected'] = snapshot(plain)
            edited = transient / label / 'edited' / source.name
            edit_candidate(plain, edited)
            case['edit'] = 'PASS'
            execute(edited, label + '-edited', 13)
            restored = conversion(edited, work / 'restored' / label / source.name,
                                  'protect', passwords[0])
            case['restored'] = snapshot(restored)
            case['scope_preserved'] = {
                name: item['protected'] for name, item in case['original'].items()
            } == {name: item['protected'] for name, item in case['restored'].items()}
            execute(restored, label + '-restored', 13)
            reopened = conversion(restored, transient / label / 'reopened' / source.name,
                                  'unprotect', passwords[0])
            case['reopened'] = snapshot(reopened)
            case['original_password_reopen'] = 'PASS'
            execute(reopened, label + '-reopened', 13)
            changed = {'Issue58Proc', 'issue58_private', 'issue58_local', 'main'}
            case['other_procedures_preserved'] = all(
                case['unprotected'][name] == item
                for name, item in case['reopened'].items() if name not in changed)
            case['other_password_preserved'] = True
            if label == 'hdpl-multi':
                original_second = conversion(source, transient / label / 'original-second' /
                    source.name, 'unprotect', passwords[1])
                restored_second = conversion(restored, transient / label / 'restored-second' /
                    source.name, 'unprotect', passwords[1])
                original_view, restored_view = snapshot(original_second), snapshot(restored_second)
                case['second_password_original'] = original_view
                case['second_password_restored'] = restored_view
                case['other_password_preserved'] = (
                    original_view['issue58_other'] == restored_view['issue58_other'] and
                    not original_view['issue58_other']['protected'] and
                    not restored_view['issue58_other']['protected'] and
                    restored_view['issue58_private']['protected'])
            case['metadata_preserved'] = all(
                all(case['original'][name][key] == item[key]
                    for key in ('attributes', 'interface', 'documentation'))
                for name, item in case['restored'].items())
            case['source_unchanged'] = sha(source) == case['source_sha256']
            case['status'] = 'PASS' if all((case['scope_preserved'],
                case['wrong_password_preserved'] is not False, case['other_procedures_preserved'],
                case['other_password_preserved'], case['metadata_preserved'],
                case['source_unchanged'])) else 'UNSUPPORTED'
            if case['status'] == 'UNSUPPORTED':
                case['reason'] = '整文件 protect 转换改变了原有保护范围或其他过程策略'
            save()
        manifest['status'] = 'PASS'
        manifest['scope'] = 'matrix_experiment_complete; consult_each_case_status'
    except KeyboardInterrupt:
        manifest['status'] = 'CANCELLED'
        manifest.setdefault('failure', {'kind': 'cancelled'})
    except Exception as exc:
        manifest['status'] = 'FAIL'
        manifest.setdefault('failure', {'kind': type(exc).__name__})
    finally:
        import shutil

        errors = []

        def record_error(operation, path, exc):
            message = str(exc)
            for password in passwords:
                if isinstance(password, str):
                    message = message.replace(password, '[REDACTED]')
            errors.append({'operation': operation, 'path': str(path),
                'kind': type(exc).__name__, 'message': message,
                'errno': getattr(exc, 'errno', None), 'winerror': getattr(exc, 'winerror', None)})

        try:
            if transient.exists():
                shutil.rmtree(transient)
        except OSError as exc:
            record_error('remove_transient', transient, exc)
        try:
            manifest['transient_removed'] = not transient.exists()
        except OSError as exc:
            record_error('probe_transient', transient, exc)
            manifest['transient_removed'] = None
        residual = [str(transient)] if manifest['transient_removed'] is not True else []
        found, scan_complete = False, manifest['transient_removed'] is not None

        def walk_error(exc):
            nonlocal scan_complete
            scan_complete = False
            record_error('scan_directory', exc.filename, exc)

        try:
            for directory, _, names in os.walk(work, onerror=walk_error):
                for name in names:
                    path = Path(directory) / name
                    if path.is_relative_to(transient):
                        residual.append(str(path))
                    try:
                        data = path.read_bytes()
                        found |= any(password.encode() in data for password in passwords)
                    except OSError as exc:
                        scan_complete = False
                        record_error('scan_file', path, exc)
        except OSError as exc:
            walk_error(exc)
        manifest['residual_paths'] = residual
        manifest['literal_password_found_on_disk'] = True if found else False if scan_complete else None
        manifest['password_scan_complete'] = scan_complete
        if errors or not manifest['transient_removed'] or found:
            manifest['status'] = 'FAIL'
            manifest.setdefault('failure', {'kind': 'cleanup_or_password_persistence'})
        for case in manifest['cases']:
            source = Path(case['source'])
            try:
                unchanged = source.is_file() and sha(source) == case['source_sha256']
            except OSError as exc:
                record_error('source_identity', source, exc)
                unchanged = None
            case['source_unchanged'] = (case.get('source_unchanged', True) and unchanged)
            if case['source_unchanged'] is not True:
                case['status'] = 'FAIL'
                case['reason'] = '源文件 SHA 身份检查失败或受阻'
                manifest['status'] = 'FAIL'
                manifest.setdefault('failure', {'kind': 'source_integrity'})
            elif case['status'] == 'RUNNING':
                case['status'] = manifest['status']
        manifest['cleanup_errors'] = errors
        manifest['finished_at'] = datetime.now(UTC).isoformat()
        save()
    print(json.dumps({'status': manifest['status'], 'manifest': str(work / 'manifest.json')}))
    return 130 if manifest['status'] == 'CANCELLED' else 0 if manifest['status'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
