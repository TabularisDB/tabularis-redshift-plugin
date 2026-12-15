"""Build a Tabularis script archive with locked dependencies."""
import filecmp
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import zipfile

from jsonschema import validate

from smoke_package import smoke

ROOT = Path(__file__).resolve().parents[1]


def matching_directory(original, candidate):
    if not candidate.is_dir():
        return False
    files = sorted(path.relative_to(original) for path in original.rglob('*') if path.is_file())
    return files == sorted(path.relative_to(candidate) for path in candidate.rglob('*') if path.is_file()) and all(
        filecmp.cmp(original / path, candidate / path, shallow=False) for path in files
    )


def share_identical_dependencies(vendor, interpreters):
    # Share only whole directories with identical contents across every ABI.
    first, *others = (vendor / abi for abi in interpreters)
    common = vendor / 'common'
    common.mkdir()
    for package in sorted(first.iterdir()):
        copies = [target / package.name for target in others]
        if package.is_dir() and all(matching_directory(package, copy) for copy in copies):
            package.rename(common / package.name)
            for copy in copies:
                shutil.rmtree(copy)


def bundle_dependencies(stage, requirements, interpreters):
    uv = shutil.which('uv')
    subprocess.run(
        [uv, 'export', '--quiet', '--locked', '--no-dev', '--no-emit-project',
         '--no-header', '--output-file', str(requirements)],
        cwd=ROOT, check=True,
    )
    for abi, interpreter in interpreters.items():
        subprocess.run(
            [uv, 'pip', 'install', '--python', interpreter, '--target', str(stage / '_vendor' / abi),
             '--link-mode', 'copy', '--only-binary', ':all:', '--require-hashes', '-r', str(requirements)],
            cwd=ROOT, check=True,
        )
    share_identical_dependencies(stage / '_vendor', interpreters)


def build(output=ROOT / 'dist'):
    if sys.version_info[:2] != (3, 13):
        raise SystemExit('Build plugin archives with Python 3.13.')
    interpreters = {'cp313': sys.executable}
    for minor in (11, 12, 14, 15):
        executable = subprocess.check_output(['uv', 'python', 'find', f'3.{minor}'], cwd=ROOT, text=True).strip()
        machine, release_level = subprocess.check_output(
            [executable, '-c', 'import platform, sys; print(platform.machine(), sys.version_info.releaselevel)'],
            text=True,
        ).split()
        if release_level != 'final':
            raise SystemExit(f'Build with a stable Python 3.{minor} release.')
        if machine.lower() != platform.machine().lower():
            raise SystemExit(f'Python 3.{minor} must match the build architecture {platform.machine()}.')
        interpreters[f'cp3{minor}'] = executable
    manifest_path = ROOT / '.tabularium'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    schema = ROOT / 'docs/reference/registry-driver.schema.json'
    validate(manifest, json.loads(schema.read_text(encoding='utf-8')))
    release_tag = os.getenv('GITHUB_REF_NAME') if os.getenv('GITHUB_REF_TYPE') == 'tag' else None
    if release_tag and release_tag != f'v{manifest["version"]}':
        raise SystemExit('Release tag must be v followed by the .tabularium version')

    subprocess.run([sys.executable, '-m', 'pytest', '-q'], cwd=ROOT, check=True)
    npm = shutil.which('npm')
    for task in ('typecheck', 'test', 'build'):
        subprocess.run([npm, 'run', task], cwd=ROOT / 'ui', check=True)

    system = {'Darwin': 'darwin', 'Linux': 'linux', 'Windows': 'win'}[platform.system()]
    arch = 'arm64' if platform.machine().lower() in ('arm64', 'aarch64') else 'x64'
    filename = f'amazon-redshift-{manifest["version"]}-{system}-{arch}.zip'
    output.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as temp:
        stage = Path(temp) / 'plugin'
        stage.mkdir()
        bundle_dependencies(stage, Path(temp) / 'requirements.txt', interpreters)
        for name in ('.tabularium', 'plugin.py', 'README.md', 'LICENSE', 'uv.lock'):
            shutil.copy2(ROOT / name, stage / name)
        for directory in ('redshift_plugin', 'ui/dist', 'assets', 'docs'):
            shutil.copytree(ROOT / directory, stage / directory)

        archive = Path(temp) / filename
        with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as bundle:
            for file in sorted(stage.rglob('*')):
                relative = file.relative_to(stage)
                if '__pycache__' in relative.parts or file.suffix == '.pyc':
                    continue
                # Runtime imports do not need package installation locks or console wrappers.
                if relative.parts[0] == '_vendor' and (
                    file.name == '.lock'
                    or relative.parts[2:3] in (('bin',), ('Scripts',))
                    or (file.parent.name == 'setuptools' and file.suffix == '.exe')
                ):
                    continue
                if file.is_file():
                    bundle.write(file, relative.as_posix())
        smoke(archive, standalone=manifest_path, release_tag=release_tag, interpreters=interpreters)
        checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
        archive.replace(output / filename)
        (output / (filename + '.sha256')).write_text(f'{checksum}  {filename}\n', encoding='utf-8')
        shutil.copy2(manifest_path, output / 'default.tabularium')
    print(output / filename)


if __name__ == '__main__':
    build()
