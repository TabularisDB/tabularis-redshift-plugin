import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


def test_packaged_launcher_reports_python_version_over_stdio(tmp_path):
    entry = tmp_path / "plugin.py"
    shutil.copyfile(Path(__file__).resolve().parents[1] / "plugin.py", entry)
    (tmp_path / "_vendor").mkdir()
    requests = [
        {"id": 1, "method": "initialize"},
        {"method": "cancel", "params": {"id": 1}},
        {"id": 2, "method": "test_connection"},
        {"id": 3, "method": "shutdown"},
    ]
    completed = subprocess.run(
        [sys.executable, "-c",
         "import runpy, sys; sys.version_info = (3, 16); runpy.run_path(sys.argv[1], run_name='__main__')",
         str(entry)],
        input="".join(json.dumps(dict(request, jsonrpc="2.0")) + "\n" for request in requests),
        text=True, capture_output=True, check=True, timeout=5,
    )
    initialize, connect, shutdown = map(json.loads, completed.stdout.splitlines())
    assert initialize["id"] == 1 and initialize["error"]["code"] == -32000
    assert "supports standard CPython 3.11 through 3.15" in initialize["error"]["message"]
    assert "launched cpython 3.16" in initialize["error"]["message"]
    assert connect == dict(initialize, id=2)
    assert shutdown == {"jsonrpc": "2.0", "id": 3, "result": None}
    assert not completed.stderr


@pytest.mark.parametrize(("minor", "abi"), [
    (11, "cp311"), (12, "cp312"), (13, "cp313"), (14, "cp314"), (15, "cp315"),
])
def test_packaged_launcher_selects_the_matching_dependency_bundle(tmp_path, minor, abi):
    entry = tmp_path / "plugin.py"
    shutil.copyfile(Path(__file__).resolve().parents[1] / "plugin.py", entry)
    for candidate in ("cp311", "cp312", "cp313", "cp314", "cp315"):
        package = tmp_path / "_vendor" / candidate / "redshift_plugin"
        package.mkdir(parents=True)
        (package / "__init__.py").touch()
        (package / "rpc.py").write_text(f"def main():\n    print({candidate!r})\n")
    completed = subprocess.run(
        [sys.executable, "-c",
         f"import runpy, sys; sys.version_info = (3, {minor}); runpy.run_path(sys.argv[1], run_name='__main__')",
         str(entry)],
        text=True, capture_output=True, check=True, timeout=5,
    )
    assert completed.stdout.strip() == abi
    assert not completed.stderr
