# Instalación de OpenStack Kolla (Glance + Ironic)

Despliega sistemas operativos de forma masiva y multi-imagen sobre PCs físicas Dell sin gestión fuera de banda (`manual-management`) usando OpenStack Kolla (`Keystone`, `Glance` e `Ironic`) desde tu PC semilla.

**Tiempo aproximado:** 30–45 min · **Sistema:** Linux (PC semilla con Debian 13, estación de control Linux y PCs físicas Dell sin iDRAC)

## Requisitos

- [ ] Haber completado la preparación base del [README principal](../README.md): `inventory/nodes.csv` lleno (con la columna opcional `image` para despliegues multi-imagen), catálogo `openstack/images.yml` y `inventory/prod/group_vars/all/vars.yml` configurado con tu red aislada y `pxe_iface`.
- [ ] Tener la **PC semilla (`pxe-controller`)** lista siguiendo la [guía de instalación de la PC semilla](instalacion-pc-semilla.md): **>= 6 GB de RAM**, **>= 20 GB libres**, siempre **prendida**, con `sudo` sin contraseña y sin servicios de Ironic Standalone ni Debian Netboot en los puertos `67/69`.
- [ ] Mantener las **PCs físicas destino (`node-01`..`node-08`) apagadas** hasta la fase de inspección o despliegue, conectadas al switch de la red PXE aislada y cada una con **>= 4 GB de RAM** (el agente IPA descomprime la imagen `qcow2` en memoria) y **>= 28 GB de disco**.
- [ ] Revisar los [controles de instalación](../legacyDocs/CONTROLES_DE_INSTALACION.md) y usar siempre el **mismo entorno virtual (`.venv-kolla`)**, `TARGET=prod`, archivo CSV y `PILOT` en todas las fases.
- [ ] *(Solo servidores con gestión remota)* Si tus equipos son servidores Dell con iDRAC Enterprise / Redfish, sigue en su lugar la [Guía 4: Servidores Físicos Dell con iDRAC](GUIA_SERVIDORES_DELL_IDRAC.md).

## Pasos

### 1. Configura la BIOS/UEFI en las PCs físicas Dell

