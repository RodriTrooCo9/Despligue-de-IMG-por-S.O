# Instalación de .S.O. por (PXE / OpenStack Ironic / Netboot)

Repositorio dedicado al **aprovisionamiento masivo y desatendido de sistemas operativos por red** (PXE/iPXE + `cloud-init` / Preseed) en **hardware físico bare-metal** (servidores y PCs) desde un único inventario centralizado en `inventory/nodes.csv`.

[![CI](https://github.com/RodriTrooCo9/Despligue-de-IMG-por-S.O/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/RodriTrooCo9/Despligue-de-IMG-por-S.O/actions/workflows/ci.yml)

Consulta el [registro de versiones](CHANGELOG.md) y la [guía de pruebas y publicación](CONTRIBUTING.md).

## 1. Variantes de Despliegue

| Variante | Tecnología principal | RAM mínima en destino | Cuándo usarla | Comandos base |
| :--- | :--- | :--- | :--- | :--- |
| **1. OpenStack Ironic Standalone** *(estilo Bifrost)* | `dnsmasq` + `iPXE` + `Nginx :8089` + Ironic en Podman (`:6385`) + `IPA` + `cloud-init` | **4 GB** *(IPA descomprime `qcow2` en RAM)* | Estampado paralelo rápido (~3 min) de una imagen de disco `qcow2` en lotes de equipos. | `make deploy-all` (`pxe`, `ironic`, `deploy-os`) |
| **2. Debian 13 Netboot + Preseed** *(ligero)* | `dnsmasq-base` + `iPXE` + `server.py` (`:8088`) + `preseed.cfg` | **< 4 GB** *(< 50 MB en controlador)* | Equipos con poca RAM o despliegues nativos de Debian sin contenedores ni OpenStack. | `make netboot` |
| **3. OpenStack Kolla** *(Glance + Ironic)* | Kolla-Ansible (`Keystone` + `Glance` + `Ironic` + `MariaDB` + `RabbitMQ`) + `cloud-init` | **4 GB** | Despliegues **multi-imagen** (ej. Debian y Ubuntu en el mismo lote) con catálogo Glance y autenticación Keystone. | `make kolla-all` |

> **Servidores Dell con iDRAC Enterprise:** la [Guía 4](docs/GUIA_SERVIDORES_DELL_IDRAC.md) es la variante *Zero-Touch* de la **Opción 3 (Kolla)** usando Redfish/iDRAC para gestionar encendido, BIOS y arranque PXE sin intervención física.

---

## 2. Clonar el Proyecto

Clona la rama `main` en tu estación de control:

```bash
git clone -b main https://github.com/RodriTrooCo9/Despligue-de-IMG-por-S.O.git despliegue-so-cloud-init
cd despliegue-so-cloud-init
```

**Requisitos mínimos en la estación de control:** `git`, `python3`, `ansible-playbook` (`ansible-core`), `make`, `ssh` / `ssh-copy-id` y `openssl` (para generar hashes SHA-512 de contraseñas).

---

## 3. Configuración Previa de BIOS / UEFI

Antes de arrancar los equipos destino por red, configura el firmware **una sola vez** por equipo con los siguientes **18 parámetros**:

| Acción | Parámetro (y nombres equivalentes) | Valor exacto | Por qué |
| :--- | :--- | :--- | :--- |
| **FIJAR** | Modo de arranque (`Boot Mode`, `Boot List Option`) | `UEFI` | Habilita arranque UEFI moderno (`snponly.efi` / `ipxe.efi`) y particionado GPT. |
| **FIJAR** | Orden de arranque (`Boot Sequence`, `Boot Order`) | Disco local (`SSD/NVMe`) 1.º; `NIC PXE IPv4` habilitada para `F12` | Evita un bucle de reinstalación por red cuando el equipo reinicia al terminar. |
| **ACTIVAR** | Pila de red UEFI (`UEFI Network Stack`, `Network Stack`) | `Enabled` | Activa el soporte PXE/HTTP dentro del firmware UEFI. |
| **ACTIVAR** | Tarjeta de red integrada (`Integrated NIC`, `Onboard LAN`) | `Enabled w/PXE` | Habilita la interfaz Ethernet con capacidad de arranque por red. |
| **ACTIVAR** | Arranque PXE IPv4 (`PXE Boot IPv4`, `IPv4 PXE Support`) | `Enabled` | Permite recibir IP y binario iPXE por DHCP/TFTP/HTTP en IPv4. |
| **FIJAR** | Modo de disco (`SATA Operation`, `Storage Mode`) | `AHCI` *(nunca `RAID On`)* | Permite que IPA y el kernel de Debian detecten el disco (`/dev/sda` o `/dev/nvme0n1`). |
| **ACTIVAR** | Encendido por red (`Wake on LAN`, `LAN Wake`) | `LAN Only` *(o `LAN with PXE Boot`)* | Permite encender equipos a distancia mediante *Magic Packet*. |
| **FIJAR** | Recuperación eléctrica (`AC Recovery`, `Restore on AC Power Loss`) | `Power On` (servidores) / `Last State` o `Power Off` (PCs) | Recupera servidores automáticamente tras cortes eléctricos sin encender PCs de escritorio por accidente. |
| **FIJAR** | Arranque rápido (`Fastboot`, `Fast Boot`) | `Thorough` *(o `Disabled`)* | Evita que el POST omita la inicialización de la NIC o bloquee los menús `F2`/`F12`. |
| **FIJAR** | Fecha y hora (`System Date/Time`, `RTC`) | Hora actual *(preferible UTC)* | Previene errores TLS/HTTPS al descargar imágenes y paquetes de repositorios. |
| **ACTIVAR** | Virtualización (`Intel VT-x`, `AMD-V`, `SVM Mode`) | `Enabled` | Necesario si los equipos alojarán KVM/QEMU o máquinas virtuales tras el despliegue. |
| **DESACTIVAR** | Arranque seguro (`Secure Boot`, `Secure Boot Enable`) | `Disabled` | `iPXE` y el ramdisk IPA no están firmados por Microsoft; activo falla con `Access denied`. |
| **DESACTIVAR** | Compatibilidad Legacy (`CSM`, `Legacy Option ROMs`) | `Disabled` | Mantiene arranque UEFI limpio sin conflictos con cargadores MBR/BIOS. |
| **DESACTIVAR** | Arranque PXE IPv6 (`PXE Boot IPv6`, `IPv6 PXE Support`) | `Disabled` | Evita esperas de 30–60 s buscando DHCPv6 antes de intentar IPv4. |
| **DESACTIVAR** | Intel VMD (`Intel VMD Controller`, `VMD`) | `Disabled` | Evita que los discos NVMe queden ocultos para IPA o el instalador Debian. |
| **DESACTIVAR** | Sueño profundo (`Deep Sleep Control`, `ErP Ready`) | `Disabled` | Mantiene energía en la NIC cuando el equipo está apagado (requerido por Wake on LAN). |
| **DESACTIVAR** | Errores de teclado (`Keyboard Errors`, `Halt On`) | `Disabled` *(o `No Errors`)* | Permite arrancar equipos *headless* (sin teclado/monitor) sin pausar el POST. |
| **DESACTIVAR** | Contraseña de BIOS (`BIOS Password`, `Admin/System Password`) | `Disabled` *(vacía durante aprovisionamiento)* | Evita bloqueos interactivos en reinicios desatendidos y mantenimiento. |

> **Nota para Dell OptiPlex 3020M antiguas:** en modelos antiguos donde la BIOS oculta la NIC en modo UEFI puro, habilita `Legacy Option ROMs` o define `boot_mode: bios` en `inventory/nodes.csv`. Si el equipo pierde la configuración al desconectar la corriente, reemplaza la pila CMOS **`CR2032`**.

### Capturas reales de configuración en BIOS (Dell OptiPlex)

1. **`General > Boot Sequence`** — `Boot List Option: UEFI`, `UEFI: IP4` habilitado e `IP6` desmarcado (deja el disco local primero una vez instalado para evitar bucles):

   ![BIOS: General > Boot Sequence (UEFI e IPv4 PXE)](docs/img/bios/bios-01-boot-sequence.jpg)

2. **`General > Advanced Boot Options`** — `Enable Legacy Option ROMs` desmarcado (`Disabled`):

   ![BIOS: General > Advanced Boot Options (Legacy Option ROMs Disabled)](docs/img/bios/bios-02-advanced-boot-legacy.jpg)

3. **`System Configuration > Integrated NIC`** — `Enable UEFI Network Stack` activado y `Enabled w/PXE` seleccionado:

   ![BIOS: System Configuration > Integrated NIC (UEFI Network Stack + Enabled w/PXE)](docs/img/bios/bios-03-integrated-nic.jpg)

4. **`Secure Boot > Secure Boot Enable`** — `Disabled` (obligatorio para que `iPXE` e `IPA` arranquen sin error `Access denied`):

   ![BIOS: Secure Boot > Secure Boot Enable (Disabled)](docs/img/bios/bios-04-secure-boot.jpg)

5. **`Power Management > AC Recovery`** — `Power On` (para servidores o equipos que deben encender tras un corte eléctrico):

   ![BIOS: Power Management > AC Recovery (Power On)](docs/img/bios/bios-05-ac-recovery.jpg)

6. **`Power Management > Deep Sleep Control`** — `Disabled` (mantiene alimentación en la tarjeta de red cuando el equipo está apagado):

   ![BIOS: Power Management > Deep Sleep Control (Disabled)](docs/img/bios/bios-06-deep-sleep.jpg)

7. **`Power Management > Wake on LAN/WLAN`** — `LAN with PXE Boot` (o `LAN Only`):

   ![BIOS: Power Management > Wake on LAN/WLAN (LAN with PXE Boot)](docs/img/bios/bios-07-wake-on-lan.jpg)

8. **`POST Behavior > Keyboard Errors`** — `Enable Keyboard Error Detection` desmarcado (`Disabled`, permite arrancar sin teclado conectado):

   ![BIOS: POST Behavior > Keyboard Errors (Disabled)](docs/img/bios/bios-08-keyboard-errors.jpg)

9. **`Virtualization Support > Virtualization`** — `Enable Intel Virtualization Technology` activado:

   ![BIOS: Virtualization Support > Virtualization (Enabled)](docs/img/bios/bios-09-virtualization.jpg)

10. **`General > System Information`** — Dónde consultar el disco (`SATA-0`) y la dirección MAC de fábrica (`LOM MAC Address`) para llenar `inventory/nodes.csv`:

    ![BIOS: General > System Information (SATA-0 y LOM MAC Address)](docs/img/bios/bios-10-system-info-mac.jpg)

---

## 4. Inicialización Previa (Antes de Ejecutar)

> **¿Partes desde una PC física nueva?** Sigue primero la [Guía de instalación de la PC semilla (Debian 13 con IP estática)](docs/instalacion-pc-semilla.md) antes de ejecutar cualquiera de las guías de despliegue.

Prepara estos archivos y accesos antes de lanzar cualquier playbook:

1. **Inventario CSV real:**
   ```bash
   cp inventory/nodes.example.csv inventory/nodes.csv
   ```
2. **Variables de entorno locales (opcional):**
   Útil como respaldo (*fallback*) de contraseña por defecto y para scripts auxiliares (`cloud-init/scripts/generate_configdrive.sh`):
   ```bash
   cp inventory/env.example .env
   ```
3. **Llave SSH y privilegios `sudo` en la PC semilla (controlador PXE):**
   Genera `~/.ssh/id_ed25519` si no existe y cópiala al controlador:
   ```bash
   ./scripts/bootstrap/setup_keys.sh <usuario>@<IP_CONTROLADOR>
   # Alternativa estándar: ssh-copy-id -i ~/.ssh/id_ed25519.pub <usuario>@<IP_CONTROLADOR>
   ```
   Verifica que el usuario en la PC semilla tenga `sudo` sin contraseña (`NOPASSWD: ALL`) para que Ansible ejecute sin prompts.
4. **Variables globales del entorno (`prod`):**
   Revisa y ajusta `inventory/prod/group_vars/all/vars.yml`, en especial:
   - `pxe_iface`: interfaz de red conectada a la subred PXE aislada (verificar con `ip -br a` en el controlador).
   - `pxe_ip` y `pxe_mgmt_ip`: IP del controlador en la red PXE y su IP de gestión SSH.
   - `pxe_allowed_mac_prefix`: filtro MAC de **exactamente 6 octetos** (ej. `aa:bb:cc:*:*:*` según el OUI de tu hardware físico, o `*:*:*:*:*:*` si hay fabricantes mixtos).
   - `provisioning_domain`: dominio base de los equipos instalados (ej. `baremetal.local`).
   - `target_ssh_pwauth` y `target_user_password_hash`: política de autenticación por contraseña en SSH y hash de respaldo (`openssl passwd -6`).
5. **Solo para Opción 3 (OpenStack Kolla):**
   Crea el entorno virtual `.venv-kolla` (siguiendo [Guía 3: OpenStack Kolla](docs/GUIA_OPENSTACK_KOLLA.md)), copia la plantilla completa de contraseñas de `kolla-ansible` y genera los secretos:
   ```bash
   python3 -m venv .venv-kolla
   source .venv-kolla/bin/activate
   pip install -U pip kolla-ansible
   cp .venv-kolla/share/kolla-ansible/etc_examples/kolla/passwords.yml openstack/secrets/passwords.yml
   kolla-genpwd -p openstack/secrets/passwords.yml
   ```
   > **Nota:** No necesitas crear `admin-openrc.sh` manualmente; se genera automáticamente en `openstack/secrets/runtime/admin-openrc.sh` durante `make kolla-deploy` (ver detalles en [docs/GUIA_OPENSTACK_KOLLA.md](docs/GUIA_OPENSTACK_KOLLA.md)).

---

## 5. Cómo Editar `inventory/nodes.csv` y Sincronizarlo

`inventory/nodes.csv` es la **única fuente de verdad** para los nodos. Está ignorado en `.gitignore` para proteger contraseñas y datos de red locales, y es totalmente compatible con **Excel y LibreOffice Calc** (UTF-8 con o sin BOM, saltos de línea CRLF o LF, delimitado por comas `,`).

![Vista en Excel de inventory/nodes.csv señalando con flechas rojas qué cambiar](docs/img/readme/inventario-excel-que-cambiar.png)

| # | Columna | Requerida | Descripción y valores aceptados |
| :-: | :--- | :---: | :--- |
| 1 | `id` | Sí | Identificador único del nodo en Ansible (ej. `node-01`, `node-03`). |
| 2 | `mac` | Sí | Dirección MAC de 6 octetos (`aa:bb:cc:dd:ee:ff` o con guiones). |
| 3 | `hostname` | Sí | Nombre de host del equipo en SO, DNS e Ironic. |
| 4 | `ip` | En controlador | IPv4 fija (ej. `192.168.73.11`). En `pxe_target` puede dejarse **vacía** o escribir `dhcp` para asignación automática. |
| 5 | `role` | Sí | `pxe_controller` (controlador semilla, excluido del deploy) o `pxe_target` (equipo destino). |
| 6 | `ram_gb` | No | RAM en GB (default: `4`; mínimo `4` en `pxe_target` para Ironic). |
| 7 | `disk_gb` | No | Capacidad del disco en GB (default: `30`; mínimo `28` para Ironic). |
| 8 | `bmc_ip` | No | IPv4 de BMC / iDRAC / IPMI si el servidor cuenta con gestión fuera de banda. |
| 9 | `cpus` | No | Número de CPUs/vCPUs (default: `2`). |
| 10 | `boot_mode` | No | `uefi` (default, recomendado) o `bios`. |
| 11 | `root_device` | Ironic | Disco raíz físico (ej. `/dev/sda`, `/dev/nvme0n1`, `serial=...` o `wwn=...`; comprueba la inspección antes del deploy). |
| 12 | `user` | No | Usuario SSH del nodo (si se omite, usa `pxe_ssh_user` / `target_ssh_user` de `vars.yml`). |
| 13 | `mgmt_ip` | No | IPv4 de gestión del `pxe_controller` (si se omite, usa la columna `ip`). |
| 14 | `password` | No | Contraseña única por nodo (texto plano o hash `$6$`/`$y$`). Se convierte automáticamente a **hash SHA-512 (`$6$...`)** en `generated.yml`. Si queda vacía, usa el fallback de `.env` o `vars.yml`. |
| 15 | `image` | No | Nombre lógico de imagen en Glance para **Opción 3 (Kolla)** (ej. `debian-13-amd64`). Si queda vacía, usa `default_os_image`. |
| 16 | `driver` | No | Driver Ironic: `manual-management` (default en PCs), `redfish`, `idrac` o `ipmi`. |
| 17 | `bmc_system_id` | No | Ruta o ID Redfish del servidor (ej. `System.Embedded.1`). Vacío en PCs normales. |

**Validar y sincronizar el inventario tras cada edición:**

```bash
make check-csv                       # Valida formato, MACs, IPs, RAM/disco y reglas sin sobrescribir archivos
make sync-inventory                  # Genera inventory/prod/generated.yml desde inventory/nodes.csv
source .venv-kolla/bin/activate && make kolla-sync  # Solo Opción 3: genera inventario, globals.yml y nodes.json de Kolla
```

> **Importante (Opción 3 Kolla):** Activa siempre `.venv-kolla` antes de ejecutar `make kolla-sync`; si no encuentra `kolla-ansible` en el `PATH`, el script cae en modo `OFFLINE_PREVIEW` en lugar de generar la configuración de despliegue real.

---

**Antes de desplegar**, revisa los [controles del lote y pruebas sin equipos](legacyDocs/CONTROLES_DE_INSTALACION.md). Usa `PILOT` para limitar el lote.

## 6. Dónde Cambiar las Imágenes de Sistema Operativo (por Método)

### Opción 1 — OpenStack Ironic Standalone
Edita `inventory/prod/group_vars/all/vars.yml`:
- Imagen de SO: `ironic_image_sha512`, `ironic_image_name`, `ironic_image_download_url`, `ironic_image_disk_format`, `ironic_image_root_gb`.
- Ramdisk de despliegue IPA: `ipa_kernel_url`, `ipa_initramfs_url`, `ipa_kernel_sha256` e `ipa_initramfs_sha256`.

### Opción 2 — Debian Netboot + Preseed
- Mirror y ruta de artefactos en `ansible/roles/debian_netboot/defaults/main.yml`: `debian_netboot_mirror` (default `deb.debian.org`) y `debian_netboot_artifacts`.
- Rama/release de Debian en `ansible/roles/debian_netboot/templates/preseed.cfg.j2`: directiva `d-i mirror/suite string trixie`.
- Kernel e initrd del instalador (`linux` + `initrd.gz`) e iPXE embebido: preparar y verificar con `network/ipxe/debian-netboot/prepare-artifacts.sh` (y su manifiesto `network/ipxe/debian-netboot/debian13.sha256`).

### Opción 3 — OpenStack Kolla (Glance + Ironic)
Declara el catálogo de imágenes en `openstack/images.yml` (`ipa_kernel`, `ipa_initramfs`, `default_os_image` y el mapa `os_images`) y asigna la imagen deseada por equipo en la **columna 15 (`image`)** de `inventory/nodes.csv`:

```yaml
# Extracto de openstack/images.yml
default_os_image: "debian-13-amd64"
os_images:
  debian-13-amd64:
    url: "https://cloud.debian.org/images/cloud/trixie/20261217-2695/debian-13-generic-amd64-20261217-2695.qcow2"
    checksum: "sha512:9f1a8c1fbca490070086a4c815400a9e6da6815aabe14cc855f295177feb51b4d24eb88beeafcd8979231f7b0571b03cea264aa4a1c4eb8e18fcbcf8fb953c96"
    disk_format: "qcow2"
    container_format: "bare"
    root_gb: 20
    filename: "debian-13-generic-amd64.qcow2"
  ubuntu-24.04-amd64:
    url: "https://cloud-images.ubuntu.com/releases/noble/release-20261213/ubuntu-24.04-server-cloudimg-amd64.img"
    checksum: "sha256:ce8aacfc51dca2628edf87901336f21d0443bb9961d8523e727f33d76c2c77e2"
    disk_format: "qcow2"
    container_format: "bare"
    root_gb: 20
    filename: "ubuntu-24.04-server-cloudimg-amd64.img"
```

```csv
# Extracto de inventory/nodes.csv (despliegue mixto Debian + Ubuntu)
node-01,aa:bb:cc:11:22:01,node-01,192.168.73.11,pxe_target,4,30,,2,uefi,,,,,debian-13-amd64
node-02,aa:bb:cc:11:22:02,node-02,192.168.73.12,pxe_target,4,30,,2,uefi,,,,,ubuntu-24.04-amd64
```

### Imágenes oficiales de 5 sistemas operativos compatibles con Kolla y Bifrost/Ironic

Todas estas imágenes cloud oficiales incluyen soporte `cloud-init` y formato `qcow2`, compatibles tanto con **Opción 1 (Ironic Standalone / Bifrost)** como con **Opción 3 (OpenStack Kolla / Glance)**:

| Sistema Operativo | Imagen oficial recomendada (`x86_64`) | Formato | Archivo oficial de checksums |
| :--- | :--- | :---: | :--- |
| **Debian 13 (Trixie)** | [`debian-13-generic-amd64.qcow2`](https://cloud.debian.org/images/cloud/trixie/latest/debian-13-generic-amd64.qcow2) ([directorio](https://cloud.debian.org/images/cloud/trixie/latest/)) | `qcow2` | [`SHA512SUMS`](https://cloud.debian.org/images/cloud/trixie/latest/SHA512SUMS) |
| **Ubuntu 24.04 LTS (Noble)** | [`noble-server-cloudimg-amd64.img`](https://cloud-images.ubuntu.com/noble/current/noble-server-cloudimg-amd64.img) ([directorio](https://cloud-images.ubuntu.com/noble/current/)) | `qcow2` | [`SHA256SUMS`](https://cloud-images.ubuntu.com/noble/current/SHA256SUMS) |
| **Fedora Cloud** | `Fedora-Cloud-Base-Generic-<ver>.x86_64.qcow2` ([descarga oficial](https://alt.fedoraproject.org/cloud/) · [repositorio](https://download.fedoraproject.org/pub/fedora/linux/releases/)) | `qcow2` | `*-CHECKSUM` *(en el mismo directorio `Cloud/x86_64/images/`)* |
| **Kali Linux Cloud** | `kali-linux-<ver>-cloud-genericcloud-amd64.tar.xz` ([directorio oficial](https://kali.download/cloud-images/current/) · [página](https://www.kali.org/get-kali/)) *(extraer `.qcow2` antes de subir)* | `qcow2` *(en `.tar.xz`)* | [`SHA256SUMS`](https://kali.download/cloud-images/current/SHA256SUMS) |
| **CachyOS (Server Edition)** | `cachyos-server-x86-64.qcow2` *(o `x86-64-v3` en CPUs modernos)* ([releases oficiales](https://github.com/CachyOS/Server-Edition/releases)) | `qcow2` | `SHA256SUMS` *(en cada release de GitHub)* |

> **Recomendación para producción:** fija siempre una URL versionada con fecha/release y su hash en `openstack/images.yml` (o `ironic_image_sha512` en `vars.yml`) usando el archivo oficial de checksums correspondiente. En Debian sobre hardware físico usa la variante `generic` (incluye controladores bare-metal); en Kali extrae primero el `.qcow2` del `.tar.xz`; en CachyOS usa `x86-64` si tu CPU no soporta `x86-64-v3`.

---

## 7. Guías de Ejecución

Elige el método que vas a ejecutar y sigue su guía paso a paso:

1. [Guía 1: OpenStack Ironic Standalone (estilo Bifrost)](docs/GUIA_IRONIC_STANDALONE.md)
2. [Guía 2: Debian 13 Netboot + Preseed](docs/GUIA_DEBIAN_NETBOOT.md)
3. [Guía 3: OpenStack Kolla (Glance + Ironic)](docs/GUIA_OPENSTACK_KOLLA.md)
4. [Guía 4: Servidores Físicos Dell con iDRAC Enterprise (Redfish + BIOS Desatendida)](docs/GUIA_SERVIDORES_DELL_IDRAC.md)

### Documentación técnica de referencia

- [Arquitectura Comparativa: Glance, Ironic, Bifrost y Netboot](legacyDocs/ARQUITECTURA_IRONIC_BIFROST_PXE.md)
- [Flujo Detallado de Arranque PXE / iPXE](legacyDocs/ARRANQUE_PXE_DETALLADO.md)
- [Guía de Referencia de Instalación Masiva de SO](legacyDocs/GUIA_INSTALACION_MASIVA_SO.md)
- [Referencia de OpenStack Kolla](openstack/README.md)
