import importlib.util
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent


def load_app(name):
    """Load app_<name>/app.py as its own module (both files are called app.py)."""
    path = ROOT / f"app_{name}" / "app.py"
    spec = importlib.util.spec_from_file_location(f"{name}_app", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"{name}_app"] = module
    spec.loader.exec_module(module)
    return module
