#!/usr/bin/env python3
"""Build an extensible OpenHarmony native package using the official SDK tools."""

import argparse
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.parse
import zipfile

from selfsign import check_selfsign, is_signable_elf_header, sign_directory

ROOT = Path(__file__).resolve().parent.parent
MACHINES = {"arm64-v8a": 183, "x86_64": 62, "armeabi-v7a": 40}
DEFAULT_ARCH_MAP = {"arm64-v8a": "arm64", "x86_64": "x86_64", "armeabi-v7a": "armv7a"}
ALLOWED_TEMPLATE_VARS = {"name", "version", "abi", "arch", "arch_url"}
FORBIDDEN_SCRIPT_SUFFIXES = {
    ".sh", ".bash", ".zsh", ".py", ".js", ".ts", ".rb", ".pl", ".ps1", ".bat", ".cmd",
}


def run(args, **kwargs):
    subprocess.run([str(a) for a in args], check=True, **kwargs)


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


RESERVED_COMMANDS = {'ocp', 'ocp-maker', 'ocp-bm', 'ocp-sign', 'binary-sign-tool'}


def validate_tool_payload(path, entry, tap):
    """Validate a pure tar.gz tool payload against the published tool identity."""
    suffix = entry['name'] if tap == 'core' else f"{tap}.{entry['name']}"
    expected_bundle = f'com.richerfu.ocp.pkg.{suffix}'
    if entry['bundle'] != expected_bundle:
        raise ValueError('Tool bundle identity mismatch')
    hnp_name = entry['hnp_name']
    with tarfile.open(path, 'r:gz') as archive:
        native_config = json.loads(archive.extractfile('hnp.json').read())
        if native_config['name'] != hnp_name or native_config['version'] != entry['version']:
            raise ValueError('Payload identity mismatch')
        links = native_config['install']['links']
        commands = [link['target'] for link in links]
        if len(commands) != len(set(commands)) or set(commands) != set(entry['commands']) or RESERVED_COMMANDS.intersection(commands):
            raise ValueError('Payload command declarations disagree with the registry')
        for link in links:
            source = str(relative_path(link['source']))
            stream = archive.extractfile(source)
            if stream is None:
                raise ValueError(f'Missing exported command in payload: {source}')
            header = stream.read(64)
            if header.startswith(b'#!/system/bin/sh\n'):
                continue
            if len(header) < 20 or header[:4] != b'\x7fELF' or int.from_bytes(header[18:20], 'little') != MACHINES[entry['abi']]:
                raise ValueError('Payload command ABI mismatch')


def validate_tool_hap(path, entry, tap):
    """Check the actual install payload against the published tool identity."""
    suffix = entry['name'] if tap == 'core' else f"{tap}.{entry['name']}"
    expected_bundle = f'com.richerfu.ocp.pkg.{suffix}'
    hnp_name = entry['hnp_name']
    with zipfile.ZipFile(path) as archive:
        config = json.loads(archive.read('module.json'))
        forbidden = ('abilities','extensionAbilities','requestPermissions','definePermissions')
        if config['app']['bundleName'] != expected_bundle or config['app']['versionName'] != entry['version'] or any(config['module'].get(key) for key in forbidden):
            raise ValueError('Tool HAP identity, version or UI mismatch')
        packages = config['module'].get('hnpPackages', [])
        if packages != [{'package':hnp_name+'.hnp','type':'public'}]:
            raise ValueError('Unexpected HNP declaration')
        with zipfile.ZipFile(io.BytesIO(archive.read(f"hnp/{entry['abi']}/{hnp_name}.hnp"))) as native:
            native_config = json.loads(native.read(hnp_name+'/hnp.json'))
            if native_config['name'] != hnp_name or native_config['version'] != entry['version']:
                raise ValueError('HNP identity mismatch')
            links = native_config['install']['links']
            commands = [link['target'] for link in links]
            if len(commands) != len(set(commands)) or set(commands) != set(entry['commands']) or RESERVED_COMMANDS.intersection(commands):
                raise ValueError('HNP command declarations disagree with the registry')
            for link in links:
                source = relative_path(link['source'])
                with native.open(hnp_name+'/'+str(source)) as stream:
                    header = stream.read(64)
                if header.startswith(b'#!/system/bin/sh\n'):
                    continue
                if len(header) < 20 or header[:4] != b'\x7fELF' or int.from_bytes(header[18:20],'little') != MACHINES[entry['abi']]:
                    raise ValueError('HNP command ABI mismatch')


