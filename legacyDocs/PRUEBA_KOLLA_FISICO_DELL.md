# Prueba de Kolla-Ansible e Ironic en Hardware Físico Dell

19 de diciembre de 2026. Validación en producción sobre PCs físicas Dell OptiPlex sin gestión fuera de banda (`manual-management`, sin iDRAC), conectadas a un switch físico dedicado para aprovisionamiento PXE aislado.

## Controladora (`node-03`)

1. **Hardware y sistema base:** Debian 13 (trixie), 4 CPU, 15 GiB de RAM y SSD local con Docker preinstalado (`--skip-bootstrap`).
2. **Despliegue limpio de OpenStack Kolla:** Kolla-Ansible 20.0.0, OpenStack 2025.1 (Epoxy) con perfil `minimal`. El despliegue concluyó con `ok=163` y `failed=0`, dejando **16/16 contenedores `Up`** (`ironic_dnsmasq` escuchando en `enp2s0`, `ironic_http`, `ironic_api`, `ironic_conductor`, `glance_api`, `keystone`, `mariadb`, `rabbitmq`).
3. **Glance:** Las 3 imágenes del catálogo (`ipa-kernel`, `ipa-initramfs` y `debian-13-amd64`) quedaron en estado `active` tras verificación de sumas criptográficas.

## Correcciones de producción verificadas en vivo

- **Firewall `nftables` con `policy drop` en la controladora:** se verificó que permitir únicamente tráfico originado en la subred PXE descarta `DHCPDISCOVER` (`0.0.0.0:68` → `255.255.255.255:67`). Se añadió y persistió en `/etc/nftables.conf` la regla `iifname "<PXE_IFACE>" udp dport { 67, 68, 69 } accept` (validada con `nft -c -f /etc/nftables.conf`), desbloqueando el flujo DHCP/TFTP en la interfaz PXE.
- **Dependencias APT en Debian 13 (`--skip-bootstrap`):** se instalaron `python3-docker` y `python3-dbus` en la controladora antes de `kolla-ansible prechecks` y `deploy`.
- **Inspección in-band IPA en Ironic:** se habilitó en `openstack/config/ironic.conf` (`enabled_inspect_interfaces = agent,no-inspect`, `default_inspect_interface = agent`, `[inventory] data_backend = database`).
- **Overrides locales portables:** se utilizó `inventory/prod/group_vars/all/local.yml` (ignorado por Git) para los parámetros locales de red y `ironic_extra_packages: []` en destinos sin salida a Internet, manteniendo los archivos versionados sin datos específicos del entorno.

## Piloto físico 1 (`node-01`) — Arranque PXE remoto vía `efibootmgr`

- **Hardware:** Dell OptiPlex (Intel Core i5-4590T, 4 cores, 8192 MiB RAM, SSD SATA de 128 GB), firmware **UEFI sin Secure Boot**, driver `manual-management` (`deploy_interface=direct`, `boot_interface=ipxe`, `inspect_interface=agent`, `power_interface=fake`).

### 1. Inspección IPA remota (sin `F12`)

1. Al contar con Linux/SSH previo y entrada UEFI PXE IPv4 en NVRAM, el arranque PXE puntual se disparó de forma remota con `sudo efibootmgr -n <BootPXE> && sudo reboot` (conservando el SSD local como primera opción de arranque).
2. `ironic_dnsmasq` asignó IP temporal del rango DHCP e `ironic_http` sirvió `inspector.ipxe`, kernel y ramdisk de IPA con `HTTP 200`.
3. IPA reportó el inventario físico a `continue_inspection` y guardó los datos en MariaDB (`inspect wait` → `inspecting` → `manageable`) en **95 segundos**, sin modificar el disco.
4. `openstack baremetal node inventory save` devolvió un único SSD de 128 GB con coincidencia exacta 1:1 frente al `root_device` (`serial=...`) configurado en `inventory/nodes.csv`. El nodo pasó a `available` (`--no-automated-clean` + `provide`).

### 2. Despliegue real de Debian 13 (`PILOT=node-01`)

