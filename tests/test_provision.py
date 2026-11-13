"""provision/: the first-boot seed and the unattended installer render what they promise and refuse what they should."""
import base64
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SEED = ROOT / "provision" / "make-seed.sh"
INST = ROOT / "provision" / "make-installer.sh"
PUB = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAItestkeytestkeytestkeytestkeytestkeytestkey1 operator@test"
needs_iso_tools = pytest.mark.skipif(shutil.which("xorriso") is None, reason="xorriso is not installed")


def run(script, *args, cwd):
    return subprocess.run([str(script), *args], cwd=cwd, capture_output=True, text=True)


@pytest.fixture
def files(tmp_path):
    (tmp_path / "op.pub").write_text(PUB + "\n")
    (tmp_path / "nb.key").write_text("ONE-TIME-KEY-1234\n")
    return tmp_path


def read_iso_file(iso, name, tmp_path):
    dest = tmp_path / ("x-" + name.strip("/").replace("/", "_"))
    subprocess.run(["xorriso", "-osirrox", "on", "-indev", str(iso), "-extract", name, str(dest)], capture_output=True, check=True)
    return dest.read_text()


@needs_iso_tools
def test_seed_has_user_key_hostname_and_no_password_login(files):
    r = run(SEED, "--hostname", "edge-a", "--ssh-key", "op.pub", "--out", "seed.iso", cwd=files)
    assert r.returncode == 0, r.stderr
    data = read_iso_file(files / "seed.iso", "/user-data", files)
    assert "hostname: edge-a" in data and PUB in data
    assert "ssh_pwauth: false" in data and "NOPASSWD" in data
    assert not re.search(r"@[A-Z_]+@", data), "an unreplaced placeholder is left"


@needs_iso_tools
def test_seed_carries_a_setup_key_only_when_given(files):
    run(SEED, "--hostname", "edge-a", "--ssh-key", "op.pub", "--out", "plain.iso", cwd=files)
    assert "ONE-TIME-KEY" not in read_iso_file(files / "plain.iso", "/user-data", files)
    r = run(SEED, "--hostname", "edge-a", "--ssh-key", "op.pub", "--netbird-key-file", "nb.key", "--netbird-url", "https://nb.example", "--out", "key.iso", cwd=files)
    assert r.returncode == 0 and "secret" in r.stdout
    assert "ONE-TIME-KEY-1234" in read_iso_file(files / "key.iso", "/user-data", files)


@pytest.mark.parametrize("args", [
    ["--hostname", "bad host", "--ssh-key", "op.pub"],
    ["--hostname", "edge-a", "--ssh-key", "missing.pub"],
    ["--hostname", "edge-a", "--ssh-key", "op.pub", "--ip", "10.0.0.5/24"],
    ["--hostname", "edge-a", "--ssh-key", "op.pub", "--netbird-url", "http://plain.example"],
])
def test_seed_refuses_bad_input(files, args):
    r = run(SEED, *args, cwd=files)
    assert r.returncode == 2


def test_installer_requires_the_disk_and_a_real_iso(files):
    (files / "fake.iso").write_text("not an iso")
    base = ["--iso", "fake.iso", "--hostname", "edge-a", "--ssh-key", "op.pub"]
    assert run(INST, *base, cwd=files).returncode == 2  # no --disk
    assert "required" in run(INST, *base, cwd=files).stderr
    assert run(INST, *base, "--disk", "sda", cwd=files).returncode == 2  # not a /dev path
    assert run(INST, *base, "--disk", "/dev/sda", cwd=files).returncode == 2  # not a Debian netinst