def manifest():
    data = json.loads((ROOT / "ocp.json").read_text())
    for value in (data["name"], data["version"]):
        if not re.fullmatch(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*", value):
            raise ValueError(f"Invalid HNP name or version: {value}")
    return data


def sdk_path():
    for variable in ("OCP_SDK", "OHOS_SDK_HOME", "OHOS_NDK_HOME"):
        if os.environ.get(variable):
            path = Path(os.environ[variable]).expanduser()
            if (path / "toolchains/hnpcli").is_file():
                return path
            raise ValueError(f"{variable} must point to the openharmony SDK directory")
    candidates = list(Path.home().glob(".meat/ide/DevEco-Studio-*.app/Contents/sdk/default/openharmony"))
    candidates += [Path("/Applications/DevEco-Studio.app/Contents/sdk/default/openharmony")]
    for path in sorted(candidates, reverse=True):
        if (path / "toolchains/hnpcli").is_file():
            return path
    raise ValueError("Set OCP_SDK to the SDK directory containing toolchains/hnpcli")


def java_tool(sdk, name):
    java = os.environ.get("OCP_JAVA")
    if not java:
        bundled = sdk.parents[2] / "jbr/Contents/Home/bin/java"
        java = str(bundled) if bundled.is_file() else shutil.which("java")
    if not java:
        raise ValueError("Java is required; set OCP_JAVA or add java to PATH")
    return [java, "-jar", sdk / "toolchains/lib" / name]


def relative_path(value):
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise ValueError(f"Expected a package-relative path: {value}")
    return path


def render_template(template, context):
    """Expand strict allow-listed {var} placeholders in a single pass."""
    if not isinstance(template, str) or any(ord(c) < 32 or ord(c) == 127 for c in template):
        raise ValueError(f"Invalid template string: {template!r}")

    def replace(match):
        key = match.group(1)
        if key not in ALLOWED_TEMPLATE_VARS or key not in context:
            raise ValueError(f"Unsupported template placeholder: {{{key}}}")
        value = context[key]
        if not value:
            raise ValueError(f"Empty value for template placeholder: {{{key}}}")
        return value

    rendered = re.sub(r"\{([A-Za-z0-9_]*)\}", replace, template)
    if "{" in rendered or "}" in rendered:
        raise ValueError(f"Invalid or unbalanced braces in template: {template}")
    return rendered


def template_context(component, abi, version):
    """Build injection variables from OCP target ABI, tool version, and optional arch_map."""
    if abi not in MACHINES:
        raise ValueError(f"Unsupported ABI: {abi}")
    source_cfg = component.get("source")
    arch_map = source_cfg["arch_map"] if isinstance(source_cfg, dict) and "arch_map" in source_cfg else DEFAULT_ARCH_MAP
    if not isinstance(arch_map, dict) or abi not in arch_map:
        raise ValueError(f"Missing arch_map entry for ABI {abi}")
    arch = arch_map[abi]
    if not isinstance(arch, str) or not re.fullmatch(r"[A-Za-z0-9_.+-]+", arch):
        raise ValueError(f"Invalid arch mapping for {abi}: {arch!r}")
    return {
        "name": component.get("name", ""),
        "version": version,
        "abi": abi,
        "arch": arch,
        "arch_url": urllib.parse.quote(arch, safe=""),
    }


def resolve_component_asset(component, abi, version=None):
    """Resolve URL, SHA-256, and archive root from declarative template or legacy assets."""
    selected_version = version or component["version"]
    if "source" in component:
        versions = component.get("versions")
        if not isinstance(versions, dict) or selected_version not in versions:
            raise ValueError(f"Version {selected_version} is not declared for {component.get('name', '?')}")
        digests = versions[selected_version]
        if not isinstance(digests, dict) or abi not in digests:
            raise ValueError(f"ABI {abi} is not declared for {component.get('name', '?')} {selected_version}")
        sha256 = digests[abi]
        if not isinstance(sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", sha256):
            raise ValueError(f"Invalid SHA-256 for {component.get('name', '?')} {selected_version} ({abi})")
        ctx = template_context(component, abi, selected_version)
        return {
            "url": render_template(component["source"]["url"], ctx),
            "sha256": sha256,
            "root": render_template(component["source"]["root"], ctx),
        }
    if "assets" in component:
        raw = component["assets"][abi]
        url = raw["url"]
        root = raw["root"]
        if "{" in url or "}" in url or "{" in root or "}" in root:
            ctx = template_context(component, abi, selected_version)
            url = render_template(url, ctx)
            root = render_template(root, ctx)
        return {"url": url, "sha256": raw["sha256"], "root": root}
    raise ValueError("Component must declare source+versions, assets, or source_dir")


def assert_no_formula_scripts(formula_dir):
    """Reject any scripts, non-JSON files, symlinks, or executable permissions in external formulas."""
    formula_dir = Path(formula_dir)
    if not formula_dir.is_dir():
        raise ValueError(f"Missing formula directory: {formula_dir}")
    for path in sorted(formula_dir.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"Symlinks are forbidden inside formula directory: {path}")
        if path.is_file():
            if path.name == "assemble.sh" or path.suffix.lower() in FORBIDDEN_SCRIPT_SUFFIXES:
                raise ValueError(f"Custom scripts are forbidden inside formula directory: {path}")
            if path.suffix.lower() != ".json":
                raise ValueError(f"Unexpected non-JSON file inside formula directory: {path}")
            if path.stat().st_mode & 0o111:
                raise ValueError(f"Executable files are forbidden inside formula directory: {path}")


def component_source(component, abi, version=None):
    selected_version = version or component["version"]
    if "source_dir" in component:
        directory = Path(component["source_dir"].format(abi=abi, version=selected_version)).expanduser()
        if not directory.is_absolute():
            directory = ROOT / directory
        if not directory.is_dir():
            raise ValueError(f"Missing component source: {directory}")
        return directory, {"source_dir": str(directory)}
    asset = resolve_component_asset(component, abi, version=selected_version)
    filename = asset["url"].rsplit("/", 1)[-1]
    archive = ROOT / ".cache/downloads" / asset["sha256"] / filename
    archive.parent.mkdir(parents=True, exist_ok=True)
    for cached in (ROOT / ".cache/downloads" / filename, ROOT / ".cache/downloads" / selected_version / filename):
        if not archive.is_file() and cached.is_file() and digest(cached) == asset["sha256"]:
            shutil.copy2(cached, archive)
    if not archive.is_file() or digest(archive) != asset["sha256"]:
        temporary = archive.with_suffix(archive.suffix + ".part")
        run(["curl", "--fail", "--location", "--retry", "3", "--connect-timeout", "20",
             "--output", temporary, asset["url"]])
        if digest(temporary) != asset["sha256"]:
            temporary.unlink()
            raise ValueError(f"SHA-256 mismatch: {filename}")
        temporary.replace(archive)
    extraction = ROOT / ".cache/sources" / asset["sha256"]
    source = extraction / relative_path(asset["root"])
    if not (extraction / ".complete").is_file():
        if extraction.exists():
            shutil.rmtree(extraction)
        extraction.mkdir(parents=True)
        with tarfile.open(archive) as tar:
            members = tar.getmembers()
            entries = {}
            for member in members:
                name = str(relative_path(member.name))
                if name in entries:
                    raise ValueError(f"Duplicate archive member: {member.name}")
                if not (member.isfile() or member.isdir() or member.islnk()):
                    raise ValueError(f"Unsupported archive member: {member.name}")
                entries[name] = member
            # Go archives share compiler wrappers through hard links. Only allow
            # direct references to regular files in this verified archive.
            for member in members:
                for parent in relative_path(member.name).parents:
                    ancestor = entries.get(str(parent))
                    if ancestor is not None and not ancestor.isdir():
                        raise ValueError(f"Archive member has a non-directory parent: {member.name}")
                if member.islnk():
                    target = entries.get(str(relative_path(member.linkname)))
                    if target is None or not target.isfile():
                        raise ValueError(f"Invalid archive hard link: {member.name}")
            tar.extractall(extraction, members=[member for member in members if not member.islnk()])
            for member in members:
                if member.islnk():
                    destination = extraction / relative_path(member.name)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    # Materialize links as files so later packaging does not
                    # depend on archive ordering or shared filesystem inodes.
                    shutil.copy2(extraction / relative_path(member.linkname), destination)
        (extraction / ".complete").touch()
    return source, asset


def check_elf(path, abi):
    with path.open("rb") as stream:
        header = stream.read(20)
    if header[:4] != b"\x7fELF" or header[5] != 1:
        raise ValueError(f"Command must be a little-endian ELF executable: {path}")
    if int.from_bytes(header[18:20], "little") != MACHINES[abi]:
        raise ValueError(f"Command architecture does not match {abi}: {path}")
    if not path.stat().st_mode & 0o111:
        raise ValueError(f"Command lacks executable permission: {path}")


def check_command(path, abi, kind="elf"):
    if kind == "elf":
        return check_elf(path, abi)
    if kind != "script" or not path.read_bytes().startswith(b"#!/system/bin/sh\n"):
        raise ValueError(f"Unsupported command type: {path}")
    if not path.stat().st_mode & 0o111:
        raise ValueError(f"Script lacks executable permission: {path}")


def components():
    return [json.loads(path.read_text()) for path in sorted((ROOT / "installer").glob("*/component.json"))
            if (path.parent / "assemble.sh").is_file()]


def configuration_digest():
    checksum = hashlib.sha256()
    paths = [ROOT / "ocp.json", ROOT / "scripts/selfsign.py"]
    paths += [path for path in sorted((ROOT / "installer").rglob("*"))
              if path.is_file() and path.suffix in (".sh", ".json", ".py", ".patch", ".pem", ".c", ".cpp", ".h")]
    for path in paths:
        checksum.update(str(path.relative_to(ROOT)).encode())
        checksum.update(path.read_bytes())
    return checksum.hexdigest()


def prepare(abi):
    stage = ROOT / "build" / abi / manifest()["name"]
    fragments = stage.parent / "components"
    for directory in (stage, fragments):
        if directory.exists():
            shutil.rmtree(directory)
        directory.mkdir(parents=True)
    return stage


def assemble_component(config, abi, stage, fragments, version=None):
    component = json.loads(config.read_text())
    name = component["name"]
    selected_version = version or component["version"]
    for value in (name, selected_version):
        if not re.fullmatch(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*", value):
            raise ValueError(f"Invalid component name or version: {value}")
    if (fragments / f"{name}.json").exists():
        raise ValueError(f"Duplicate component name: {name}")
    source, provenance = component_source(component, abi, version=selected_version)
    prefix = PurePosixPath("tools") / name / selected_version
    destination = stage / prefix
    print(f"Assembling {name} {selected_version} ({abi})", flush=True)
    shutil.copytree(source, destination, symlinks=True)
    for path in destination.rglob("*"):
        if path.is_symlink():
            resolved = path.resolve()
            if not resolved.is_relative_to(destination.resolve()) or resolved.is_dir():
                raise ValueError(f"Unsupported component symlink: {path}")
        else:
            path.chmod(0o755 if path.is_dir() or path.stat().st_mode & 0o111 else 0o644)
    links = []
    for command, executable in component["commands"].items():
        if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.+-]*", command):
            raise ValueError(f"Invalid command name: {command}")
        executable = relative_path(executable)
        check_command(destination / executable, abi, component.get("command_types", {}).get(command, "elf"))
        links.append({"source": str(prefix / executable), "target": command})
    write_json(fragments / f"{name}.json", {"name": name, "version": selected_version,
        "commands": component["commands"], "command_types": component.get("command_types", {}),
        "links": links, "provenance": provenance})


def pack_payload(abi, data=None, stage=None, output=None, selfsign_stage=False):
    data = manifest() if data is None else data
    stage = ROOT / "build" / abi / data["name"] if stage is None else stage
    fragments = stage.parent / "components"
    inventory = [json.loads(path.read_text()) for path in sorted(fragments.glob("*.json"))]
    if not inventory:
        raise ValueError("No installer registered a component")
    unexpected = [path.name for path in stage.iterdir() if path.name != "tools"]
    if unexpected:
        raise ValueError(f"Installers must assemble under tools/; unexpected: {unexpected}")
    links = []
    commands = set()
    for component in inventory:
        for link in component.pop("links"):
            if link["target"] in commands:
                raise ValueError(f"Duplicate exported command: {link['target']}")
            commands.add(link["target"])
            check_command(stage / relative_path(link["source"]), abi,
                          component.get("command_types", {}).get(link["target"], "elf"))
            links.append(link)
    signed_count = sign_directory(stage, force=True) if selfsign_stage else 0
    write_json(stage / "hnp.json", {"type": "hnp-config", "name": data["name"],
                                  "version": data["version"], "install": {"links": links}})
    (stage / "links.tsv").write_text(
        "".join(f"{link['target']}\t{link['source']}\n" for link in links)
    )
    write_json(stage / "ocp-manifest.json", {"name": data["name"], "version": data["version"],
        "abi": abi, "assembly_sha256": configuration_digest(), "selfsigned_elf_count": signed_count,
        "components": inventory})
    output = ROOT / "dist" / abi if output is None else output
    output.mkdir(parents=True, exist_ok=True)
    payload_archive = output / f"{data['name']}.tar.gz"
    with tarfile.open(payload_archive, "w:gz") as tar:
        for item in sorted(stage.iterdir()):
            tar.add(item, arcname=item.name)
    (output / f"{payload_archive.name}.sha256").write_text(
        f"{digest(payload_archive)}  {payload_archive.name}\n"
    )
    return payload_archive, links


def pack(abi, data=None, stage=None, output=None):
    data = manifest() if data is None else data
    stage = ROOT / "build" / abi / data["name"] if stage is None else stage
    output = ROOT / "dist" / abi if output is None else output
    _, links = pack_payload(abi, data, stage, output, selfsign_stage=True)
    run([sdk_path() / "toolchains/hnpcli", "pack", "-i", stage, "-o", output])
    package = output / f"{data['name']}.hnp"
    with zipfile.ZipFile(package) as archive:
        if len(archive.infolist()) > 65535 or archive.testzip() is not None:
            raise ValueError("Invalid HNP archive")
        for link in links:
            archive.getinfo(f"{stage.name}/{link['source']}")
    if package.stat().st_size >= 2 ** 32:
        raise ValueError("HNP exceeds the 4 GiB format limit")
    (output / f"{package.name}.sha256").write_text(f"{digest(package)}  {package.name}\n")
    print(f"Built {package} ({package.stat().st_size / 1024 / 1024:.1f} MiB)", flush=True)
    return package


def bottle(formula, version, abi, tap, config, debug_udid=None, signed_hap=None):
    if not re.fullmatch(r"[a-z][a-z0-9_]*", tap):
        raise ValueError("Invalid tap namespace")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", formula):
        raise ValueError("Invalid formula name")
    config = Path(config).resolve()
    directory = config.parent
    assert_no_formula_scripts(directory)
    current = json.loads(config.read_text())
    if "source" in current and "versions" in current:
        if version not in current["versions"]:
            raise ValueError(f"Unsupported version {version} for {formula}")
        if abi not in current["versions"][version]:
            raise ValueError(f"Unsupported ABI {abi} for {formula} {version}")
    elif version != current["version"]:
        config = directory / "versions" / f"{version}.json"
    component = json.loads(config.read_text())
    if component["name"] != formula:
        raise ValueError("Formula identity mismatch")
    if "source" not in component and component["version"] != version:
        raise ValueError("Formula identity mismatch")
    qualified = formula if tap == "core" else f"{tap}_{formula}"
    bundle_suffix = formula if tap == "core" else f"{tap}.{formula}"
    data = {"name": f"ocp_{qualified}", "version": version,
            "bundle_name": f"{manifest()['bundle_name']}.pkg.{bundle_suffix}",
            "version_code": sum(int(v) * m for v, m in zip(version.split('.'), [1000000, 1000, 1])) * 100 + 1}
    work = ROOT / "build/bottles" / tap / abi / formula / version
    if work.exists():
        shutil.rmtree(work)
    stage = work / data["name"]
    stage.mkdir(parents=True)
    (work / "components").mkdir()
    assemble_component(config, abi, stage, work / "components", version=version)
    base = ROOT / "dist/bottles" if tap == "core" else ROOT / "dist/bottles" / tap
    output = base / abi / formula / version
    if debug_udid or signed_hap:
        package = pack(abi, data, stage, output)
        payload_tar = output / "payload.tar.gz"
        shutil.copy2(output / f"{data['name']}.tar.gz", payload_tar)
        installer = wrap_hap(package, data, abi, work / "hap", output / f"{formula}.hap")
        if debug_udid:
            from sign_debug import DebugSigner
            installer.rename(work / 'unsigned.hap')
            installer = DebugSigner(debug_udid).sign(work/'unsigned.hap', installer)
        elif signed_hap:
            shutil.copy2(signed_hap, installer)
        hap_sha = digest(installer)
        signing_mode = 'emulator-debug' if debug_udid else 'provided-signed-hap'
    else:
        payload_archive, _ = pack_payload(abi, data, stage, output, selfsign_stage=False)
        payload_tar = output / "payload.tar.gz"
        shutil.copy2(payload_archive, payload_tar)
        installer = None
        hap_sha = digest(payload_tar)
        signing_mode = 'device-ocp-sign'
    upstream = component.get("release", "")
    if upstream and ("{" in upstream or "}" in upstream):
        upstream = render_template(upstream, template_context(component, abi, version))
    receipt = {"name": formula, "tap": tap, "version": version, "abi": abi, "bundle": data["bundle_name"],
               "hnp_name": data["name"], "commands": list(component["commands"]),
               "hap_sha256": hap_sha, "payload_sha256": digest(payload_tar),
               "upstream": upstream, "signing": signing_mode}
    if component.get("publisher"):
        receipt['publisher'] = component['publisher']
    if installer is not None:
        validate_tool_hap(installer, receipt, tap)
    else:
        validate_tool_payload(payload_tar, receipt, tap)
    write_json(output / "receipt.json", receipt)
    tgz_archive = output / f"{formula}-{version}-{abi}.tar.gz"
    with tarfile.open(tgz_archive, "w:gz") as tar:
        tar.add(payload_tar, arcname="bottle/payload.tar.gz")
        tar.add(output / "receipt.json", arcname="bottle/receipt.json")
    (output / f"{tgz_archive.name}.sha256").write_text(f"{digest(tgz_archive)}  {tgz_archive.name}\n")
    archive = output / f"{formula}-{version}-{abi}.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED) as zipped:
        if installer is not None:
            zipped.write(installer, arcname=f"bottle/{formula}.hap")
        zipped.write(payload_tar, arcname="bottle/payload.tar.gz")
        zipped.write(output / "receipt.json", arcname="bottle/receipt.json")
    (output / f"{archive.name}.sha256").write_text(f"{digest(archive)}  {archive.name}\n")
    print(f"Built bottle {tgz_archive} and {archive}", flush=True)
    return tgz_archive


def publish(tap, base_url, output):
    """Publish a static, versioned registry snapshot from verified tool bottles."""
    if not re.fullmatch(r"[a-z][a-z0-9_]*", tap):
        raise ValueError("Invalid tap namespace")
    if not re.fullmatch(r"https?://[^\s]+", base_url):
        raise ValueError("Invalid repository base URL")
    source = ROOT / "dist/bottles" if tap == "core" else ROOT / "dist/bottles" / tap
    entries = []
    previous = {}
    if (output / 'catalog/registry.json').is_file():
        previous = {(entry['name'],entry['version'],entry['abi']):entry['hap_sha256']
                    for entry in json.loads((output/'catalog/registry.json').read_text())['packages']}
    for path in sorted(source.glob("*/*/*/receipt.json")):
        entry = json.loads(path.read_text())
        if entry.get("tap", "core") != tap:
            continue
        expected = f"com.richerfu.ocp.pkg.{entry['name']}" if tap == "core" else f"com.richerfu.ocp.pkg.{tap}.{entry['name']}"
        hap_file = path.parent / f"{entry['name']}.hap"
        payload_file = path.parent / "payload.tar.gz"
        if entry["bundle"] != expected:
            raise ValueError(f"Bottle identity mismatch: {path}")
        if hap_file.is_file():
            if digest(hap_file) != entry["hap_sha256"]:
                raise ValueError(f"Bottle HAP checksum mismatch: {path}")
            validate_tool_hap(hap_file, entry, tap)
        elif payload_file.is_file():
            if digest(payload_file) != entry["hap_sha256"]:
                raise ValueError(f"Bottle payload checksum mismatch: {path}")
            validate_tool_payload(payload_file, entry, tap)
        else:
            raise ValueError(f"Bottle missing payload.tar.gz and HAP: {path}")
        if RESERVED_COMMANDS.intersection(entry['commands']):
            raise ValueError('Tool exports a reserved OCP command')
        old_sha = previous.get((entry['name'],entry['version'],entry['abi']))
        if old_sha and old_sha != entry['hap_sha256']:
            raise ValueError('Published versions are immutable; publish a new version')
        destination = output / "bottles" / entry["abi"] / entry["name"] / entry["version"]
        destination.mkdir(parents=True, exist_ok=True)
        for artifact in path.parent.iterdir():
            if artifact.suffix in (".zip", ".hap", ".json") or artifact.name.endswith(".tar.gz"):
                shutil.copy2(artifact, destination / artifact.name)
        bottle_ext = "tar.gz" if (path.parent / f"{entry['name']}-{entry['version']}-{entry['abi']}.tar.gz").is_file() else "zip"
        entry = dict(entry, tap=tap, bottle_path=f"bottles/{entry['abi']}/{entry['name']}/{entry['version']}/{entry['name']}-{entry['version']}-{entry['abi']}.{bottle_ext}")
        entries.append(entry)
    if not entries:
        raise ValueError("No bottles found for this tap")
    latest = {}
    for entry in entries:
        key = entry["name"], entry["abi"]
        if key not in latest or tuple(map(int, entry["version"].split('.'))) > tuple(map(int, latest[key].split('.'))):
            latest[key] = entry["version"]
    rows = []
    for entry in entries:
        rows.append("\t".join([entry["name"], entry["version"], entry["abi"], entry["bundle"], entry["hap_sha256"],
                             base_url.rstrip('/') + '/' + entry["bottle_path"],
                             "1" if latest[entry["name"],entry["abi"]] == entry["version"] else "0", ','.join(entry["commands"])]))
    metadata = {"schema_version":2, "tap":tap, "packages":entries}
    payload = output / "catalog"
    payload.mkdir(parents=True, exist_ok=True)
    write_json(payload / "registry.json", metadata)
    (payload / "registry.tsv").write_text(f"2\t{tap}\n")
    (payload / "index.tsv").write_text('\n'.join(rows) + '\n')
    archive = output / "index.tar.gz"
    with tarfile.open(archive, 'w:gz') as tar:
        for path in sorted(payload.iterdir()):
            tar.add(path, arcname='catalog/' + path.name)
    (output / 'index.tar.gz.sha256').write_text(f'{digest(archive)}  index.tar.gz\n')
    print(f"Published registry {tap}: {archive}", flush=True)
    return archive


def ensure_hnp(abi):
    data = manifest()
    package = ROOT / "dist" / abi / f"{data['name']}.hnp"
    current = False
    if package.is_file():
        with zipfile.ZipFile(package) as archive:
            path = f"{data['name']}/ocp-manifest.json"
            if path in archive.namelist():
                current = json.loads(archive.read(path)).get("assembly_sha256") == configuration_digest()
    if not current:
        run([ROOT / "scripts/build-hnp.sh", "--abi", abi])
    return package


def wrap_hap(package, data, abi, work, unsigned):
    if work.exists():
        shutil.rmtree(work)
    hnp_directory = work / "hnp" / abi
    hnp_directory.mkdir(parents=True)
    shutil.copy2(package, hnp_directory / package.name)
    write_json(work / "module.json", {
        "app": {"bundleName": data["bundle_name"], "vendor": "ocp", "versionCode": data["version_code"],
                "versionName": data["version"], "minAPIVersion": 18, "targetAPIVersion": 24,
                "apiReleaseType": "Release", "debug": True, "bundleType": "app",
                "label": "OCP" if data["bundle_name"] == manifest()["bundle_name"] else data["name"].removeprefix("ocp_"),
                "icon": "", "hideDesktopIcon": True},
        "module": {"name": "entry", "type": "entry", "packageName": "entry",
                   "deviceTypes": ["2in1", "tablet", "phone"], "deliveryWithInstall": True,
                   "installationFree": False, "hnpPackages": [{"package": package.name, "type": "public"}]}
    })
    run(java_tool(sdk_path(), "app_packing_tool.jar") + ["--mode", "hap", "--json-path", work / "module.json",
        "--hnp-path", work / "hnp", "--out-path", unsigned, "--force", "true"])
    with zipfile.ZipFile(unsigned) as archive:
        if set(archive.namelist()) != {"module.json", f"hnp/{abi}/{package.name}"}:
            raise ValueError("The installation HAP must contain only metadata and HNP")
    (unsigned.parent / f"{unsigned.name}.sha256").write_text(f"{digest(unsigned)}  {unsigned.name}\n")
    print(f"Built headless installation package {unsigned}", flush=True)
    return unsigned


def hap(abi):
    data = manifest()
    package = ensure_hnp(abi)
    return wrap_hap(package, data, abi, ROOT / "build" / abi / "hap", package.parent / "ocp-unsigned.hap")


def hdc(args, *command):
    result = subprocess.run([os.environ.get("OCP_HDC", "hdc"), "-s", args.server, "-t", args.target,
                             *map(str, command)], check=True, capture_output=True, text=True,
                            timeout=180 if command and command[0] == "install" else 45)
    output = result.stdout + result.stderr
    if "[Fail]" in output or "Connect server failed" in output:
        raise ValueError(output.strip())
    return output


def _load_formula_checker():
    checker_path = ROOT / "scripts/check-formulas.py"
    spec = importlib.util.spec_from_file_location("ocp_check_formulas", checker_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build_tap(repo, abi, tools=None, version=None, dry_run=False, debug_udid=None, signed_hap=None):
    """Validate a declarative tap repository and assemble selected tool bottles without custom scripts."""
    repo = Path(repo).expanduser().resolve()
    checker = _load_formula_checker()
    checker.validate_tap(repo, strict_tap=True)
    tap_meta = json.loads((repo / "tap.json").read_text())
    tap = tap_meta["name"]
    formulas = sorted((repo / "installer").glob("*/component.json"))
    all_names = {json.loads(path.read_text())["name"] for path in formulas}
    if tools:
        unknown = sorted(set(tools) - all_names)
        if unknown:
            raise ValueError(f"Requested tool(s) not in tap: {', '.join(unknown)}")
        formulas = [path for path in formulas if json.loads(path.read_text())["name"] in tools]
    if not formulas:
        raise ValueError("No formulas selected")
    if (version or signed_hap) and len(formulas) != 1:
        raise ValueError("--version and --signed-hap require exactly one selected --tool")
    for config in formulas:
        component = json.loads(config.read_text())
        selected_version = version or component["version"]
        asset = resolve_component_asset(component, abi, version=selected_version)
        if dry_run:
            print(
                f"DRY_RUN tap={tap} tool={component['name']} version={selected_version} "
                f"abi={abi} url={asset['url']} sha256={asset['sha256']} root={asset['root']}",
                flush=True,
            )
        else:
            bottle(component["name"], selected_version, abi, tap, config, debug_udid=debug_udid, signed_hap=signed_hap)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("build", "prepare", "pack", "hap", "component"):
        command = sub.add_parser(action)
        command.add_argument("--abi", choices=MACHINES, default="arm64-v8a")
        if action == "component":
            command.add_argument("--config", required=True, type=Path)
            command.add_argument("--stage", required=True, type=Path)
            command.add_argument("--metadata-dir", required=True, type=Path)
    command = sub.add_parser("bottle")
    command.add_argument("formula")
    command.add_argument("--version", required=True)
    command.add_argument("--abi", choices=MACHINES, default="arm64-v8a")
    command.add_argument("--tap", default="core")
    signing = command.add_mutually_exclusive_group()
    signing.add_argument("--debug-udid", help="Sign tools for this emulator using an SDK debug profile")
    signing.add_argument("--signed-hap", type=Path, help="Use a HAP already signed by the trusted release job")
    command.add_argument("--config", type=Path, required=True, help="Formula from the independent tool repository")
    command = sub.add_parser("build-tap")
    command.add_argument("--repo", type=Path, required=True, help="Path to declarative tap repository")
    command.add_argument("--abi", choices=MACHINES, default="arm64-v8a")
    command.add_argument("--tool", action="append", help="Build only this tool; repeat to select several")
    command.add_argument("--version", help="Select a version when building exactly one tool")
    command.add_argument("--dry-run", action="store_true", help="Validate and print resolved template assets without assembling")
    tap_signing = command.add_mutually_exclusive_group()
    tap_signing.add_argument("--debug-udid", help="Sign tools for this emulator using an SDK debug profile")
    tap_signing.add_argument("--signed-hap", type=Path, help="Use a HAP already signed by the trusted release job")
    command = sub.add_parser("publish")
    command.add_argument("--tap", required=True)
    command.add_argument("--base-url", required=True)
    command.add_argument("--output", type=Path, required=True)
    command = sub.add_parser("install")
    command.add_argument("--target", required=True)
    command.add_argument("--server", default="127.0.0.1:8710")
    args = parser.parse_args()
    if args.action == "build":
        run([ROOT / "scripts/build-hnp.sh", "--abi", args.abi])
    elif args.action == "prepare":
        print(prepare(args.abi))
    elif args.action == "component":
        assemble_component(args.config, args.abi, args.stage, args.metadata_dir)
    elif args.action == "pack":
        pack(args.abi)
    elif args.action == "hap":
        hap(args.abi)
    elif args.action == "bottle":
        bottle(args.formula, args.version, args.abi, args.tap, args.config, args.debug_udid, args.signed_hap)
    elif args.action == "build-tap":
        build_tap(args.repo, args.abi, args.tool, args.version, args.dry_run, args.debug_udid, args.signed_hap)
    elif args.action == "publish":
        publish(args.tap, args.base_url, args.output)
    else:
        machine = hdc(args, "shell", "uname", "-m").strip()
        abi = {"aarch64": "arm64-v8a", "x86_64": "x86_64", "armv7l": "armeabi-v7a"}[machine]
        output = hdc(args, "install", "-r", hap(abi))
        print(output.strip(), flush=True)
        if "install bundle successfully" not in output:
            raise ValueError("Installation failed")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError, zipfile.BadZipFile) as error:
        print(f"ocp: {error}", file=sys.stderr)
        sys.exit(1)
