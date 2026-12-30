import sys
from pathlib import Path

HERE = Path(__file__).parents[1]
for folder in (HERE.parents[1], HERE):  # the repository, for examples/, and this integration
    sys.path.insert(0, str(folder))


def _entry():
    """lab.py next to the package lab/: Python would import the package, so the file gets a name of its own here."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("lab_entry", HERE / "lab.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sys.modules["lab_entry"] = module


_entry()
