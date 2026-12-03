#!/usr/bin/env python3
"""Host regression checks for verified archive extraction, declarative templates, and strict tap validation."""
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import ocp


def load_checker():
    spec = importlib.util.spec_from_file_location('check_formulas', ROOT / 'scripts/check-formulas.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_archive_extraction():
    cases = [
        ('regular files', [], True),
        ('forward hard link', [('go/cc-arm', tarfile.LNKTYPE, 'go/cc')], True),
        ('nested hard link', [('go/wrappers/cc-arm', tarfile.LNKTYPE, 'go/cc')], True),
        ('traversal member', [('../escape', tarfile.LNKTYPE, 'go/cc')], False),
        ('absolute member', [('/tmp/escape', tarfile.LNKTYPE, 'go/cc')], False),
        ('traversal target', [('go/cc-arm', tarfile.LNKTYPE, '../escape')], False),
        ('absolute target', [('go/cc-arm', tarfile.LNKTYPE, '/tmp/escape')], False),
        ('missing target', [('go/cc-arm', tarfile.LNKTYPE, 'go/missing')], False),
        ('directory target', [('go/cc-arm', tarfile.LNKTYPE, 'go')], False),
        ('file parent', [('go/cc/nested', tarfile.LNKTYPE, 'go/cc')], False),
        ('link chain', [('go/cc-arm', tarfile.LNKTYPE, 'go/cc-other'),
                        ('go/cc-other', tarfile.LNKTYPE, 'go/cc')], False),
        ('symbolic link', [('go/cc-arm', tarfile.SYMTYPE, 'cc')], False),
        ('duplicate member', [('go/cc', tarfile.LNKTYPE, 'go/cc')], False),
    ]
    previous_root = ocp.ROOT
    try:
        with tempfile.TemporaryDirectory(prefix='ocp-source-') as temporary:
            ocp.ROOT = Path(temporary)
            downloads = ocp.ROOT / '.cache/downloads'
            downloads.mkdir(parents=True)
            for index, (label, links, expected) in enumerate(cases):
                path = downloads / f'{index}.tar.gz'
                with tarfile.open(path, 'w:gz') as archive:
                    directory = tarfile.TarInfo('go')
                    directory.type = tarfile.DIRTYPE
                    directory.mode = 0o755
                    archive.addfile(directory)
                    for name, kind, target in links:
                        member = tarfile.TarInfo(name)
                        member.type = kind
                        member.linkname = target
                        archive.addfile(member)
                    member = tarfile.TarInfo('go/cc')
                    member.size = len(b'compiler-wrapper')
                    member.mode = 0o755
                    archive.addfile(member, io.BytesIO(b'compiler-wrapper'))
                asset = {'url': f'https://example.invalid/{path.name}',
                         'sha256': ocp.digest(path), 'root': 'go'}
                try:
                    source, provenance = ocp.component_source(
                        {'version': '1.0.0', 'assets': {'arm64-v8a': asset}}, 'arm64-v8a')
                except ValueError:
                    if expected:
                        raise
                    assert not (ocp.ROOT / '.cache/sources' / asset['sha256'] / '.complete').exists()
                else:
                    if not expected:
                        raise AssertionError(label + ' was accepted')
                    assert provenance == asset
                    assert (source / 'cc').read_bytes() == b'compiler-wrapper'
                    for name, _, _ in links:
                        result = source.parent / name
                        assert result.read_bytes() == b'compiler-wrapper'
                        assert result.stat().st_mode & 0o111
                        assert result.stat().st_ino != (source / 'cc').stat().st_ino
                print('PASS:', label)
            print(f'{len(cases)} component source checks passed')
    finally:
        ocp.ROOT = previous_root


def test_template_injection():
    sample = {
        'name': 'demo',
        'version': '1.2.3',
        'release': 'https://example.org/{name}/releases/tag/v{version}',
        'commands': {'demo': 'bin/demo'},
        'source': {
            'url': 'https://example.org/{name}/download/v{version}/{name}-{version}-{abi}-{arch}.tar.gz',
            'root': '{name}-{version}-openharmony-{arch}',
        },
        'versions': {
            '1.2.3': {
                'arm64-v8a': 'a' * 64,
                'armeabi-v7a': 'b' * 64,
            }
        },
    }
    resolved_arm64 = ocp.resolve_component_asset(sample, 'arm64-v8a', version='1.2.3')
    assert resolved_arm64 == {
        'url': 'https://example.org/demo/download/v1.2.3/demo-1.2.3-arm64-v8a-arm64.tar.gz',
        'sha256': 'a' * 64,
        'root': 'demo-1.2.3-openharmony-arm64',
    }
    resolved_arm32 = ocp.resolve_component_asset(sample, 'armeabi-v7a', version='1.2.3')
    assert resolved_arm32['url'].endswith('/demo-1.2.3-armeabi-v7a-armv7a.tar.gz')

    go_llvm = {
        'name': 'llvm',
        'version': '23.1.7',
        'source': {
            'url': 'https://example.org/{version}/llvm-{version}-openharmony-{arch}.tar.gz',
            'root': 'llvm-{version}-openharmony-{arch}',
            'arch_map': {'arm64-v8a': 'arm64', 'x86_64': 'amd64', 'armeabi-v7a': 'arm'},
        },
        'versions': {'23.1.7': {'x86_64': 'c' * 64, 'armeabi-v7a': 'd' * 64}},
    }
    assert ocp.resolve_component_asset(go_llvm, 'x86_64')['url'].endswith('openharmony-amd64.tar.gz')
    assert ocp.resolve_component_asset(go_llvm, 'armeabi-v7a')['root'] == 'llvm-23.1.7-openharmony-arm'

    zig = {
        'name': 'zig',
        'version': '0.17.0',
        'source': {
            'url': 'https://example.org/{version}/zig-{arch_url}.tar.xz',
            'root': 'zig-{arch}',
            'arch_map': {
                'arm64-v8a': 'aarch64-linux-ohos-baseline',
                'armeabi-v7a': 'arm-linux-ohoseabi-generic+v7a',
            },
        },
        'versions': {'0.17.0': {'armeabi-v7a': 'e' * 64}},
    }
    zig_resolved = ocp.resolve_component_asset(zig, 'armeabi-v7a')
    assert zig_resolved['url'] == 'https://example.org/0.17.0/zig-arm-linux-ohoseabi-generic%2Bv7a.tar.xz'
    assert zig_resolved['root'] == 'zig-arm-linux-ohoseabi-generic+v7a'

    for bad_template in (
        'https://example.org/{cmd}/pkg.tar.gz',
        'https://example.org/{version/pkg.tar.gz',
        'https://example.org/pkg}.tar.gz',
        '../escape/{arch}',
    ):
        try:
            if bad_template.startswith('http'):
                ocp.render_template(bad_template, {'name': 'demo', 'version': '1.0.0', 'abi': 'arm64-v8a', 'arch': 'arm64', 'arch_url': 'arm64'})
            else:
                rendered = ocp.render_template(bad_template, {'name': 'demo', 'version': '1.0.0', 'abi': 'arm64-v8a', 'arch': 'arm64', 'arch_url': 'arm64'})
                ocp.relative_path(rendered)
        except ValueError:
            pass
        else:
            raise AssertionError(f'Accepted invalid template: {bad_template}')
    print('PASS: declarative template injection and arch_map checks')


def test_bottle_rejects_scripts_and_strict_tap():
    checker = load_checker()
    with tempfile.TemporaryDirectory(prefix='ocp-tap-') as temporary:
        tap = Path(temporary)
        (tap / 'tap.json').write_text(json.dumps({
            'schema_version': 3,
            'name': 'community',
            'repository': 'https://github.com/openharmony-command-package/ocp-repo',
        }))
        tool_dir = tap / 'installer/demo'
        tool_dir.mkdir(parents=True)
        cfg = tool_dir / 'component.json'
        cfg.write_text(json.dumps({
            'schema_version': 3,
            'name': 'demo',
            'version': '1.0.0',
            'release': 'https://example.org/demo/releases/tag/v{version}',
            'commands': {'demo': 'bin/demo'},
            'command_types': {'demo': 'script'},
            'source': {
                'url': 'https://example.org/demo/download/v{version}/demo-{version}-openharmony-{arch}.tar.gz',
                'root': 'demo-{version}-openharmony-{arch}',
            },
            'versions': {'1.0.0': {'arm64-v8a': 'f' * 64}},
        }))
        assert checker.validate_tap(tap, strict_tap=True) == 1

        # Injecting assemble.sh must fail both strict tap validation and bottle().
        asm = tool_dir / 'assemble.sh'
        asm.write_text('#!/bin/sh\necho pwned\n')
        asm.chmod(0o755)
        for label, fn in (
            ('strict tap rejects assemble.sh', lambda: checker.validate_tap(tap, strict_tap=True)),
            ('bottle rejects assemble.sh', lambda: ocp.bottle('demo', '1.0.0', 'arm64-v8a', 'community', cfg)),
        ):
            try:
                fn()
            except ValueError:
                print('PASS:', label)
            else:
                raise AssertionError(f'Did not reject: {label}')
        asm.unlink()

        # Any .py helper in scripts/ or source_dir formula must be rejected under strict tap mode.
        helper = tap / 'scripts/evil.py'
        helper.parent.mkdir(parents=True)
        helper.write_text('print(1)\n')
        try:
            checker.validate_tap(tap, strict_tap=True)
        except ValueError:
            print('PASS: strict tap rejects scripts/*.py')
        else:
            raise AssertionError('Did not reject scripts/evil.py')
        helper.unlink()

        cfg.write_text(json.dumps({
            'name': 'demo',
            'version': '1.0.0',
            'source_dir': 'local/{abi}',
            'commands': {'demo': 'bin/demo'},
        }))
        try:
            checker.validate_tap(tap, strict_tap=True)
        except ValueError:
            print('PASS: strict tap rejects source_dir')
        else:
            raise AssertionError('Did not reject source_dir')


def test_shell_url_expansion():
    script = (ROOT / 'installer/ocp/ocp.sh').read_text()
    helper_block = []
    capture = False
    for line in script.splitlines():
        if line.startswith('ocp_fail()') or line.startswith('ocp_url()') or line.startswith('ocp_expand_url()'):
            capture = True
        if capture:
            helper_block.append(line)
            if line.strip() == '}':
                capture = False
    test_sh = '\n'.join(helper_block) + r"""
ocp_machine=arm64-v8a
ocp_abi=arm64-v8a
ocp_tool=nvim
ocp_ver=0.12.7
tpl='https://example.org/{name}/v{version}/{name}-{version}-{abi}-{arch}.tar.gz'
ocp_url "$tpl"
out=$(ocp_expand_url "$tpl")
test "$out" = "https://example.org/nvim/v0.12.7/nvim-0.12.7-arm64-v8a-arm64.tar.gz"
"""
    subprocess.run(['/bin/sh', '-eu', '-c', test_sh], check=True)
    print('PASS: ocp.sh ocp_expand_url POSIX check')


def main():
    test_archive_extraction()
    test_template_injection()
    test_bottle_rejects_scripts_and_strict_tap()
    test_shell_url_expansion()
    print('ALL_OCP_FORMULA_AND_TEMPLATE_TESTS_PASSED')


if __name__ == '__main__':
    main()
