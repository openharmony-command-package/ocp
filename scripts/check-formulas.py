#!/usr/bin/env python3
"""Offline PR validation; never downloads resources or executes contributor scripts."""
import argparse
import json
from pathlib import Path, PurePosixPath
import re
import sys
import urllib.parse

VALID_ABIS = ('arm64-v8a', 'x86_64', 'armeabi-v7a')
DEFAULT_ARCH_MAP = {'arm64-v8a': 'arm64', 'x86_64': 'x86_64', 'armeabi-v7a': 'armv7a'}
ALLOWED_TEMPLATE_VARS = {'name', 'version', 'abi', 'arch', 'arch_url'}
FORBIDDEN_SCRIPT_SUFFIXES = {
    '.sh', '.bash', '.zsh', '.py', '.js', '.ts', '.rb', '.pl', '.ps1', '.bat', '.cmd',
}
RESERVED_COMMANDS = {'ocp', 'ocp-maker', 'ocp-bm', 'ocp-sign', 'binary-sign-tool'}


def _render_template(template, context, path):
    if not isinstance(template, str) or not template or any(ord(c) < 32 or ord(c) == 127 for c in template):
        raise ValueError(f'{path}: invalid template string')

    def replace(match):
        key = match.group(1)
        if key not in ALLOWED_TEMPLATE_VARS or key not in context:
            raise ValueError(f'{path}: unsupported template variable {{{key}}}')
        value = context[key]
        if not value:
            raise ValueError(f'{path}: empty value for template variable {{{key}}}')
        return value

    rendered = re.sub(r'\{([A-Za-z0-9_]*)\}', replace, template)
    if '{' in rendered or '}' in rendered:
        raise ValueError(f'{path}: invalid or unbalanced braces in template: {template}')
    return rendered


def _check_url(url, strict_tap, path, label='URL'):
    pattern = r'https://[^\s]+' if strict_tap else r'https?://[^\s]+'
    if not isinstance(url, str) or not re.fullmatch(pattern, url):
        raise ValueError(f'{path}: invalid {label}: {url!r}')


def _check_relative_path(value, path, label='path'):
    if not isinstance(value, str) or not value:
        raise ValueError(f'{path}: empty {label}')
    resource = PurePosixPath(value)
    if resource.is_absolute() or '..' in resource.parts:
        raise ValueError(f'{path}: {label} escapes package: {value}')


