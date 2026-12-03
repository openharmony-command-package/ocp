#!/usr/bin/env python3
"""Emulator-only debug signing using the SDK's public OpenHarmony test keys."""
import argparse
import json
import re
import shutil
import subprocess
import time
import uuid
import zipfile
from pathlib import Path

from ocp import ROOT, digest, java_tool, run, sdk_path, write_json

_DECIPHER_JS = r"""
const crypto = require("crypto"), fs = require("fs"), path = require("path");
const COMPONENT = new Int8Array([49,243,9,115,214,175,91,184,211,190,177,88,101,131,192,119]);
function readDirBytes(d) {
  const f = fs.readdirSync(d).filter(x => x !== ".DS_Store")[0];
  return new Int8Array(fs.readFileSync(path.join(d, f)));
}
function xor(a, b) {
  const out = new Int8Array(a.byteLength);
  for (let i = 0; i < a.byteLength; i++) out[i] = a[i] ^ b[i];
  return out;
}
function aesGcmDecrypt(key, data) {
  const cLen = ((255 & data[0]) << 24) | ((255 & data[1]) << 16) | ((255 & data[2]) << 8) | (255 & data[3]);
  const ivLen = data.length - 4 - cLen;
  const iv = data.slice(4, 4 + ivLen);
  const decipher = crypto.createDecipheriv("aes-128-gcm", key, iv);
  decipher.setAuthTag(data.slice(data.length - 16));
  return Buffer.concat([decipher.update(data.subarray(4 + ivLen, data.length - 16)), decipher.final()]);
}
function decryptPwd(materialDir, hexPwd) {
  const mat = path.join(materialDir, "material");
  const fdDir = path.join(mat, "fd");
  const fds = fs.readdirSync(fdDir).filter(x => x !== ".DS_Store").map(x => readDirBytes(path.join(fdDir, x)));
  fds.push(COMPONENT);
  let xored = xor(fds[0], fds[1]);
  for (let i = 2; i < fds.length; i++) xored = xor(xored, fds[i]);
  const salt = readDirBytes(path.join(mat, "ac"));
  const rootKey = new Int8Array(crypto.pbkdf2Sync(Buffer.from(xored).toString(), salt, 10000, 16, "sha256"));
  const workMat = readDirBytes(path.join(mat, "ce"));
  const key = new Int8Array(aesGcmDecrypt(rootKey, workMat));
  return aesGcmDecrypt(key, new Int8Array(Buffer.from(hexPwd, "hex"))).toString("utf-8");
}
const [materialDir, keyHex, storeHex] = process.argv.slice(1);
process.stdout.write(JSON.stringify({
  keyPwd: decryptPwd(materialDir, keyHex),
  storePwd: decryptPwd(materialDir, storeHex),
}));
"""


class DevEcoSigner:
    @staticmethod
    def _resolve_profile(build_profile: Path | None = None) -> Path:
        if build_profile is not None:
            return build_profile.expanduser().resolve()
        valid = []
        for candidate in (ROOT / 'signing.local.json', ROOT / 'ui/app/build-profile.json5'):
            if candidate.is_file():
                try:
                    configs = json.loads(candidate.read_text()).get('app', {}).get('signingConfigs', [])
                    if configs and configs[0].get('material'):
                        valid.append(candidate.resolve())
                except Exception:
                    continue
        if valid:
            return max(valid, key=lambda path: path.stat().st_mtime)
        return (ROOT / 'ui/app/build-profile.json5').resolve()

    def __init__(self, build_profile: Path | None = None):
        self.sdk = sdk_path()
        self.build_profile = self._resolve_profile(build_profile)
        data = json.loads(self.build_profile.read_text())
        configs = data.get('app', {}).get('signingConfigs', [])
        if not configs or 'material' not in configs[0]:
            raise ValueError(f'No signingConfigs material found in {self.build_profile}')
        self.material = configs[0]['material']
        store_file = Path(self.material['storeFile']).expanduser().resolve()
        material_dir = store_file.parent
        node = self.sdk.parents[2] / 'tools/node/bin/node'
        if not node.is_file():
            node = Path(shutil.which('node') or 'node')
        if (material_dir / 'material').is_dir() and re.fullmatch(r'[0-9A-Fa-f]{32,}', self.material['keyPassword']):
            decrypted = json.loads(subprocess.check_output(
                [str(node), '-e', _DECIPHER_JS, str(material_dir), self.material['keyPassword'], self.material['storePassword']],
                text=True,
            ))
            self.key_pwd = decrypted['keyPwd']
            self.store_pwd = decrypted['storePwd']
        else:
            self.key_pwd = self.material['keyPassword']
            self.store_pwd = self.material['storePassword']

    @staticmethod
    def available(build_profile: Path | None = None) -> bool:
        path = DevEcoSigner._resolve_profile(build_profile)
        if not path.is_file():
            return False
        try:
            configs = json.loads(path.read_text()).get('app', {}).get('signingConfigs', [])
            return bool(configs and configs[0].get('material'))
        except Exception:
            return False

    def sign(self, source: Path, output: Path) -> Path:
        source = source.expanduser().resolve()
        output = output.expanduser().resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        run(java_tool(self.sdk, 'hap-sign-tool.jar') + [
            'sign-app', '-mode', 'localSign',
            '-keyAlias', self.material['keyAlias'],
            '-keyPwd', self.key_pwd,
            '-appCertFile', Path(self.material['certpath']).expanduser().resolve(),
            '-profileFile', Path(self.material['profile']).expanduser().resolve(),
            '-inFile', source,
            '-inForm', 'zip',
            '-signAlg', self.material.get('signAlg', 'SHA256withECDSA'),
            '-keystoreFile', Path(self.material['storeFile']).expanduser().resolve(),
            '-keystorePwd', self.store_pwd,
            '-outFile', output,
            '-compatibleVersion', '24',
        ])
        (output.parent / (output.name + '.sha256')).write_text(f'{digest(output)}  {output.name}\n')
        return output

