"""PyInstaller entry point for the Fex Translator desktop bundle.

The same executable serves as the GUI and (via a ``fex`` symlink or ``--cli``)
as the command-line interface.  This keeps the Linux bundle self-contained.
"""

from __future__ import annotations

import os
import sys


def main() -> int:
    name = os.path.basename(sys.argv[0]).lower()
    args = sys.argv[1:]
    is_cli = name in {"fex", "fex-cli", "fex-translator-cli"} or "--cli" in args
    if is_cli:
        from fex.cli.main import main as cli_main

        return int(cli_main([a for a in args if a != "--cli"]) or 0)
    from fex.gui.app import main as gui_main

    return int(gui_main(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
