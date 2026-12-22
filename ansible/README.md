# Ansible

An example to adapt. It installs this repository on your own Debian machines (the inventory group `c2_hosts`) and runs the services you choose (`c2/run-c2.sh` commands) as `efdi-allies@<name>`.

1. `cd ansible`
2. `cp inventory/hosts.example.yml inventory/hosts.yml`, then set the hosts and `allies_services`.
3. Set `allies_repo_url` in `inventory/group_vars/c2_hosts/main.yml`.
4. Set `allies_c2_env_src` to your `c2.env`, or edit the copied example on the host. Set `POD_STATE_DIR` in it.
5. `ansible-playbook playbooks/c2-host.yml --check --diff`
6. `ansible-playbook playbooks/c2-host.yml --ask-vault-pass`

`use_netbird: true` also joins a NetBird mesh (`vault.yml`, see `vault.example.yml`). Fusion, relays and the NVG export have no service.

Check a host: `systemctl status 'efdi-allies@*'`, `journalctl -u efdi-allies@tak-out`.
