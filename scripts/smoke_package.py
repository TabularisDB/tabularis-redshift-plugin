"""Exercise the installed binary in an unrelated working directory."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import shutil
import zipfile


def smoke(stage, standalone=None, release_tag=None):
    stage = Path(stage).resolve()
    with tempfile.TemporaryDirectory() as work:
        installed = Path(work) / 'installed'
        if stage.suffix == '.zip':
            with zipfile.ZipFile(stage) as archive:
                archive.extractall(installed)
                for member in archive.infolist():
                    path = installed / member.filename
                    if path.is_file():
                        path.chmod((member.external_attr >> 16) & 0o777 or 0o644)
        else:
            shutil.copytree(stage, installed, symlinks=True)
        manifest = json.loads((installed / '.tabularium').read_text())
        if standalone:
            expected = json.loads(standalone.read_text())
            if os.name == 'nt':
                expected['executable'] += '.exe'
            assert expected == manifest, 'Standalone manifest does not match the archive'
        if release_tag:
            assert release_tag == f'v{manifest["version"]}', 'Manifest version does not match the release tag'
        binary = installed / manifest['executable']
        assert binary.is_file() and (installed / 'ui/dist/index.js').is_file()
        assert (installed / 'licenses/PYTHON-LICENSE.txt').is_file()
        env = {'PATH': '/usr/bin:/bin', 'HOME': work, 'AWS_EC2_METADATA_DISABLED': 'true', 'LANG': 'en_US.UTF-8'}
        if os.name == 'nt':
            env['SYSTEMROOT'] = os.environ['SYSTEMROOT']
        process = subprocess.Popen([str(binary)], cwd=work, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for rid, method, params in [
            (1, 'initialize', {}),
            (2, 'test_connection', {'params': {'extra': {'mode': 'data_api'}}}),
            (3, 'unsupported', {}),
            (4, 'get_routines', {'params': {'driver': 'amazon-redshift'}, 'schema': 'public'}),
            (5, 'shutdown', {}),
        ]:
            process.stdin.write(json.dumps(dict(jsonrpc='2.0',id=rid,method=method,params=params))+'\n')
            process.stdin.flush()
            response = json.loads(process.stdout.readline())
            assert response['id'] == rid
            if rid in (1, 5):
                assert response['result'] is None
            elif rid == 4:
                assert response['error']['code'] == -32602
            else:
                assert 'error' in response
        assert process.wait(timeout=20) == 0
        process.stdin.close()
        assert not process.stdout.read().strip()
        assert not process.stderr.read().strip()
    print('Installed binary: initialize, fail-closed validation, optional methods and shutdown passed')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', type=Path)
    parser.add_argument('--manifest', type=Path)
    parser.add_argument('--release-tag')
    args = parser.parse_args()
    smoke(args.stage, args.manifest, args.release_tag)
