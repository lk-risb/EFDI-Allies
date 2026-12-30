# Ansible

An example to adapt. It installs this repository on your own Debian machines (the inventory group `c2_hosts`) and runs the services you choose (`run_c2.py` commands) as `efdi-allies@<name>`.

1. `cd ansible`
2. `cp inventory/hosts.example.yml inventory/hosts.yml`, then set the hosts and `allies_services`.
3. Set `allies_repo_url` in `inventory/group_vars/c2_hosts/main.yml`.
4. Set `allies_c2_env_src` to your `c2.env`, or edit the copied example on the host. The services keep state and release rules in `/var/lib/efdi-allies` (`POD_STATE_DIR` in `c2.env` wins).
5. `ansible-playbook playbooks/c2-host.yml --check --diff`
6. `ansible-playbook playbooks/c2-host.yml --ask-vault-pass`

`use_netbird: true` also joins a NetBird mesh (`vault.yml`, see `vault.example.yml`).

Check a host: `systemctl status 'efdi-allies@*'`, `journalctl -u efdi-allies@tak-out`.
