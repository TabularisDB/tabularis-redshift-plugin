"""Exercise the installed plugin in an unrelated working directory."""
import argparse
import json
import os
from pathlib import Path
from queue import Empty, Queue
import subprocess
import tempfile
import shutil
import sys
from threading import Thread
import zipfile


def smoke(stage, standalone=None, release_tag=None, interpreters=None):
    stage = Path(stage).resolve()
    interpreters = interpreters or {f'cp{sys.version_info.major}{sys.version_info.minor}': sys.executable}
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
            assert expected == manifest, 'Standalone manifest does not match the archive'
        if release_tag:
            assert release_tag == f'v{manifest["version"]}', 'Manifest version does not match the release tag'
        entry = installed / manifest['executable']
        assert entry.name == 'plugin.py' and entry.is_file()
        modules = [extension['module'] for extension in manifest['ui_extensions']]
        assert 'ui/dist/cache-action.js' in modules
        for path in (*modules, 'LICENSE'):
            assert (installed / path).is_file()
        assert not list(installed.rglob('*.pyc'))
        assert not list(installed.rglob('*.exe'))
        env = {'PATH': '/usr/bin:/bin', 'HOME': work, 'AWS_EC2_METADATA_DISABLED': 'true', 'LANG': 'en_US.UTF-8'}
        if os.name == 'nt':
            system_root = Path(os.environ['SYSTEMROOT'])
            env.update(SYSTEMROOT=str(system_root), PATH=str(system_root / 'System32'),
                       USERPROFILE=work, LOCALAPPDATA=str(Path(work) / 'AppData' / 'Local'),
                       APPDATA=str(Path(work) / 'AppData' / 'Roaming'), TEMP=work, TMP=work)
        for abi, interpreter in interpreters.items():
            vendor = installed / '_vendor' / abi
            if abi == 'cp313' and (installed / '_vendor' / 'botocore').is_dir():
                vendor = installed / '_vendor'
            common = installed / '_vendor' / 'common'
            assert any((path / 'redshift_connector/files/redshift-ca-bundle.crt').is_file() for path in (vendor, common))
            assert any(list((path / 'botocore/data/redshift-data').glob('*/service-2.json*')) for path in (vendor, common))
            # Import an ABI-specific extension as well as running the stdio contract.
            subprocess.run(
                [interpreter, '-S', '-c', 'import sys; sys.path[:0] = sys.argv[1:]; from lxml import etree',
                 str(vendor), str(common)],
                cwd=work, env=env, timeout=20, check=True,
            )
            # Ignore installed site-packages so only the archive supplies dependencies.
            smoke_protocol([interpreter, '-S', str(entry)], work, env)
            print(f'Installed plugin ({abi}): native import and stdio smoke passed')


def smoke_protocol(command, work, env):
    with tempfile.TemporaryFile() as stderr, subprocess.Popen(
        command, cwd=work, env=env, stdin=subprocess.PIPE,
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
        (6, 'extension', {'method': 'redshift_clear_schema_cache',
                          'args': {'connection_id': 'smoke-test'},
                          'context': {'plugin_id': 'amazon-redshift', 'scope': 'account-setup'}}),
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
        elif rid == 6:
            assert response['result'] == {'cleared': True}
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
