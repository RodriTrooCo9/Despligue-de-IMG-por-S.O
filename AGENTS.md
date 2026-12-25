---
description: Reglas de alcance, portabilidad y seguridad para el proyecto de instalación masiva de SO con OpenStack Ironic, Bifrost/Ansible y PXE.
---

# Reglas del Proyecto: Instalación Masiva de SO

## 1. Alcance estricto
- Este repositorio cubre **únicamente** la instalación masiva de sistemas operativos (PXE, `dnsmasq`, `iPXE`, Nginx HTTPBoot, OpenStack Ironic Standalone/Kolla, Debian Netboot y `cloud-init`).
- **No agregar** playbooks, roles ni variables de Kubernetes/RKE2, Nexus, Observabilidad (Prometheus/Grafana/Coroot) ni Bastion hardening.

## 2. Portabilidad
- **Nunca hardcodear** IDs de nodos del laboratorio anterior (`306`, `314`, `315`, `269`, `279`, `280`, `320`, `321`, `nodo-*`), usuarios personales (`n123`, `n306`, `aget-ic`, `io`), MACs de fábrica ni IPs literales sin respaldo de variable en `inventory/`.
- Excluir siempre `pxe_controller` de `dhcp-host` (`dnsmasq.conf.j2`) y del enrolamiento en `baremetal.yaml.j2`.
- En `dnsmasq.conf.j2`, `dhcp-mac` debe tener exactamente 6 octetos (ej. `aa:bb:cc:*:*:*` o `*:*:*:*:*:*`).

## 3. Reglas técnicas de Ironic y Hardware Físico (`prod`)
- Mantener montaje unificado en `ironic-conductor.service.j2` (`-v {{ ironic_storage_root }}:/shared:rw`) para evitar `[Errno 18] Invalid cross-device link`.
- Los equipos destino para Ironic con `qcow2` requieren **mínimo 4096 MB de RAM** (IPA descomprime en RAM) y firmware **UEFI sin Secure Boot** (`AHCI`, `UEFI Network Stack` y `PXE IPv4` habilitados).
- La red de aprovisionamiento PXE debe estar aislada y **sin otro servidor DHCP** activo en el segmento.
- El usuario usa `fish` en CachyOS: entregar scripts ejecutables `.sh` o comandos compatibles cuando se den instrucciones interactivas.

## 4. Verificación obligatoria tras cambios
1. `python3 -m unittest discover -s tests -v`
2. `ansible-playbook -i inventory/prod/hosts.yml ansible/site.yml --syntax-check`
3. `find scripts/ network/ cloud-init/ -name "*.sh" -exec bash -n {} +`
