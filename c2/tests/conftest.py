"""The C2 part runs on top of the transformer (../transformer, the program shared with EFDI-Gateway and partners): put both on the path the
way run-c2.sh does, and build the transformer's protobuf bindings on the first run (they are not committed)."""
import importlib
import importlib.util
import os
import pathlib
import sys
import tempfile

os.environ.setdefault("EFDI_STATS_DIR", os.path.join(tempfile.gettempdir(), "efdi-test-stats"))      # not the user's own state directory

C2 = pathlib.Path(__file__).resolve().parents[1]
TRANSFORMER = C2.parent / "transformer"
for _path in (TRANSFORMER / "generated", TRANSFORMER / "control", TRANSFORMER, C2):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))
# Several tests import a transformer module by its bare name (tak_layer, sitaware_layer, ...): appended last, so nothing here is shadowed.
for _sub in ("layers/vendors/tak", "layers/vendors/sitaware", "protocols/vendors/random", "protocols/vendors/nffi", "protocols/vendors/sitaware",
             "protocols/vendors/tak", "protocols/vendors/sapient"):
    if str(TRANSFORMER / _sub) not in sys.path:
        sys.path.append(str(TRANSFORMER / _sub))


def pytest_configure(config):
    if not (TRANSFORMER / "generated" / "protocols").exists():
        spec = importlib.util.spec_from_file_location("transformer_conftest", TRANSFORMER / "tests" / "conftest.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module._generate()
        importlib.invalidate_caches()
