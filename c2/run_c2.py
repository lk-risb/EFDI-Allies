#!/usr/bin/env python3
"""Start one C2 bridge with the settings in a file. Runs on Linux, Windows and macOS, with the Python that holds the packages (.venv).

    run_c2.py <command> [options of the program, such as --verbose or --help]

The settings file is c2.env beside this script (copy c2.env.example); EFDI_C2_ENV=<file> picks another one.
"""
import os
import re
import runpy
import sys
from pathlib import Path

OWN = Path(__file__).resolve().parent                              # EFDI-Allies: c2/, EFDI-Gateway: scripts/
ROOT = OWN.parent                                                  # the repository; transformer/ lies here
GATEWAY = (ROOT / "compose" / "bridges").is_dir()
CODE = ROOT / "compose" if GATEWAY else ROOT / "c2"

PROGRAMS = {                                                       # command: program, its fixed options, what it does
    "tak-out": ("bridges/vendors/tak/tak_bridge.py", ["--direction", "out"], "Zenoh tracks to TAK Server (CoT)"),
    "tak-in": ("bridges/vendors/tak/tak_bridge.py", ["--direction", "in"], "TAK Server to Zenoh"),
    "sitaware-out": ("bridges/vendors/sitaware/sitaware_bridge.py", ["--direction", "out"], "Zenoh tracks as an NVG feed for SitaWare"),
    "sitaware-in": ("bridges/vendors/sitaware/sitaware_nvg_bridge.py", [], "SitaWare NVG exports to Zenoh"),
    "fusion": ("protocols/vendors/random/fusion.py", [], "track fusion; without it no output shows a raw radar track"),
    "translator": ("../transformer/main.py", [], "protocol decoders; names of routes may follow, such as cat48@zenoh"),
    "aartos-raw": ("bridges/vendors/aaronia/aartos_bridge.py", [], "raw AARTOS data to Zenoh, for the route aartos"),
    "asterix-raw": ("bridges/vendors/asterix/asterix_bridge.py", [], "raw ASTERIX data of another router to Zenoh, for the routes cat<N>"),
    "nffi-layer": ("layers/vendors/sitaware/nffi_layer.py", [], "TAK users to SitaWare as NFFI"),
    "ffi-layer": ("layers/vendors/sitaware/ffi_layer.py", [], "TAK users to SitaWare as FFI"),
    "nffi-bridge": ("bridges/vendors/nffi/nffi_bridge.py", [], "raw NFFI bytes to Zenoh"),
    "ffi-bridge": ("bridges/vendors/nffi/ffi_bridge.py", [], "raw FFI bytes to Zenoh"),
}
if GATEWAY:
    del PROGRAMS["aartos-raw"]                                     # the gateway takes AARTOS data from an edge router


def load_settings(file: Path) -> None:
    """KEY=VALUE lines into the environment. A value is data: nothing in it is run or replaced. One pair of quotes around it is removed."""
    if not file.is_file():
        print(f"no settings file {file} (copy c2.env.example): using the environment as it is", file=sys.stderr)
        return
    for line in file.read_text(encoding="utf-8-sig").splitlines():
        key, equals, value = line.partition("=")
        if equals and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            quoted = re.fullmatch(r"([\"'])(.*)\1", value)
            os.environ[key] = quoted[2] if quoted else value


def prepare() -> None:
    """The settings, and the folders that the programs import from: the transformer, then the C2 code."""
    load_settings(Path(os.environ.get("EFDI_C2_ENV") or OWN / "c2.env"))
    if GATEWAY:
        os.environ.setdefault("TRANSLATOR_CHECKS_MODULE", "protocols.vendors.random.fusion_checks")
    shared = ROOT / "transformer"
    folders = [shared, shared / "control", shared / "generated", CODE, CODE / "control", CODE / "generated", CODE / "generated" / "protocols"]
    sys.path[1:1] = [str(folder) for folder in folders]
    os.chdir(CODE)


def start(program: str, options: list[str]) -> None:
    """Runs the program in this process, so that a stop of the service reaches it."""
    prepare()
    from translator.engine import plain_output                     # on the path since prepare()
    plain_output()
    sys.path[0] = str(Path(program).parent)
    sys.argv = [program, *options]
    runpy.run_path(program, run_name="__main__")


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command not in PROGRAMS:
        print(__doc__ + "\n" + "\n".join(f"    {name:13} {about}" for name, (_, _, about) in PROGRAMS.items()))
        raise SystemExit(2)
    script, fixed, _ = PROGRAMS[command]
    start(str((CODE / script).resolve()), fixed + sys.argv[2:])
