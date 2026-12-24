"""The ``fex`` command-line interface.

``fex.cli.main`` is both the module (``import fex.cli.main as cli``) and a
callable object (``from fex.cli import main; main([...])``).  The callable
module keeps the conventional ``from fex.cli.main import main`` import working
as well.
"""

from __future__ import annotations

import types

from . import main as _main_module


class _CallableMainModule(types.ModuleType):
    """Module proxy so ``from fex.cli import main`` yields a callable."""

    def __call__(self, argv=None, service=None):  # pragma: no cover - thin proxy
        return self.main(argv, service=service)


_main_module.__class__ = _CallableMainModule

main = _main_module
build_parser = _main_module.build_parser
UsageError = _main_module.UsageError

__all__ = ["main", "build_parser", "UsageError"]
