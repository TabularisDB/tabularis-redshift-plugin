"""Launch the driver from source or with its packaged dependencies."""
from pathlib import Path
import sys


if __name__ == "__main__":
    vendor = Path(__file__).resolve().parent / "_vendor"
    if vendor.is_dir():
        if sys.version_info[:2] != (3, 13):
            raise SystemExit("This Redshift package requires Python 3.13. Set the interpreter in Tabularis plugin settings.")
        sys.path.insert(0, str(vendor))

    from redshift_plugin.rpc import main

    main()
