---
name: DevOps, Linux & Network Diagnostics
domain: devops_systems
description: Manage Linux systemd services, low-RAM Docker containers, SSH/TLS, and network diagnostics on constrained VMs.
---

## When to Use
Use when configuring Linux services, diagnosing network/DNS/TLS issues, running lightweight containers, or optimizing constrained VM resources.

## Execution Steps
1. Measure first: check RAM (`free -m`), disk (`df -h`), sockets (`ss -tulnp`), and service logs (`journalctl -u <svc> -n 50 --no-pager`).
2. Enforce VM limits: keep process RSS < 250 MiB, avoid building large Docker images locally on 1.67 GiB VMs (offload heavy builds when needed), and never run `swapoff`.
3. Apply reversible changes with a backup snapshot before editing `/etc` or service units.
4. Verify with real command output (`systemctl is-active`, `curl -fsI`, or `ss`) before claiming completion.
