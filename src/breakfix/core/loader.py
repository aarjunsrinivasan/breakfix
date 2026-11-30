"""Import a copy of a package from an arbitrary directory (e.g. a run workspace).

Hidden tests and agent-written regression tests run against *copies* of the app under test
(``workspace/<app>`` or ``workspace/baseline/<app>``). Each copy is imported under a unique
module name so several copies can coexist in one interpreter.
"""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path
from types import ModuleType


def load_package_from(path: str | Path, prefix: str) -> ModuleType:
    pkg_dir = Path(path).resolve()
    name = f"{prefix}_{hashlib.sha1(str(pkg_dir).encode()).hexdigest()[:10]}"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(
        name, pkg_dir / "__init__.py", submodule_search_locations=[str(pkg_dir)]
    )
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load a package from {pkg_dir}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module
