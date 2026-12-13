"""Exercise the installed binary in an unrelated working directory."""
import argparse
import json
import os
from pathlib import Path
from queue import Empty, Queue
import subprocess
import tempfile
import shutil
from threading import Thread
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
            system_root = Path(os.environ['SYSTEMROOT'])
            env.update(SYSTEMROOT=str(system_root), PATH=str(system_root / 'System32'),
                       USERPROFILE=work, LOCALAPPDATA=str(Path(work) / 'AppData' / 'Local'),
                       APPDATA=str(Path(work) / 'AppData' / 'Roaming'), TEMP=work, TMP=work)
        smoke_protocol(binary, work, env)
    print('Installed binary: initialize, fail-closed validation, optional methods and shutdown passed')


def smoke_protocol(binary, work, env):
    with tempfile.TemporaryFile() as stderr, subprocess.Popen(
        [str(binary)], cwd=work, env=env, stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=stderr, encoding='utf-8',
    ) as process:
        lines = Queue()

        def read_stdout():
            try:
                for line in process.stdout:
                    lines.put(line)
            finally:
                lines.put(None)

        reader = Thread(target=read_stdout, daemon=True)
        reader.start()
        try:
            check_responses(process, lines)
        except (Empty, OSError, ValueError, AssertionError, subprocess.TimeoutExpired) as error:
            if process.poll() is None:
                process.kill()
            exit_code = process.wait(timeout=10)
            stderr.seek(0)
            diagnostics = stderr.read(4096).decode('utf-8', errors='replace').strip()
            raise RuntimeError(f'Packaged driver smoke failed (exit {exit_code}): {diagnostics or error}') from error
        finally:
            reader.join(timeout=10)
        stderr.seek(0)
        diagnostics = stderr.read(4096).decode('utf-8', errors='replace').strip()
        assert not diagnostics, diagnostics


def check_responses(process, lines):
    for rid, method, params in [
        ('init-è-日本', 'initialize', {}),
        (2, 'test_connection', {'params': {'extra': {'mode': 'data_api'}}}),
        (3, 'unsupported', {}),
        (4, 'get_routines', {'params': {'driver': 'amazon-redshift'}, 'schema': 'public'}),
        (5, 'shutdown', {}),
    ]:
        process.stdin.write(json.dumps(dict(jsonrpc='2.0', id=rid, method=method, params=params), ensure_ascii=False) + '\n')
        process.stdin.flush()
        line = lines.get(timeout=20)
        assert line is not None, f'Driver exited before replying to {method}'
        response = json.loads(line)
        assert response['id'] == rid
        if method in ('initialize', 'shutdown'):
            assert response['result'] is None
        elif rid == 4:
            assert response['error']['code'] == -32602
        else:
            assert 'error' in response
    assert process.wait(timeout=20) == 0
    assert lines.get(timeout=10) is None, 'Unexpected output after shutdown'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', type=Path)
    parser.add_argument('--manifest', type=Path)
    parser.add_argument('--release-tag')
    args = parser.parse_args()
    smoke(args.stage, args.manifest, args.release_tag)