1. `scripts/kolla/deploy_os.sh` (`TARGET=prod PILOT=node-01`) superó la guardia de producción (`fleet.py --kolla`: verificación de MAC única, `root_device` por `serial=...` y coincidencia única en inventario IPA), generó el `config-drive` temporal y dejó `node-01` en `wait call-back`.
2. Se disparó el arranque PXE remoto con `sudo efibootmgr -n <BootPXE> && sudo reboot`.
3. `ironic_http` registró `HTTP 200` en todas las etapas del despliegue:
   - `GET /inspector.ipxe` y configuración por MAC en `/pxelinux.cfg/<MAC>`
   - `deploy_kernel` (~15.07 MB) y `deploy_ramdisk` (~653.15 MB)
   - Imagen `debian-13-amd64` (**3.00 GiB descargados y escritos al SSD en ~27.8 segundos**)
4. `ironic_conductor` confirmó `Image successfully written`, `Local boot successfully configured`, almacenamiento de logs del ramdisk y ejecución de `tear_down_agent` (apagado limpio por software).
5. El nodo alcanzó **`provision_state = active`** con `last_error = None` en **244 segundos (4m 04s)** desde el reinicio.

## Piloto físico 2 (`node-08`) — Arranque remoto vía `kexec` directo a IPA

- **Hardware:** Dell OptiPlex (Intel Core i5-4590T, 4 cores, 8192 MiB RAM, SSD SATA de 128 GB), firmware **UEFI sin Secure Boot** (`lockdown: [none]`), sin entrada UEFI PXE en NVRAM (`efibootmgr`), driver `manual-management`.
- **Herramienta en destino:** `kexec-tools` instalado vía APT sobre el Linux previo.

### 1. Inspección IPA vía `kexec` (sin `F12` ni BIOS)

1. Con `node-08` en `inspect wait`, se descargaron `deploy_kernel` (~15.07 MB) y `deploy_ramdisk` (~653.15 MB) desde `ironic_http` (`:8089`) y se cargó el kernel con los parámetros de inspección de Ironic mediante `kexec -l ... && kexec -e`.
2. Transición `inspect wait` → **`manageable`** completada en **63 segundos** (`last_error = None`).
3. `openstack baremetal node inventory save` devolvió un único SSD de 128 GB con coincidencia exacta 1:1 frente al `root_device` (`serial=...`) del inventario.

### 2. Despliegue real de Debian 13 vía `kexec` (`PILOT=node-08`)

1. Se envió el comando `standby.run_image` a la API local de IPA (`:9999`) para reiniciar limpiamente `node-08` hacia su Linux previo con `kexec-tools`.
2. En Ironic, `node-08` pasó a `available`, superó `fleet.py --kolla` (`TARGET=prod PILOT=node-08`) y quedó en `wait call-back` con `debian-13-amd64` y `config-drive`.
3. Se descargaron el kernel y ramdisk de despliegue desde `ironic_http` y se ejecutó `kexec` directo con los parámetros de despliegue (`ipa-api-url`).
4. `ironic_http` sirvió la imagen `debian-13-amd64` (`HTTP 200`, **3.00 GiB descargados y escritos al SSD en ~27.4 segundos**).
5. El nodo alcanzó **`provision_state = active`** con `last_error = None` en **113 segundos (1m 53s)** y ejecutó apagado limpio mediante `tear_down_agent`.

## Estado y verificación en frío

Tras finalizar `tear_down_agent`, IPA apagó limpiamente tanto `node-01` como `node-08`; al emplear `manual-management` (`power_interface=fake`, sin iDRAC/IPMI), el encendido posterior es manual. Queda lista/pendiente la **verificación en frío** tras encender `node-01` y `node-08` normalmente (**sin presionar `F12`**) para confirmar el arranque directo desde el SSD local, `cloud-init`, UEFI, persistencia de red y `make verify-os TARGET=prod VERIFY_MODE=kolla` antes de ampliar al resto del lote (`node-02`, `node-04`..`node-07`).