def test_installer_preseed_renders_disk_key_and_join_script(files, monkeypatch):
    """Render only the preseed (the ISO step needs a real netinst ISO): run the embedded renderer through the script's own python block."""
    text = INST.read_text()
    block = text.split("python3 - ")[1].split("<<'PY'\n")[1].split("\nPY\n")[0]
    out = files / "preseed.cfg"
    r = subprocess.run(["python3", "-", str(ROOT / "provision"), str(out), "/dev/nvme0n1", "edge-a", PUB, "Europe/Vilnius", "https://nb.example", str(files / "nb.key"), "10.0.0.5/24", "10.0.0.1", "10.0.0.1", ""],
                       input=block, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    cfg = out.read_text()
    assert "partman-auto/method string lvm" in cfg and "new_vg_name string edge-a-vg" in cfg and "tasksel/first multiselect ssh-server, standard" in cfg
    assert "disable_ipv6 = 1" in cfg and "Unattended-Upgrade \"0\"" in cfg
    assert "partman-auto/disk string /dev/nvme0n1" in cfg and "passwd/root-login boolean false" in cfg
    assert "netcfg/get_ipaddress string 10.0.0.5" in cfg and "netcfg/get_netmask string 255.255.255.0" in cfg
    assert PUB in cfg and "ONE-TIME-KEY-1234" in cfg
    assert not re.search(r"@[A-Z_]+@", cfg), "an unreplaced placeholder is left"
    joined = base64.b64decode(re.search(r"echo '([A-Za-z0-9+/=]{100,})' \| base64 -d > /target/usr/local/sbin/efdi-join-mesh.sh", cfg).group(1)).decode()
    assert "\n\n" not in cfg.split("late_command string", 1)[1], "a blank line would cut the late_command"
    assert "https://nb.example" in joined and 'hostname "edge-a"' in joined and "timeout 120 netbird up" in joined


HASH = "$y$j9T$abcdefghijklmnopqrstu.$abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQ"


def render_preseed(files, hash_file):
    block = INST.read_text().split("python3 - ")[1].split("<<'PY'\n")[1].split("\nPY\n")[0]
    out = files / "p.cfg"
    r = subprocess.run(["python3", "-", str(ROOT / "provision"), str(out), "/dev/sda", "edge-a", PUB, "Europe/Vilnius", "https://nb.example", "", "", "", "", hash_file],
                       input=block, capture_output=True, text=True)
    return r, out


def test_installer_has_no_password_unless_a_hash_is_given(files):
    r, out = render_preseed(files, "")
    assert r.returncode == 0, r.stderr
    assert "passwd/user-password-crypted password !" in out.read_text()


def test_installer_console_password_is_the_given_hash_only(files):
    (files / "h").write_text(HASH + "\n")
    r, out = render_preseed(files, str(files / "h"))
    assert r.returncode == 0, r.stderr
    cfg = out.read_text()
    assert "passwd/user-password-crypted password " + HASH in cfg
    assert "PasswordAuthentication no" in cfg and "passwd/root-login boolean false" in cfg


@pytest.mark.parametrize("bad", ["plaintext-password", "$1$md5$abcdefghij", "short"])
def test_installer_refuses_a_plain_password_as_hash(files, bad):
    (files / "h").write_text(bad + "\n")
    r, _ = render_preseed(files, str(files / "h"))
    assert r.returncode != 0 and "not a crypted hash" in r.stderr


@needs_iso_tools
def test_seed_console_password(files):
    (files / "h").write_text(HASH + "\n")
    r = run(SEED, "--hostname", "edge-a", "--ssh-key", "op.pub", "--console-password-hash-file", "h", "--out", "s.iso", cwd=files)
    assert r.returncode == 0, r.stderr
    data = read_iso_file(files / "s.iso", "/user-data", files)
    assert "lock_passwd: false" in data and "passwd: " + HASH in data and "ssh_pwauth: false" in data
    (files / "h").write_text("plaintext\n")
    assert run(SEED, "--hostname", "edge-a", "--ssh-key", "op.pub", "--console-password-hash-file", "h", cwd=files).returncode != 0


def test_netbird_key_needs_a_url(files):
    r = run(SEED, "--hostname", "host-a", "--ssh-key", "op.pub", "--netbird-key-file", "nb.key", "--out", "x.iso", cwd=files)
    assert r.returncode == 2 and "--netbird-url is required" in r.stderr


@pytest.mark.parametrize("args,word", [
    (["--interface", "eth 0"], "--interface"),
    (["--mirror", "https://mirror.example"], "--mirror"),
    (["--mirror", "mirror.example", "--mirror-dir", "debian"], "--mirror-dir"),
    (["--proxy", "http://user:pw@proxy.example:3128"], "--proxy"),
    (["--proxy", "socks5://proxy.example"], "--proxy"),
])
def test_installer_refuses_bad_network_overrides(files, args, word):
    (files / "fake.iso").write_text("not an iso")
    r = run(INST, "--iso", "fake.iso", "--disk", "/dev/sda", "--hostname", "host-a", "--ssh-key", "op.pub", *args, cwd=files)
    assert r.returncode == 2 and word in r.stderr


WRITE = ROOT / "provision" / "write-usb.sh"


def test_write_usb_needs_root_and_a_device_path(files):
    (files / "i.iso").write_bytes(b"x" * 4096)
    assert run(WRITE, "--iso", "i.iso", "--device", "sdb", cwd=files).returncode == 2
    r = run(WRITE, "--iso", "i.iso", "--device", "/dev/sdb", cwd=files)
    import os
    if os.geteuid() != 0:
        assert r.returncode == 2 and "sudo" in r.stderr


def test_write_usb_to_a_file_copies_and_verifies(files):
    iso = files / "i.iso"
    iso.write_bytes(bytes(range(256)) * 64)
    target = files / "stick.img"
    r = run(WRITE, "--iso", "i.iso", "--device", str(target), "--to-file", "--confirm-device", str(target), cwd=files)
    assert r.returncode == 0 and "written and verified" in r.stdout
    assert target.read_bytes() == iso.read_bytes()


def test_write_usb_confirmation_must_repeat_the_device(files):
    (files / "i.iso").write_bytes(b"x" * 4096)
    target = files / "stick.img"
    r = run(WRITE, "--iso", "i.iso", "--device", str(target), "--to-file", "--confirm-device", "/dev/sdz", cwd=files)
    assert r.returncode == 2 and "repeat" in r.stderr and not target.exists()


def test_proxy_stays_on_the_installed_machine(files):
    block = (ROOT / "provision" / "make-installer.sh").read_text().split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
    out = files / "preseed.cfg"
    args = ["python3", "-", str(ROOT / "provision"), str(out), "/dev/sda", "host-a", PUB, "Etc/UTC", "https://nb.example", "", "", "", "", "", "http://proxy.example:3128"]
    r = subprocess.run(args, input=block, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    cfg = out.read_text()
    assert "/target/etc/apt/apt.conf.d/80proxy" in cfg and "http://proxy.example:3128" in cfg
    assert not re.search(r"@[A-Z_]+@", cfg)
    late = cfg.split("d-i preseed/late_command", 1)[1]
    assert late.count("\n\n") == 0 or late.index("\n\n") > late.index("provisioned by"), "a blank line breaks late_command"
    args[-1] = ""
    assert subprocess.run(args, input=block, capture_output=True, text=True).returncode == 0
    assert "80proxy" not in out.read_text()


PXE = ROOT / "provision" / "make-pxe.sh"


def _netboot_tree(tmp_path):
    """A minimal stand-in for Debian's netboot.tar.gz (same paths)."""
    import tarfile
    src = tmp_path / "nbsrc" / "debian-installer" / "amd64"
    (src / "grub").mkdir(parents=True)
    for n in ("linux", "initrd.gz"):
        (src / n).write_bytes(b"x")
    (src / "grub" / "grub.cfg").write_text("menuentry 'Install' {\n}\n")
    tar = tmp_path / "netboot.tar.gz"
    with tarfile.open(tar, "w:gz") as t:
        t.add(tmp_path / "nbsrc" / "debian-installer", arcname="debian-installer")
    return tar


def test_pxe_writes_one_machine_and_removes_it(files):
    tar = _netboot_tree(files)
    (files / "tftp").mkdir(); (files / "http").mkdir()
    args = ["--netboot", str(tar), "--tftp-root", str(files / "tftp"), "--http-root", str(files / "http"), "--server", "http://10.0.0.5:8080",
            "--mac", "AA:BB:CC:DD:EE:FF", "--disk", "/dev/sda", "--hostname", "pxe-a", "--ssh-key", "op.pub"]
    r = run(PXE, *args, cwd=files)
    assert r.returncode == 0, r.stderr
    pre = files / "http" / "aa-bb-cc-dd-ee-ff.cfg"
    assert pre.stat().st_mode & 0o777 == 0o600 and "partman-auto/disk string /dev/sda" in pre.read_text()
    amd = files / "tftp" / "debian-installer" / "amd64"
    assert "url=http://10.0.0.5:8080/aa-bb-cc-dd-ee-ff.cfg" in (amd / "pxelinux.cfg" / "01-aa-bb-cc-dd-ee-ff").read_text()
    assert "hostname=pxe-a " in (amd / "pxelinux.cfg" / "01-aa-bb-cc-dd-ee-ff").read_text()  # the preseed hostname is too late over PXE
    assert "pxe-a" in (amd / "grub" / "mac" / "aa:bb:cc:dd:ee:ff.cfg").read_text()
    assert (amd / "pxelinux.cfg" / "01-aa-bb-cc-dd-ee-ff").stat().st_mode & 0o044 == 0o044, "the TFTP server runs as another user and must read it"
    assert (amd / "grub" / "mac").stat().st_mode & 0o005 == 0o005
    run(PXE, *args, cwd=files)  # again: the hook in grub.cfg is added once
    assert (amd / "grub" / "grub.cfg").read_text().count("efdi-per-mac") == 1
    r = run(PXE, "--remove", "--tftp-root", str(files / "tftp"), "--http-root", str(files / "http"), "--mac", "aa:bb:cc:dd:ee:ff", cwd=files)
    assert r.returncode == 0 and not pre.exists() and not (amd / "pxelinux.cfg" / "01-aa-bb-cc-dd-ee-ff").exists()


@pytest.mark.parametrize("extra,word", [(["--ip", "10.0.0.9/24"], "DHCP"), (["--mac", "nope"], "--mac"), (["--server", "https://x"], "--server")])
def test_pxe_refuses_bad_input(files, extra, word):
    (files / "tftp").mkdir(); (files / "http").mkdir()
    base = {"--netboot": "x", "--tftp-root": str(files / "tftp"), "--http-root": str(files / "http"), "--server": "http://10.0.0.5", "--mac": "aa:bb:cc:dd:ee:ff",
            "--disk": "/dev/sda", "--hostname": "pxe-a", "--ssh-key": "op.pub"}
    base.update(dict(zip(extra[::2], extra[1::2])))
    flat = [x for kv in base.items() for x in kv]
    r = run(PXE, *flat, cwd=files)
    assert r.returncode == 2 and word in r.stderr


# --- --generic: one stick for many machines (named by MAC, the one internal disk) ---
PICK = ROOT / "provision" / "pick-disk.sh"
GENHOST = ROOT / "provision" / "generic-hostname.sh"


def _fake_disks(tmp_path, disks):
    """disks: {name: (removable, path-contains-usb)}; returns env for pick-disk.sh and the file debconf-set writes to."""
    sysblock, log = tmp_path / "sys-block", tmp_path / "set.log"
    for name, (removable, usb) in disks.items():
        real = tmp_path / "devices" / ("usb1" if usb else "pci0") / name
        real.mkdir(parents=True)
        (real / "removable").write_text("%d\n" % removable)
        sysblock.mkdir(exist_ok=True)
        (sysblock / name).symlink_to(real)
    stub = tmp_path / "debconf-set"
    stub.write_text('#!/bin/sh\necho "$1 $2" >> %s\n' % log)
    stub.chmod(0o755)
    lister = tmp_path / "list-devices"
    lister.write_text("#!/bin/sh\n" + "".join("echo /dev/%s\n" % n for n in disks))
    lister.chmod(0o755)
    env = {"PATH": "/usr/bin:/bin", "EFDI_SYSFS": str(sysblock), "EFDI_LIST_DEVICES": str(lister), "EFDI_DEBCONF_SET": str(stub)}
    return env, log


def test_generic_picks_the_one_internal_disk_and_skips_the_boot_stick(tmp_path):
    env, log = _fake_disks(tmp_path, {"sda": (1, True), "nvme0n1": (0, False)})
    r = subprocess.run(["sh", str(PICK)], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert log.read_text().splitlines() == ["partman-auto/disk /dev/nvme0n1", "grub-installer/bootdev /dev/nvme0n1"]


@pytest.mark.parametrize("disks", [{"sda": (0, False), "sdb": (0, False)}, {"sda": (1, True)}, {"sda": (1, False)}])
def test_generic_refuses_to_guess_the_disk(tmp_path, disks):
    env, log = _fake_disks(tmp_path, disks)
    r = subprocess.run(["sh", str(PICK)], env=env, capture_output=True, text=True)
    assert r.returncode == 1 and "Refusing to erase" in r.stderr
    assert not log.exists()


def _fake_nics(tmp_path, nics):
    net = tmp_path / "net"
    for name, mac in nics.items():
        (net / name).mkdir(parents=True)
        (net / name / "address").write_text(mac + "\n")
        if mac != "virtual":
            (net / name / "device").mkdir()
    return net


def test_generic_hostname_is_the_first_physical_mac(tmp_path):
    net = _fake_nics(tmp_path, {"docker0": "02:42:AA:BB:CC:DD", "enp3s0": "A4:BB:6D:0F:12:AB", "enp4s0": "11:22:33:44:55:66"})
    (net / "docker0" / "device").rmdir()
    target = tmp_path / "target" / "etc"
    target.mkdir(parents=True)
    (target / "hosts").write_text("127.0.0.1 localhost\n127.0.1.1 debian\n")
    r = subprocess.run(["sh", str(GENHOST), "", str(tmp_path / "target")], env={"PATH": "/usr/bin:/bin", "EFDI_SYSNET": str(net)}, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert (target / "hostname").read_text() == "a4bb6d0f12ab\n"
    assert (target / "hosts").read_text() == "127.0.0.1 localhost\n127.0.1.1 a4bb6d0f12ab\n"


def test_generic_hostname_fails_without_a_physical_card(tmp_path):
    net = _fake_nics(tmp_path, {"lo": "00:00:00:00:00:00"})
    (net / "lo" / "device").rmdir()
    (tmp_path / "t" / "etc").mkdir(parents=True)
    r = subprocess.run(["sh", str(GENHOST), "", str(tmp_path / "t")], env={"PATH": "/usr/bin:/bin", "EFDI_SYSNET": str(net)}, capture_output=True, text=True)
    assert r.returncode == 1 and not (tmp_path / "t" / "etc" / "hostname").exists()


def test_generic_installer_preseed_has_no_fixed_disk_or_name(files):
    r = run(INST, "--generic", "--ssh-key", "op.pub", "--preseed-only", "p.cfg", cwd=files)
    assert r.returncode == 0, r.stderr
    p = (files / "p.cfg").read_text()
    assert "partman-auto/disk" not in p and "grub-installer/bootdev" not in p
    early = re.search(r"partman/early_command string echo '([A-Za-z0-9+/=]+)'", p)
    assert early and b"list-devices" in base64.b64decode(early.group(1))
    assert "efdi-hostname.sh ''" in p
    join = base64.b64decode(re.search(r"echo '([A-Za-z0-9+/=]+)' \| base64 -d > /target/usr/local/sbin/efdi-join-mesh.sh", p).group(1)).decode()
    assert '--hostname "$(hostname)"' in join


@pytest.mark.parametrize("extra", [["--disk", "/dev/sda"], ["--hostname", "x-host"]])
def test_generic_refuses_a_fixed_disk_or_name(files, extra):
    for script, tail in ((INST, ["--preseed-only", "p.cfg"]), (SEED, [])):
        if script is SEED and extra[0] == "--disk":
            continue
        r = run(script, "--generic", *extra, "--ssh-key", "op.pub", *tail, cwd=files)
        assert r.returncode == 2 and "--generic" in r.stderr


@needs_iso_tools
def test_generic_seed_names_the_machine_at_first_boot(files):
    r = run(SEED, "--generic", "--ssh-key", "op.pub", "--netbird-key-file", "nb.key", "--netbird-url", "https://nb.example.org", "--out", "seed.iso", cwd=files)
    assert r.returncode == 0, r.stderr
    data = read_iso_file(files / "seed.iso", "/user-data", files)
    assert "preserve_hostname: true" in data and "manage_etc_hosts: false" in data
    assert 'efdi-generic-hostname.sh, "", ""' in data and "/usr/local/sbin/efdi-generic-hostname.sh" in data
    assert 'netbird up --hostname "$(hostname)"' in data and "hostname: generic" not in data
