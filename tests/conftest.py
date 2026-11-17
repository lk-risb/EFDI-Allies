"""Generate the protobuf bindings on first use (they are not committed) into generated/, which protocols/__init__.py joins to the `protocols`
package, and put the repo root, control/ and generated/ on the path. Needs grpcio-tools (or protoc)."""

import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
BUILD = ROOT / "generated"        # where protocols/__init__.py looks for the bindings, as in EFDI-Gateway (compose/generated)


def _protoc():
    """grpcio-tools first: its gencode matches the installed protobuf runtime; a newer system protoc can produce bindings the runtime refuses."""
    try:
        import grpc_tools  # noqa: F401
        return [sys.executable, "-m", "grpc_tools.protoc"]
    except ImportError:
        return [shutil.which("protoc") or "protoc"]


def pytest_configure(config):
    sys.path.insert(0, str(ROOT))
    if not BUILD.exists():
        BUILD.mkdir()
        mine = sorted(str(p.relative_to(ROOT)) for p in (ROOT / "protocols").rglob("*.proto") if "sapient_msg" not in p.parts)
        subprocess.run(_protoc() + ["-I", str(ROOT), "--python_out=" + str(BUILD)] + mine, check=False, capture_output=True, cwd=ROOT)
        vendor = ROOT / "protocols" / "vendors" / "sapient"
        flex = sorted(str(p.relative_to(vendor)) for p in (vendor / "sapient_msg").rglob("*.proto"))
        subprocess.run(_protoc() + ["-I", str(vendor), "--python_out=" + str(BUILD)] + flex, check=False, capture_output=True, cwd=vendor)
    sys.path.insert(0, str(ROOT / "control"))
    sys.path.insert(0, str(BUILD))
