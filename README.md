# EFDI-Allies

Protocol translators and TAK/SitaWare bridges over a [Zenoh](https://zenoh.io/) router that you run.

| Folder | Content |
|---|---|
| [`transformer/`](https://github.com/lk-risb/transformer) | git submodule: one module per protocol (ASTERIX, SAPIENT, STANAG, NFFI, CoT, NVG and more) and the engine that does the I/O |
| [`c2/`](c2/README.md) | TAK, SitaWare and NFFI/FFI bridges, track fusion, `run-c2.sh` |
| [`ansible/`](ansible/README.md) | install on Debian hosts, run as systemd services |
| [`docs/`](docs/README.md) | connect a C2, adapt the code, protocol references, JSON schemas |
| `scripts/` | `setup.sh` (install) |

## Install

Needs Python 3 with venv and your own Zenoh router.

```
git clone --recurse-submodules https://github.com/lk-risb/EFDI-Allies.git && cd EFDI-Allies
scripts/setup.sh                      # packages into .venv, protobuf bindings into transformer/generated/
. .venv/bin/activate
cp c2/c2.env.example c2/c2.env        # edit: router, namespace, C2
```

To update: `git pull`, then `scripts/setup.sh`.

Optional MGRS grid (needs a C compiler): `pip install -r requirements-mgrs.txt`.

## Run

```
c2/run-c2.sh translator               # every protocol route
c2/run-c2.sh tak-out                  # Zenoh tracks to TAK Server
```

Raw CAT-48 and CAT-20 radar tracks also need [fusion](c2/README.md#fusion). Without it, TAK and SitaWare do not draw them.

## Test

```
pip install -r requirements-test.txt
python3 -m pytest transformer/tests
python3 -m pytest c2/tests
```

## License

Apache-2.0, see [`LICENSE`](LICENSE). Third-party files keep their own licenses, see [`NOTICE`](NOTICE).
