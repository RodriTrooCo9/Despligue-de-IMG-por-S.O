---
name: agent-boundaries
description: >-
  Mapa de áreas protegidas y roles de subagentes especializados del repositorio
  (Ironic Standalone, Debian Netboot, OpenStack Kolla, Inventario/Prod y QA).
  Consultar antes de delegar cambios o modificar múltiples módulos.
---

# Áreas y Límites de Agentes

La fuente declarativa de reglas está en [areas.json](../../areas.json) y se hace cumplir en tiempo de ejecución mediante el hook `PreToolUse` ([hooks.json](../../hooks.json) + [protect_areas.py](../../scripts/protect_areas.py)).

## Áreas protegidas (nadie las edita directamente)
- **Secretos e inventario real:** `.env`, `inventory/nodes.csv`, `inventory/*/env`, `inventory/*/vault.yml`, `ansible/keys/*` (salvo `.gitkeep`/`README.md`), `openstack/secrets/*` (salvo `*.example*`/`README.md`).
- **Archivos generados:** `inventory/*/generated.yml`, `inventory/*/group_vars/all/netboot.yml`, `openstack/generated/*` (salvo `.gitkeep`). Regenerar con `make sync-inventory` o `make kolla-sync`.
- **Artefactos binarios:** `artifacts/*` (salvo `.gitkeep`/`README.md`).
- **Fuera de alcance:** Kubernetes/RKE2, Nexus, Observabilidad y Bastion hardening.

## Agentes especializados y su área permitida

| Agente | Puede editar | NO debe tocar |
| :--- | :--- | :--- |
| `ironic-standalone-agent` | `ansible/site.yml`, `ansible/playbooks/10-controller/*`, `ansible/playbooks/20-provisioning/01_ironic_mass_deploy.yml`, `ansible/playbooks/30-validation/01_verify_os.yml`, `ansible/roles/ironic/*`, `ansible/roles/pxe_controller/*`, `cloud-init/*`, `tests/test_os_provisioning.py`, `tests/test_fleet_safety.py` | `debian_netboot`, `openstack/*`, `scripts/kolla/*`, secretos, generados |
| `debian-netboot-agent` | `ansible/roles/debian_netboot/*`, `ansible/playbooks/20-provisioning/02_debian_netboot.yml`, `network/ipxe/debian-netboot/*`, `tests/test_debian_netboot.py` | `ironic`, `pxe_controller`, `cloud-init/*`, `openstack/*`, `scripts/kolla/*`, secretos, generados |
| `openstack-kolla-agent` | `openstack/*` (excepto `secrets/` reales y `generated/`), `scripts/kolla/*`, `tests/test_kolla_provisioning.py` | `ansible/roles/*`, `cloud-init/*`, secretos, generados |
| `inventory-prod-agent` | `inventory/*.example*`, `inventory/prod/{hosts.yml,group_vars/all/vars.yml}`, `scripts/{sync_inventory_from_csv.py,targets.py}`, `scripts/bootstrap/*`, `tests/test_csv_inventory_sync.py` | `inventory/nodes.csv`, `generated.yml`, `ansible/roles/*`, `openstack/*`, `scripts/kolla/*` |
| `qa-verifier-agent` | **Ningún archivo** (solo lectura + ejecución de checks) | Todo el repositorio en escritura |
