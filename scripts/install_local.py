"""Install a local plugin archive without overwriting an existing driver."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import zipfile


def install(archive, destination):
    archive = archive.resolve()
    destination = destination.resolve()
    if destination.exists():
        raise RuntimeError('Destination already exists; preserve or back up the existing driver before replacing it')
    checksum = archive.with_suffix(archive.suffix + '.sha256')
    expected = checksum.read_text().split()[0]
    if hashlib.sha256(archive.read_bytes()).hexdigest() != expected:
        raise RuntimeError('Archive checksum mismatch')
    with tempfile.TemporaryDirectory() as work:
        stage = (Path(work) / 'driver').resolve()
        stage.mkdir()
        with zipfile.ZipFile(archive) as source:
            for member in source.infolist():
                path = (stage / member.filename).resolve()
                if not path.is_relative_to(stage):
                    raise RuntimeError('Unsafe archive path')
                source.extract(member, stage)
                if path.is_file():
                    path.chmod((member.external_attr >> 16) & 0o777 or 0o644)
        manifest = json.loads((stage / '.tabularium').read_text())
        if manifest.get('id') != 'amazon-redshift':
            raise RuntimeError('Unexpected plugin identity')
        license_file = 'LICENSE' if manifest['executable'] == 'plugin.py' else 'licenses/PYTHON-LICENSE.txt'
        for required in (manifest['executable'], 'ui/dist/index.js', license_file):
            if not (stage / required).is_file():
                raise RuntimeError('Incomplete plugin archive')
        if manifest['executable'] == 'plugin.py':
            vendor = stage / '_vendor'
            legacy = (vendor / 'botocore').is_dir()
            packaged = (vendor / 'common' / 'botocore').is_dir() and all(
                (vendor / abi / 'lxml').is_dir() for abi in ('cp311', 'cp312', 'cp313', 'cp314', 'cp315')
            )
            if not (legacy or packaged):
                raise RuntimeError('Missing packaged Python dependencies')
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(stage, destination)
        for path in stage.rglob('*'):
            if path.is_file():
                installed = destination / path.relative_to(stage)
                if hashlib.sha256(path.read_bytes()).digest() != hashlib.sha256(installed.read_bytes()).digest():
                    raise RuntimeError('Installed file verification failed')
    print(f'Installed and verified amazon-redshift {manifest["version"]}: {destination}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('archive', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    install(args.archive, args.destination)
