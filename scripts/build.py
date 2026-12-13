"""Build a self-contained native archive without publishing it."""
import importlib.metadata
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import sysconfig
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def build():
    manifest = json.loads((ROOT / '.tabularium').read_text())
    if os.getenv('GITHUB_REF_TYPE') == 'tag' and os.getenv('GITHUB_REF_NAME') != f'v{manifest["version"]}':
        raise SystemExit('Release tag must be v followed by the .tabularium version')
    subprocess.run([sys.executable, '-m', 'pytest', '-q'], cwd=ROOT, check=True)
    npm = shutil.which('npm')
    subprocess.run([npm, 'run', 'typecheck'], cwd=ROOT / 'ui', check=True)
    subprocess.run([npm, 'test'], cwd=ROOT / 'ui', check=True)
    subprocess.run([npm, 'run', 'build'], cwd=ROOT / 'ui', check=True)
    subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean',
                    '--onedir', '--name', 'amazon-redshift-plugin',
                    '--collect-all', 'redshift_connector', '--collect-all', 'boto3',
                    '--collect-all', 'botocore', '--collect-all', 'certifi',
                    'plugin.py'], cwd=ROOT, check=True)
    stage = ROOT / 'dist' / 'amazon-redshift-plugin'
    suffix = '.exe' if sys.platform == 'win32' else ''
    manifest['executable'] = 'amazon-redshift-plugin' + suffix
    (stage / '.tabularium').write_text(json.dumps(manifest, indent=2) + '\n')
    standalone_manifest = stage.parent / 'default.tabularium'
    shutil.copy2(ROOT / '.tabularium', standalone_manifest)
    shutil.copytree(ROOT / 'ui' / 'dist', stage / 'ui' / 'dist', dirs_exist_ok=True)
    shutil.copytree(ROOT / 'docs', stage / 'docs', dirs_exist_ok=True)
    shutil.copytree(ROOT / 'assets', stage / 'assets', dirs_exist_ok=True)
    for name in ('README.md', 'LICENSE', 'uv.lock'):
        shutil.copy2(ROOT / name, stage / name)
    licenses = stage / 'licenses'
    licenses.mkdir(exist_ok=True)
    inventory = []
    for distribution in importlib.metadata.distributions():
        name = distribution.metadata['Name']
        inventory.append({'name': name, 'version': distribution.version})
        for file in distribution.files or []:
            if any(part.lower() in ('licenses', 'license', 'license.txt', 'license.md', 'notice') for part in file.parts):
                source = Path(distribution.locate_file(file))
                if source.is_file():
                    target = licenses / name / str(file)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, target)
    python_license = next((p for p in (Path(sysconfig.get_path('stdlib')) / 'LICENSE.txt',
                                      Path(sys.base_prefix) / 'LICENSE.txt') if p.is_file()), None)
    if python_license is None:
        raise RuntimeError('Python runtime license was not found')
    shutil.copy2(python_license, licenses / 'PYTHON-LICENSE.txt')
    (stage / 'build-inventory.json').write_text(json.dumps(dict(python=sys.version,platform=platform.platform(),packages=inventory),indent=2))
    system = {'Darwin': 'darwin', 'Linux': 'linux', 'Windows': 'win'}[platform.system()]
    arch = 'arm64' if platform.machine().lower() in ('arm64','aarch64') else 'x64'
    archive = ROOT / 'dist' / f'amazon-redshift-{manifest["version"]}-{system}-{arch}.zip'
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as output:
        for file in sorted(stage.rglob('*')):
            if file.is_file():
                output.write(file, file.relative_to(stage))
    archive.with_suffix(archive.suffix + '.sha256').write_text(
        hashlib.sha256(archive.read_bytes()).hexdigest() + '  ' + archive.name + '\n')
    subprocess.run([sys.executable, str(ROOT / 'scripts' / 'smoke_package.py'), str(archive),
                    '--manifest', str(standalone_manifest)], check=True)
    print(archive)


if __name__ == '__main__':
    build()
