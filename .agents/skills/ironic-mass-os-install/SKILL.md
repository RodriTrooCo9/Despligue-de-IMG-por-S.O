---
name: ironic-mass-os-install
description: >-
  Runbook operativo para desplegar y depurar instalaciones masivas de Debian 13
  con OpenStack Ironic Standalone, PXE/dnsmasq y hardware físico bare-metal
  (servidores y PCs Dell OptiPlex 3020M). Usar cuando se prepare la PC semilla,
  se lancen despliegues en Ironic o se diagnostiquen fallos de BIOS, DHCP, IPA
  o arranque UEFI.
---

# Runbook: Instalación Masiva de SO (Ironic + PXE)

## Orden obligatorio en Ironic Standalone
1. Verificar API: `curl -sf http://<PXE_IP>:6385/`
2. Enrolar con `OS_AUTH_TYPE=none OS_ENDPOINT=http://<PXE_IP>:6385 baremetal create /opt/ironic/baremetal.yaml`
3. Transición obligatoria (respetar el orden):
   - `baremetal node set <nodo> --property capabilities='boot_mode:uefi'`
   - `baremetal node manage <nodo> --wait 60`
   - `baremetal node set <nodo> --no-automated-clean`
   - `baremetal node provide <nodo> --wait 120`
4. Antes de `baremetal node deploy <nodo> --config-drive <json>`, configurar siempre `--instance-info` (`image_source`, `image_os_hash_algo=sha256`, `image_os_hash_value`, `image_disk_format=qcow2`, `root_gb=20`).
   - Nota: `baremetal node undeploy` borra `instance_info`; siempre re-aplicarlo antes de re-desplegar.

## Diagnóstico rápido
- **`[Errno 28] No space left on device` en IPA:** el equipo destino tiene menos de 4096 MB de RAM (IPA descomprime `qcow2` en RAM).
- **`Access denied` / Secure Boot violation en UEFI:** desactivar `Secure Boot` en BIOS/UEFI antes de arrancar `iPXE`/`IPA`.
- **Dell OptiPlex 3020M pierde cambios de BIOS tras corte eléctrico:** revisar pila CMOS `CR2032` (y confirmar `Apply` antes de `Exit`).
- **Dell 3020M deja de arrancar disco anterior al cambiar de Legacy a UEFI:** comportamiento esperado porque el disco previo no tiene partición EFI; requiere reinstalación UEFI por PXE (`F12` → `UEFI PXE IPv4`).

## Preparación de PC semilla física (`TARGET=prod`)
- Referencia paso a paso: `docs/instalacion-pc-semilla.md`.
- Usar siempre el inventario de producción (`TARGET=prod`, valor por defecto) con PC semilla y hardware físico.
- Configurar IP estática en `pxe_iface` **sin gateway por defecto** (el gateway queda en la NIC de gestión `mgmt_ip`).
- Prerrequisitos obligatorios antes de `make`: `sudo NOPASSWD`, huella SSH en `~/.ssh/known_hosts` (`StrictHostKeyChecking=yes`), `/etc/timezone` + `/etc/hosts` limpio para RabbitMQ/Kolla.
- En firewall `nftables` con `policy drop`, permitir `iifname "<PXE_IFACE>" udp dport { 67, 68, 69 } accept` (filtrar solo por IP origen bloquea `DHCPDISCOVER` `0.0.0.0 -> 255.255.255.255`).
- Para Kolla en Debian 13 con `--skip-bootstrap`, preinstalar Docker Engine + `python3-docker` + `python3-dbus`.