Configura el firmware **una sola vez** por equipo presionando **F2** al encender antes de conectarlo al aprovisionamiento. El listado completo de 18 parámetros está en el [README principal](../README.md#3-configuración-previa-de-bios--uefi); verifica obligatoriamente estos 8 ajustes críticos:

| Parámetro en BIOS Dell | Valor obligatorio | Motivo operativo |
| :--- | :--- | :--- |
| `Boot List Option` / `Boot Mode` | **`UEFI`** | Arranque UEFI moderno (`snponly.efi` / `iPXE`) y tabla de particiones GPT. |
| `Boot Sequence` | **Disco local (`SSD/NVMe`) 1.º** | Evita bucles de reinstalación tras el reinicio; PXE se invoca solo bajo demanda con **F12**. |
| `UEFI Network Stack` + `Integrated NIC` | **`Enabled`** / **`Enabled w/PXE`** | Habilita la interfaz Ethernet con pila PXE IPv4 dentro del firmware UEFI (`PXE IPv6`: `Disabled`). |
| `SATA Operation` / `Storage Mode` | **`AHCI`** *(nunca `RAID On`)* | Permite que IPA y el kernel detecten el SSD/NVMe y lean su `SERIAL`/`WWN`. Desactiva también `Intel VMD` si existe. |
| `Secure Boot` | **`Disabled`** | `iPXE` y el ramdisk IPA no están firmados por Microsoft; activo bloquea el arranque PXE con `Access denied`. |
| `Wake on LAN` + `Deep Sleep Control` | **`LAN Only`** + **`Disabled`** | Permite encender equipos por red (*Magic Packet*) si no se encienden manualmente con botón y **F12**. |
| `Fastboot` / `CSM` (`Legacy Option ROMs`) | **`Thorough`** + **`Disabled`** | Garantiza inicialización de la NIC y acceso a **F12** en UEFI puro *(solo habilita Legacy en modelos antiguos donde la BIOS oculte la NIC en UEFI)*. |
| Reloj RTC y pila CMOS **`CR2032`** | **Hora actual (UTC) y pila sana** | Si la PC pierde hora o revierte BIOS a `RAID On` / `Secure Boot Enabled` al desconectar la corriente, reemplaza la pila `CR2032` antes de desplegar. |

*(Con el driver `manual-management` no existe gestión remota de encendido: cada arranque por red se dispara encendiendo la PC y presionando **F12 > UEFI PXE IPv4**; al terminar, el equipo arranca desde su SSD local.)*

**Deberías ver:** Los ajustes guardados en cada PC destino con UEFI activo, disco local primero, modo `AHCI`, **Secure Boot** desactivado y hora UTC correcta.

### 2. Crea el entorno `.venv-kolla`, las contraseñas y el modo de red aislada

En la raíz del repositorio en tu estación de control Linux, crea el entorno virtual `.venv-kolla`, instala las dependencias de Kolla y genera el archivo completo de contraseñas a partir de la plantilla oficial de `.venv-kolla`:

```bash
python3 -m venv .venv-kolla
.venv-kolla/bin/pip install --upgrade pip
.venv-kolla/bin/pip install -r openstack/requirements-kolla.txt python-openstackclient python-ironicclient
.venv-kolla/bin/kolla-ansible install-deps
cp .venv-kolla/share/kolla-ansible/etc_examples/kolla/passwords.yml openstack/secrets/passwords.yml
chmod 600 openstack/secrets/passwords.yml
.venv-kolla/bin/kolla-genpwd -p openstack/secrets/passwords.yml
export PATH="$PWD/.venv-kolla/bin:$PATH"
```

*(En `fish`, agrega el entorno al `PATH` con `set -gx PATH "$PWD/.venv-kolla/bin" $PATH` o activa con `source .venv-kolla/bin/activate.fish`. Usa siempre la plantilla completa de `.venv-kolla` para `passwords.yml`, ya que `passwords.yml.example` solo incluye claves mínimas de ejemplo.)*

Si la red física de aprovisionamiento está aislada sin salida a Internet en las PCs destino, edita `inventory/prod/group_vars/all/vars.yml` **antes** de sincronizar el inventario y desactiva la instalación de paquetes APT extra en `cloud-init`:

```yaml
ironic_extra_packages: []
```

Con `ironic_extra_packages: []`, el `user-data` del `config-drive` omite consultas a repositorios APT en el primer arranque y usa Python y OpenSSH ya incluidos en la imagen base. *(La PC semilla solo requiere acceso a Internet o a un mirror local durante `kolla-deploy` y `kolla-images` para descargar contenedores e imágenes.)*

**Deberías ver:** El directorio `.venv-kolla` creado, `openstack/secrets/passwords.yml` con permisos `600` y claves generadas, y `ironic_extra_packages: []` guardado en `inventory/prod/group_vars/all/vars.yml`.

### 3. Verifica la PC semilla y libera los puertos DHCP/TFTP

> **Advertencia:** Este paso detiene y deshabilita los servicios de Ironic Standalone y Debian Netboot (`dnsmasq`, `nginx`, `ironic-conductor`, `debian-netboot-dhcp` y `debian-netboot-http`) en la PC semilla para liberar los puertos `67/69`, `6385` y `8089`.

Desde tu estación de control, verifica SSH, `sudo` sin contraseña, interfaz PXE y libera los puertos conflictivos en la PC semilla:

```bash
ssh <USUARIO>@<IP_SEMILLA> "ip -br a && sudo -n true && echo SUDO_OK"
ssh <USUARIO>@<IP_SEMILLA> "sudo systemctl disable --now dnsmasq nginx ironic-conductor debian-netboot-dhcp debian-netboot-http 2>/dev/null || true"
```

Comprueba además estos tres puntos en la PC semilla:

1. La interfaz conectada al switch aislado coincide exactamente con `pxe_iface` en `inventory/prod/group_vars/all/vars.yml`, y no hay otro servidor DHCP activo en ese switch.
2. **Si la PC semilla usa Debian 13 con Docker preinstalado (`--skip-bootstrap`):** instala `python3-docker` y `python3-dbus` vía APT antes de ejecutar `kolla-ansible prechecks` o `deploy`:
   ```bash
   ssh <USUARIO>@<IP_SEMILLA> "sudo apt-get update && sudo apt-get install -y python3-docker python3-dbus"
   ```
3. **Si la PC semilla tiene firewall `nftables` con `policy drop`:** permitir solo tráfico desde la subred PXE bloquea el broadcast `DHCPDISCOVER` (`0.0.0.0:68` -> `255.255.255.255:67`). Añade esta regla explícita en `input` dentro de `/etc/nftables.conf` y valida su sintaxis con `sudo nft -c -f /etc/nftables.conf` antes de recargar:
   ```nft
   iifname "<PXE_IFACE>" udp dport { 67, 68, 69 } accept
   ```

**Deberías ver:** `SUDO_OK` al final de la primera salida, la interfaz `pxe_iface` en estado `UP` con su IP estática y los puertos `67/69`, `6385` y `8089` libres.

### 4. Sincroniza el inventario y despliega OpenStack Kolla

> **Advertencia:** Mantén todas las PCs físicas destino **apagadas** durante este paso para evitar arranques prematuros por red.

Valida el CSV, genera los artefactos de Kolla y despliega el perfil por defecto (`KOLLA_PROFILE=minimal`: `Keystone` + `Glance` + `Ironic` + `MariaDB` + `RabbitMQ`):

```bash
make check-csv TARGET=prod
make sync-inventory TARGET=prod
make kolla-sync TARGET=prod
make kolla-deploy TARGET=prod
```

Si la PC semilla usa **Debian 13 con Docker preinstalado** (tras instalar `python3-docker` y `python3-dbus` en el Paso 3), reemplaza `make kolla-deploy TARGET=prod` por la invocación directa con `--skip-bootstrap` validando primero el target:

```bash
make check-kolla-target TARGET=prod && ./scripts/kolla/deploy_kolla.sh --skip-bootstrap
```

*(Control de integridad: `make kolla-sync` guarda en `openstack/generated/.sync.json` las huellas SHA-256 de las fuentes y de `multinode`, `globals.yml` y `nodes.json` con permisos `0600`. Si editas el CSV o `vars.yml`, repite `make sync-inventory TARGET=prod` y `make kolla-sync TARGET=prod`. Puedes verificar la integridad localmente con `make check-kolla-target TARGET=prod` y validar conflictos de puertos/servicios antes de desplegar con `TARGET=prod ./scripts/kolla/deploy_kolla.sh --check-only`.)*

Comprueba que todos los contenedores de Kolla queden `Up` en la PC semilla, copia las credenciales generadas por `post-deploy` desde `openstack/secrets/runtime/admin-openrc.sh` a `openstack/secrets/admin-openrc.sh` (ruta requerida por `kolla-images`, `kolla-enroll` y `kolla-deploy-os`) y cárgalas en tu sesión:

```bash
ssh <USUARIO>@<IP_SEMILLA> "sudo docker ps --format 'table {{.Names}}\t{{.Status}}'"
cp openstack/secrets/runtime/admin-openrc.sh openstack/secrets/admin-openrc.sh && chmod 600 openstack/secrets/admin-openrc.sh
source openstack/secrets/admin-openrc.sh
```

*(En `fish`, carga las variables exportadas de `admin-openrc.sh`, envuelve el comando con `bash -c 'source openstack/secrets/admin-openrc.sh && ...'` o configura `OS_CLOUD` y `KOLLA_SYSTEM_CLOUD` en `clouds.yaml`.)*

Ten en cuenta la diferencia de ámbito de credenciales en OpenStack 2025.1:

- **Glance** usa ámbito de proyecto (exportado por `admin-openrc.sh` o `OS_CLOUD`).
- **Ironic** exige ámbito de sistema (`OS_SYSTEM_SCOPE=all`, sin `OS_PROJECT_*`). Los comandos `make kolla-*` lo gestionan solos; para consultas manuales de Ironic usa siempre el helper `./scripts/kolla/system_scope.sh` (compatible con Bash y `fish`):
  ```bash
  ./scripts/kolla/system_scope.sh node list
  ```

**Deberías ver:** La sincronización completada sin errores y todos los contenedores de Kolla (`ironic_api`, `ironic_conductor`, `ironic_http`, `ironic_dnsmasq`, `glance_api`, `keystone`, `mariadb`, `rabbitmq`, etc.) en estado **`Up`** (`healthy`).

![Sincronización de Kolla y contenedores activos en la PC semilla](img/openstack-kolla/01-kolla-contenedores.png)

### 5. Sube las imágenes de IPA y sistema operativo a Glance

Descarga, verifica las sumas criptográficas y sube a Glance `ipa-kernel`, `ipa-initramfs` y las imágenes de sistema operativo declaradas en `openstack/images.yml` (que luego puedes asignar por equipo mediante la columna `image` en `inventory/nodes.csv`):

```bash
make kolla-images TARGET=prod
openstack image list
```

**Deberías ver:** `ipa-kernel`, `ipa-initramfs` y tus imágenes de sistema operativo (como `debian-13-amd64` y `ubuntu-24.04-amd64`) listadas en estado **`active`**.

![Carga y listado de imágenes activas en Glance](img/openstack-kolla/02-glance-imagenes.png)

### 6. Inspecciona el disco del equipo piloto con IPA y registra `root_device`

> **Advertencia:** En `TARGET=prod`, el preflight (`fleet.py`) **prohíbe** usar rutas como `/dev/sda` o `/dev/nvme0n1` y exige dos controles obligatorios para evitar sobrescribir el disco equivocado: `root_device` debe definir **`serial=<VALOR>`** o **`wwn=<VALOR>`** en `inventory/nodes.csv`, y el inventario de inspección IPA en Ironic debe coincidir con **exactamente un disco**. Trabaja primero con **un único equipo piloto** (ejemplo: `PILOT=node-08`).

1. *(Opcional)* Si el equipo piloto aún tiene un sistema Linux accesible por SSH, consulta `SERIAL`/`WWN` de su disco antes de apagarlo:
   ```bash
   ssh <USUARIO>@<IP_EQUIPO> "lsblk -dno NAME,SERIAL,WWN"
   ```
   Anota `serial=<SERIAL_DISCO>` o `wwn=<WWN_DISCO>` en la columna `root_device` de `node-08` en `inventory/nodes.csv`. Si no tiene SO previo, coloca temporalmente un marcador con formato válido (por ejemplo `serial=PENDIENTE`) solo para permitir el enrolamiento inicial e inspeccionar el disco real con IPA.
2. Sincroniza el inventario y enrola únicamente el piloto:
   ```bash
   make check-csv TARGET=prod
   make sync-inventory TARGET=prod
   make kolla-sync TARGET=prod
   make kolla-enroll TARGET=prod PILOT=node-08
   ```
3. Pasa el piloto a estado `manageable` y lanza la inspección de hardware con IPA (el agente temporal que lee discos, CPU, RAM y tarjetas de red):
   ```bash
   ./scripts/kolla/system_scope.sh node manage node-08
   ./scripts/kolla/system_scope.sh node inspect node-08
   ./scripts/kolla/system_scope.sh node show node-08 -c provision_state -c last_error
   ```
4. Cuando `provision_state` aparezca en **`inspect wait`**, enciende únicamente `node-08` y presiona **F12 > UEFI PXE IPv4**. IPA arrancará por red, enviará el inventario físico a Ironic y devolverá el nodo a **`manageable`**. Compruébalo con:
   ```bash
   ./scripts/kolla/system_scope.sh node list
   ```
5. Consulta los discos reales reportados por IPA:
   ```bash
   ./scripts/kolla/system_scope.sh node inventory save node-08 | python3 -c '
   import json, sys
   data = json.load(sys.stdin)
   for d in data.get("inventory", data).get("disks", []):
       print(d.get("name"), "serial=" + str(d.get("serial")), "wwn=" + str(d.get("wwn")), d.get("size"))
   '
   ```
6. Actualiza la columna `root_device` de `node-08` en `inventory/nodes.csv` con el `serial=<VALOR>` o `wwn=<VALOR>` exacto del SSD/NVMe destino, resincroniza y re-enrola el piloto para aplicar `properties.root_device` y pasarlo a **`available`**:
   ```bash
   make check-csv TARGET=prod
   make sync-inventory TARGET=prod
   make kolla-sync TARGET=prod
   make kolla-enroll TARGET=prod PILOT=node-08
   ./scripts/kolla/system_scope.sh node show node-08 -c provision_state -c properties
   ```
7. Apaga `node-08` antes de pasar al despliegue. *(Ante cualquier reemplazo físico de disco en el futuro, repite esta inspección IPA y actualiza `root_device` en el CSV.)*

**Deberías ver:** El nodo pasa por `inspect wait`, regresa a `manageable` con `last_error` vacío, `node inventory save` lista el `serial`/`wwn` real del SSD y tras re-enrolar el piloto queda en estado **`available`** con `root_device` asignado.

![Inspección IPA e inventario de discos reportado por Ironic](img/openstack-kolla/03-inspeccion-ipa.png)

### 7. Lanza el despliegue del equipo piloto (`PILOT=node-08`)

> **Advertencia:** **Nunca lances el lote completo sin validar primero un equipo piloto en frío.** El despliegue borrará y escribirá el disco configurado en `root_device`. Confirma que `node-08` esté **apagada** y en estado `available` antes de continuar.

Inicia el despliegue desde tu estación de control. El script valida el piloto con `fleet.py`, genera su `config-drive` temporal (`chmod 0700`), lo pasa a **`wait call-back`** y espera hasta 1800 segundos a que llegue a `active`:

```bash
make kolla-deploy-os TARGET=prod PILOT=node-08
```

Mientras queda en espera, abre una segunda terminal y confirma el estado del nodo en Ironic:

```bash
./scripts/kolla/system_scope.sh node list
```

**Deberías ver:** El nodo piloto listado con `Provisioning State` en **`wait call-back`**.

![Nodos en estado wait call-back esperando arranque PXE](img/openstack-kolla/04-ironic-wait-callback.png)

### 8. Enciende el equipo piloto por PXE y monitorea hasta `active`

Enciende **únicamente `node-08`** usando uno de estos métodos:

- **Manual (recomendado en el piloto):** enciende la PC y presiona **F12 > UEFI PXE IPv4**.
- **Remoto vía `efibootmgr`** *(si la PC ya corre Linux con SSH y tiene entrada UEFI PXE IPv4 en NVRAM; consulta el número con `sudo efibootmgr -v`; solo aplica al siguiente reinicio y mantiene el SSD local 1.º en `BootOrder`)*:
  ```bash
  ssh <USUARIO>@<IP_EQUIPO> "sudo efibootmgr -n <BootPXE> && sudo reboot"
  ```
- **Remoto vía `kexec` directo a IPA** *(si corre Linux con SSH pero NO tiene entrada UEFI PXE en `efibootmgr`; requiere `Secure Boot: Disabled`, kernel `lockdown: [none]` en `/sys/kernel/security/lockdown` y `kexec-tools` instalado; obtén los parámetros de kernel del archivo iPXE del nodo en `ironic_http` `:8089`, descarga `deploy_kernel` y `deploy_ramdisk` al destino y ejecuta)*:
  ```bash
  sudo kexec -l /tmp/ipa.kernel --initrd=/tmp/ipa.initramfs --append="<CMDLINE_IRONIC>"
  sudo kexec -e
  ```
  *(Si el equipo sigue en RAM en IPA `:9999` tras la inspección, puedes enviarlo de vuelta al Linux local con `POST http://<IP_IPA>:9999/v1/commands/?wait=false` y payload `{"name":"standby.run_image","params":{}}` antes de lanzar el `kexec` de despliegue.)*
- **Por red (Wake-on-LAN desde la PC semilla)** *(con `Wake on LAN: LAN Only` y `Deep Sleep Control: Disabled` en BIOS)*:
  ```bash
  ssh <USUARIO>@<IP_SEMILLA> "wakeonlan <MAC_PILOTO>"
  ```

Monitorea el progreso hasta **`active`** (~2–4 minutos):

```bash
./scripts/kolla/system_scope.sh node list
```

**Deberías ver:** El equipo obtiene IP por DHCP, carga `snponly.efi` / iPXE, descarga `deploy_kernel` y `deploy_ramdisk` de IPA, escribe la imagen en el SSD y pasa a estado **`active`**.

![Arranque UEFI PXE descargando IPA por red](img/openstack-kolla/05-arranque-pxe-ipa.png)

![Nodos en estado active tras completar el aprovisionamiento](img/openstack-kolla/06-ironic-active.png)

### 9. Comprueba el arranque en frío del piloto desde el SSD

Al pasar a **`active`** con `manual-management` (`power_interface=fake`), IPA ejecuta un apagado limpio (`tear_down_agent`) tras escribir el SSD y configurar el arranque local.

1. Enciende `node-08` normalmente (**sin presionar F12**) para que arranque en frío el nuevo sistema desde su SSD local y ejecuta la verificación automatizada de Kolla para el piloto:
   ```bash
   source openstack/secrets/admin-openrc.sh
   make verify-os TARGET=prod VERIFY_MODE=kolla PILOT=node-08
   ```
   *(Si el equipo usa Ubuntu 24.04 en lugar de Debian 13, agrega `ANSIBLE_PLAYBOOK="ansible-playbook -i inventory/prod/generated.yml -e expected_distribution=Ubuntu -e expected_major_version=24"`.)*
2. Haz una prueba completa de arranque en frío: apaga `node-08` por completo (`sudo poweroff` por SSH o corte limpio), espera 10 segundos y vuelve a encenderla **sin presionar F12**. Confirma que arranca directo desde el SSD en UEFI (sin entrar a PXE), conserva la misma huella SSH ED25519 y termina `cloud-init` sin errores:
   ```bash
   ssh <USUARIO>@<IP_PILOTO> "test -d /sys/firmware/efi && echo UEFI_OK && cloud-init status --long && ip -br a"
   ```
3. Repite `make verify-os TARGET=prod VERIFY_MODE=kolla PILOT=node-08` para confirmar persistencia tras el reinicio en frío.

**Deberías ver:** La pantalla de inicio de sesión de Debian 13 en consola al arrancar desde disco, `UEFI_OK`, `cloud-init status: done` sin errores, la interfaz con su IP esperada y `make verify-os` con **`failed=0`** y **`unreachable=0`**.

![Consola de inicio de sesión de Debian 13 tras arranque en frío desde SSD](img/openstack-kolla/07-debian-instalado-consola.png)

### 10. Amplía el despliegue al resto del lote

> **Advertencia:** Ejecuta este paso únicamente después de que el piloto (`node-08`) haya superado la verificación en frío del Paso 9.

1. Inspecciona y registra `root_device` (`serial=...` o `wwn=...`) para el resto de equipos del lote (`node-01`..`node-07`) repitiendo el Paso 6 *(puedes trabajar en sublotes, por ejemplo `PILOT=node-01,node-02,node-03` y luego `PILOT=node-04,node-05,node-06,node-07`)*.
2. Valida y resincroniza el inventario completo:
   ```bash
   make check-csv TARGET=prod
   make sync-inventory TARGET=prod
   make kolla-sync TARGET=prod
   ```
3. Enrola y despliega el resto del lote excluyendo el piloto ya activo *(si todos los equipos del CSV van en un solo lote limpio desde cero, omitir `PILOT` selecciona todos los `pxe_target` del entorno)*:
   ```bash
   make kolla-enroll TARGET=prod PILOT=node-01,node-02,node-03,node-04,node-05,node-06,node-07
   make kolla-deploy-os TARGET=prod PILOT=node-01,node-02,node-03,node-04,node-05,node-06,node-07
   ```
4. Enciende las PCs del lote (**F12 > UEFI PXE IPv4** o `wakeonlan <MAC_1> <MAC_2> ...` desde la PC semilla) y monitorea hasta que todas lleguen a **`active`**:
   ```bash
   ./scripts/kolla/system_scope.sh node list
   ```

**Deberías ver:** Todas las PCs destino del lote alcanzan el estado **`active`** en Ironic y completan el apagado limpio listo para arrancar desde SSD.

## Verificar

Enciende todas las PCs del lote desde su disco local (**sin presionar F12**), valida al menos un reinicio en frío en los equipos y ejecuta la verificación completa de OpenStack Kolla desde tu estación de control:

```bash
source openstack/secrets/admin-openrc.sh
make verify-os TARGET=prod VERIFY_MODE=kolla
```

**Deberías ver:** El resumen `PLAY RECAP` con **`failed=0`** y **`unreachable=0`** en todos los equipos, confirmando servicios de Kolla operativos, arranque UEFI persistente en SSD, `cloud-init status: done` y acceso SSH funcional.

![Resultado exitoso de make verify-os en modo kolla y comprobación UEFI y cloud-init](img/openstack-kolla/08-verify-os-kolla.png)

## Problemas comunes

| Problema | Solución |
| :--- | :--- |
| El nodo queda indefinidamente en `wait call-back` o `inspect wait` (`manual-management`) | El driver `manual-management` no enciende ni reinicia el hardware. Confirma que la PC esté encendida y arrancada con **F12 > UEFI PXE IPv4** (o *Magic Packet* si WoL está activo) y revisa logs en la PC semilla: `ssh <USUARIO>@<IP_SEMILLA> "sudo docker logs --tail 80 ironic_dnsmasq"` y `ssh <USUARIO>@<IP_SEMILLA> "sudo docker logs --tail 80 ironic_conductor"`. |
| Conflictos DHCP o bloqueo por firewall `nftables` en la PC semilla | Confirma que el switch esté físicamente aislado de otro servidor DHCP. Si la semilla usa `nftables` con `policy drop`, añade `iifname "<PXE_IFACE>" udp dport { 67, 68, 69 } accept` en `/etc/nftables.conf` y valida con `sudo nft -c -f /etc/nftables.conf`. Detén servicios de Opción 1/2 (`sudo systemctl disable --now dnsmasq nginx ironic-conductor debian-netboot-dhcp debian-netboot-http`), ejecuta `TARGET=prod ./scripts/kolla/deploy_kolla.sh --check-only` para verificar puertos `67/69`, `5000`, `6385`, `8089`, `9292` y confirma `pxe_iface` y la MAC en `inventory/nodes.csv`. |
| Error de firma, `Access denied` o `Verification failed` al arrancar por PXE | **Secure Boot** sigue activo en BIOS (**F2**). Cámbialo a `Disabled`, guarda los cambios y repite **F12 > UEFI PXE IPv4**. |
| La PC vuelve a `RAID On`, reactiva `Secure Boot` o pierde fecha/hora al desconectar la corriente | Pila CMOS **`CR2032`** agotada. Reemplaza la pila, reaplica los ajustes del Paso 1 y fija la fecha/hora actual (UTC) para evitar errores TLS. |
| Error `Producción requiere serial= o wwn=` o `disco ausente o ambiguo en la inspección` | `TARGET=prod` no acepta `/dev/sda` ni `/dev/nvme0n1` y exige coincidencia única con la inspección IPA. Completa el Paso 6 (`manage` -> `inspect` -> `inventory save`), actualiza `root_device` en `inventory/nodes.csv`, resincroniza (`make sync-inventory TARGET=prod && make kolla-sync TARGET=prod`) y re-enrola (`make kolla-enroll TARGET=prod PILOT=<ID>`). Si IPA no detecta discos, verifica `SATA Operation: AHCI` e `Intel VMD: Disabled` en BIOS. |
| Error `403 Forbidden` al ejecutar `openstack baremetal ...` manualmente | Ironic 2025.1 requiere ámbito de sistema (`OS_SYSTEM_SCOPE=all`), mientras que `admin-openrc.sh` configura ámbito de proyecto para Glance. Usa `./scripts/kolla/system_scope.sh <subcomando>` en lugar de `openstack baremetal`. |
| `cloud-init` tarda varios minutos o falla intentando usar APT en red aislada | Define `ironic_extra_packages: []` en `inventory/prod/group_vars/all/vars.yml`, vuelve a sincronizar (`make sync-inventory TARGET=prod && make kolla-sync TARGET=prod`) y redespliega el equipo. |
| Fallo en `kolla-ansible prechecks` o claves faltantes en `passwords.yml` | En semillas Debian 13 comprueba `/etc/timezone` (ej. `Etc/UTC`), que el hostname resuelva únicamente a la IP de gestión/API para RabbitMQ y, si usas Docker preinstalado (`--skip-bootstrap`), que `python3-docker` y `python3-dbus` estén instalados vía APT. Si faltan claves en `passwords.yml`, regenéralo desde `.venv-kolla/share/kolla-ansible/etc_examples/kolla/passwords.yml` con `.venv-kolla/bin/kolla-genpwd -p openstack/secrets/passwords.yml`. |
| Error `No space left on device` durante la escritura de la imagen | La PC destino tiene menos de **4 GB de RAM** (IPA descomprime la imagen `qcow2` en RAM). Usa la [Guía 2: Debian 13 Netboot](GUIA_DEBIAN_NETBOOT.md) para equipos con poca RAM. |
| Necesitas reinstalar una PC física específica | Con `admin-openrc.sh` cargado, limpia el estado en Ironic y relanza solo ese equipo: `./scripts/kolla/system_scope.sh node undeploy <HOSTNAME>` y luego `make kolla-deploy-os TARGET=prod PILOT=<ID_DESTINO>`. Enciende la PC con **F12 > UEFI PXE IPv4** y repite la verificación en frío. |

## Desinstalar

### Retirar el despliegue de una PC física en Ironic

1. Con `admin-openrc.sh` cargado, retira el despliegue del nodo indicado:
   ```bash
   ./scripts/kolla/system_scope.sh node undeploy <HOSTNAME>
   ```
2. Confirma que vuelva a estado `available` con `./scripts/kolla/system_scope.sh node list`. Si deseas reinstalar ese equipo, ejecuta `make kolla-deploy-os TARGET=prod PILOT=<ID_DESTINO>` y enciéndelo con **F12 > UEFI PXE IPv4**.

### Detener o eliminar los contenedores de OpenStack Kolla en la PC semilla

> **Advertencia:** Usar `kolla-ansible destroy` elimina los contenedores, volúmenes y bases de datos de Keystone, Glance e Ironic en la PC semilla. Los sistemas operativos ya escritos en el SSD de las PCs destino no se ven afectados.

- **Solo detener los contenedores** (conservando imágenes y base de datos para reanudar después):
  ```bash
  .venv-kolla/bin/kolla-ansible stop -i openstack/generated/multinode --configdir openstack/secrets/runtime --yes-i-really-really-mean-it
  ```
- **Eliminar contenedores, volúmenes y configuración de Kolla** en la PC semilla (por ejemplo, para cambiar de método de despliegue y liberar los puertos `67/69`, `5000`, `6385`, `8089` y `9292`):
  ```bash
  .venv-kolla/bin/kolla-ansible destroy -i openstack/generated/multinode --configdir openstack/secrets/runtime --yes-i-really-really-mean-it
  ```
