"""Launch the driver from source or with its packaged dependencies."""
import json
from pathlib import Path
import sys
import sysconfig


PACKAGED_RUNTIMES = {
    (3, 11): "cp311",
    (3, 12): "cp312",
    (3, 13): "cp313",
    (3, 14): "cp314",
    (3, 15): "cp315",
}


def report_startup_error(message):
    """Keep the protocol available so the host can report why startup failed."""
    for line in iter(lambda: sys.stdin.buffer.readline(1048577), b""):
        if len(line) > 1048576:
            break
        try:
            request = json.loads(line)
        except ValueError:
            continue
        if not isinstance(request, dict) or "id" not in request:
            continue
        response = {"jsonrpc": "2.0", "id": request["id"]}
        shutdown = request.get("method") == "shutdown"
        if shutdown:
            response["result"] = None
        else:
            response["error"] = {"code": -32000, "message": message}
        print(json.dumps(response), flush=True)
        if shutdown:
            break


if __name__ == "__main__":
    vendor = Path(__file__).resolve().parent / "_vendor"
    if vendor.is_dir():
        abi = PACKAGED_RUNTIMES.get(sys.version_info[:2])
        if not abi or sys.implementation.name != "cpython" or sysconfig.get_config_var("Py_GIL_DISABLED"):
            version = ".".join(map(str, sys.version_info[:2]))
            implementation = sys.implementation.name
            report_startup_error(
                f"This Redshift package supports standard CPython 3.11 through 3.15. "
                f"Tabularis launched {implementation} {version}. "
                "Set the path to a supported interpreter in the Redshift plugin settings."
            )
            raise SystemExit
        dependencies = vendor / abi
        if not dependencies.is_dir():
            report_startup_error(
                f"The Redshift archive is missing its bundled dependencies for Python "
                f"{sys.version_info.major}.{sys.version_info.minor}. Reinstall the complete plugin ZIP."
            )
            raise SystemExit
        sys.path[:0] = [str(dependencies), str(vendor / "common")]

    from redshift_plugin.rpc import main

    main()