class DebugSigner:
    def __init__(self, udid):
        if not re.fullmatch(r'[0-9A-Fa-f]{32,128}', udid):
            raise ValueError('Expected an emulator UDID, not an HDC host:port target')
        self.udid = udid
        self.sdk = sdk_path()
        self.work = ROOT / '.cache/debug-signing'
        self.work.mkdir(parents=True, exist_ok=True)
        self.keystore = self.work / 'debug-keys.p12'
        self.chain = self.work / 'app-cert-chain.cer'
        libraries = self.sdk / 'toolchains/lib'
        if not self.keystore.is_file():
            shutil.copy2(libraries / 'OpenHarmony.p12', self.keystore)
        self.keystore.chmod(0o600)
        if not self.chain.is_file():
            keytool = Path(java_tool(self.sdk, 'hap-sign-tool.jar')[0]).with_name('keytool')
            for alias, output in [('openharmony application ca','ca.cer'),('openharmony application root ca','root.cer')]:
                run([keytool,'-exportcert','-rfc','-alias',alias,'-keystore',self.keystore,'-storepass','123456','-file',self.work/output])
            run(java_tool(self.sdk,'hap-sign-tool.jar') + ['generate-app-cert',
                '-keyAlias','openharmony application release','-keyPwd','123456',
                '-issuer','C=CN,O=OpenHarmony,OU=OpenHarmony Team,CN=OpenHarmony Application CA',
                '-issuerKeyAlias','openharmony application ca','-issuerKeyPwd','123456',
                '-subject','C=CN,O=OpenHarmony,OU=OCP Development,CN=OCP Emulator Debug',
                '-validity','30','-signAlg','SHA256withECDSA','-rootCaCertFile',self.work/'root.cer',
                '-subCaCertFile',self.work/'ca.cer','-keystoreFile',self.keystore,'-keystorePwd','123456',
                '-outForm','certChain','-outFile',self.chain])
        self.leaf = re.search(r'-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----', self.chain.read_text(), re.S).group(0) + '\n'

    def sign(self, source, output, bm=False, hide_desktop=None):
        with zipfile.ZipFile(source) as archive:
            module = json.loads(archive.read('module.json'))
        bundle = module['app']['bundleName']
        profile = json.loads((self.sdk/'toolchains/lib/UnsgnedDebugProfileTemplate.json').read_text())
        now = int(time.time())
        profile.update(uuid=str(uuid.uuid4()), validity={'not-before':now-3600,'not-after':now+30*86400})
        profile['bundle-info'].update({'bundle-name':bundle,'development-certificate':self.leaf,
                                       'apl':'normal','app-feature':'hos_normal_app'})
        requested = {entry['name'] for entry in module['module'].get('requestPermissions', [])}
        acls = ['ohos.permission.ALLOW_USE_BM','ohos.permission.ALLOW_EXTERNAL_NATIVE_CODE'] if bm else []
        if not set(acls).issubset(requested):
            raise ValueError('Debug host must declare every requested ACL permission')
        profile['acls'] = {'allowed-acls':acls}
        headless_hnp = bool(module['module'].get('hnpPackages')) and not module['module'].get('abilities')
        if hide_desktop is None:
            hide_desktop = headless_hnp
        profile['app-privilege-capabilities'] = ['AllowAppDesktopIconHide'] if hide_desktop else []
        profile['permissions'] = {'restricted-permissions':[]}
        profile['debug-info'] = {'device-id-type':'udid','device-ids':[self.udid]}
        profile_json = self.work / (bundle+'.json'); provision = profile_json.with_suffix('.p7b')
        write_json(profile_json, profile)
        run(java_tool(self.sdk,'hap-sign-tool.jar')+['sign-profile','-mode','localSign',
            '-keyAlias','openharmony application profile debug','-keyPwd','123456',
            '-profileCertFile',self.sdk/'toolchains/lib/OpenHarmonyProfileDebug.pem',
            '-inFile',profile_json,'-signAlg','SHA256withECDSA','-keystoreFile',self.keystore,
            '-keystorePwd','123456','-outFile',provision])
        output = output.resolve(); output.parent.mkdir(parents=True, exist_ok=True)
        run(java_tool(self.sdk,'hap-sign-tool.jar')+['sign-app','-mode','localSign',
            '-keyAlias','openharmony application release','-keyPwd','123456','-appCertFile',self.chain,
            '-profileFile',provision,'-inFile',source,'-signAlg','SHA256withECDSA','-keystoreFile',self.keystore,
            '-keystorePwd','123456','-outFile',output,'-compatibleVersion','24'])
        (output.parent/(output.name+'.sha256')).write_text(f'{digest(output)}  {output.name}\n')
        return output

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('hap', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--udid', required=True)
    parser.add_argument('--bm', action='store_true')
    args = parser.parse_args()
    DebugSigner(args.udid).sign(args.hap.resolve(), args.output, args.bm)