def validate(path, strict_tap=False):
    path = Path(path)
    formula = json.loads(path.read_text())
    if 'publisher' in formula:
        publisher = formula['publisher']
        name = publisher['name']
        if not isinstance(name, str) or not name.strip() or len(name) > 128 or any(ord(c) < 32 or ord(c) == 127 for c in name):
            raise ValueError(f'{path}: invalid publisher name')
        if 'url' in publisher:
            _check_url(publisher['url'], False, path, 'publisher URL')
    for field, pattern in [('name', r'[A-Za-z0-9_-]+'), ('version', r'[0-9]+\.[0-9]+\.[0-9]+')]:
        if not isinstance(formula.get(field), str) or not re.fullmatch(pattern, formula[field]):
            raise ValueError(f'{path}: invalid {field}')

    has_template = 'source' in formula or 'versions' in formula
    has_assets = 'assets' in formula
    has_source_dir = 'source_dir' in formula
    if sum([has_template, has_assets, has_source_dir]) != 1:
        raise ValueError(f'{path}: select exactly one of (source+versions), assets, or source_dir')
    if strict_tap and not has_template:
        raise ValueError(f'{path}: strict tap requires declarative source template and versions map')

    commands = formula.get('commands')
    if not isinstance(commands, dict) or not commands:
        raise ValueError(f'{path}: no exported commands')
    for command, executable in commands.items():
        if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.+-]*', command):
            raise ValueError(f'{path}: invalid command name')
        if command in RESERVED_COMMANDS and formula['name'] != 'ocp':
            raise ValueError(f'{path}: reserved OCP command')
        _check_relative_path(executable, path, 'command')
    for command, kind in formula.get('command_types', {}).items():
        if command not in commands or kind not in ('elf', 'script'):
            raise ValueError(f'{path}: invalid command_types entry for {command}')

    if has_template:
        source = formula.get('source')
        versions = formula.get('versions')
        if not isinstance(source, dict) or not isinstance(versions, dict) or not versions:
            raise ValueError(f'{path}: source template requires both source and non-empty versions')
        if formula['version'] not in versions:
            raise ValueError(f'{path}: default version {formula["version"]} missing from versions map')
        arch_map = source.get('arch_map', DEFAULT_ARCH_MAP)
        if not isinstance(arch_map, dict) or not arch_map:
            raise ValueError(f'{path}: invalid arch_map')
        for abi, arch in arch_map.items():
            if abi not in VALID_ABIS or not isinstance(arch, str) or not re.fullmatch(r'[A-Za-z0-9_.+-]+', arch):
                raise ValueError(f'{path}: invalid arch_map entry {abi!r}: {arch!r}')
        for ver, abi_digests in versions.items():
            if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', ver) or not isinstance(abi_digests, dict) or not abi_digests:
                raise ValueError(f'{path}: invalid version entry {ver!r}')
            for abi, sha in abi_digests.items():
                if abi not in VALID_ABIS or not isinstance(sha, str) or not re.fullmatch(r'[0-9a-f]{64}', sha):
                    raise ValueError(f'{path}: invalid ABI or SHA-256 for {ver} {abi!r}')
                if abi not in arch_map:
                    raise ValueError(f'{path}: missing arch_map entry for {ver} {abi}')
                arch = arch_map[abi]
                ctx = {
                    'name': formula['name'],
                    'version': ver,
                    'abi': abi,
                    'arch': arch,
                    'arch_url': urllib.parse.quote(arch, safe=''),
                }
                rendered_url = _render_template(source['url'], ctx, path)
                _check_url(rendered_url, strict_tap, path, 'rendered source URL')
                rendered_root = _render_template(source['root'], ctx, path)
                _check_relative_path(rendered_root, path, 'rendered archive root')
                if 'release' in formula:
                    rendered_release = _render_template(formula['release'], ctx, path)
                    _check_url(rendered_release, strict_tap, path, 'rendered release URL')
    elif has_source_dir:
        source_dir = formula['source_dir']
        if not isinstance(source_dir, str) or not source_dir.strip() or any(ord(c) < 32 or ord(c) == 127 for c in source_dir):
            raise ValueError(f'{path}: invalid source_dir')
    else:
        for abi, asset in formula['assets'].items():
            if abi not in VALID_ABIS or not re.fullmatch(r'[0-9a-f]{64}', asset['sha256']):
                raise ValueError(f'{path}: invalid ABI or SHA-256')
            _check_url(asset['url'], strict_tap, path, 'source URL')
            _check_relative_path(asset['root'], path, 'archive root')


def validate_tap(root, strict_tap=False):
    root = Path(root)
    if strict_tap:
        tap_path = root / 'tap.json'
        if not tap_path.is_file():
            raise ValueError(f'{root}: missing tap.json')
        tap_meta = json.loads(tap_path.read_text())
        if not re.fullmatch(r'[a-z][a-z0-9_]*', str(tap_meta.get('name', ''))):
            raise ValueError(f'{tap_path}: invalid tap name')
        if tap_meta.get('schema_version') not in (2, 3):
            raise ValueError(f'{tap_path}: unsupported schema_version')
        _check_url(tap_meta.get('repository'), True, tap_path, 'repository URL')

        installer_dir = root / 'installer'
        for path in sorted(root.rglob('*')):
            rel = path.relative_to(root)
            if '.git' in rel.parts:
                continue
            if path.is_symlink():
                raise ValueError(f'{path}: symlinks are forbidden in strict tap repositories')
            if path.is_file():
                if path.suffix.lower() in FORBIDDEN_SCRIPT_SUFFIXES or (path.stat().st_mode & 0o111):
                    raise ValueError(f'{path}: scripts and executable files are forbidden in strict tap repositories')
                if installer_dir in path.parents and path.suffix.lower() != '.json':
                    raise ValueError(f'{path}: non-JSON file is forbidden under installer/')

    paths = sorted((root / 'installer').glob('*/component.json')) + sorted((root / 'installer').glob('*/versions/*.json'))
    if not paths:
        raise ValueError('No formulas found')
    for path in paths:
        validate(path, strict_tap=strict_tap)
    return len(paths)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--strict-tap', action='store_true',
                        help='Require script-free declarative URL template formulas and validate tap.json')
    args = parser.parse_args()
    count = validate_tap(args.root, strict_tap=args.strict_tap)
    mode = 'strict declarative tap' if args.strict_tap else 'offline metadata'
    print(f'{count} formulas validated ({mode}, zero contributor scripts executed)')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, OSError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
