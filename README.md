# EFDI-Allies

Building blocks from a running EFDI setup, for partners who run their own: TAK, SitaWare and NFFI/FFI bridges with track fusion, access rules and an install playbook. Take what you need. The bridges work over a [Zenoh](https://zenoh.io/) router that you run. The protocol decoders come from the [transformer](https://github.com/lk-risb/transformer) repository.

| Folder | Content |
|---|---|
| [`c2/`](c2/README.md) | TAK, SitaWare and NFFI/FFI bridges, track fusion, `run-c2.sh` |
| [`examples/zenoh-acl/`](examples/zenoh-acl/README.md) | Zenoh router access rules: exchange with a partner, send-only sensor sites |
| [`ansible/`](ansible/README.md) | example playbook: the bridges on Debian machines, as systemd services |
| [`docs/`](docs/README.md) | connect a C2, adapt the code, JSON schemas |
| `transformer/` | link (git submodule) to the [transformer](https://github.com/lk-risb/transformer): protocols, engine, marker appearance |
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
python3 -m pytest c2/tests
```

## License

Apache-2.0, see [`LICENSE`](LICENSE). Third-party files keep their own licenses, see [`NOTICE`](NOTICE).
