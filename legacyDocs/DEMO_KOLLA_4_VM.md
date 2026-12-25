# Demostración de Kolla e Ironic en cuatro PC virtuales

**Meta de la presentación** · Instalar Debian 13 en tres destinos y Ubuntu Server 24.04 LTS en uno, sin abrir sus consolas para pulsar F12, particionar ni crear usuarios. Mostrar cómo cambia el sistema de cada equipo al cambiar la columna `image` y cómo demostrar que arranca desde disco.

**Alcance** · Cuatro VM **destino** y una semilla Debian ya preparada. El anfitrión CachyOS es la estación Ansible y el hipervisor. Si solo dispones de cuatro VM en total y una debe ser la semilla, quedarían tres instalaciones. Para demostrar cuatro instalaciones, mantén la semilla aparte.

**Qué está automatizado** · Una vez preparada la infraestructura, un bloque de Bash incluido en esta guía coordina Ironic y libvirt. La instalación se hace de una en una, con un piloto y verificación en frío antes de continuar. La guía por sí sola no inicia nada. Los fragmentos se ejecutan únicamente cuando prepares una copia del laboratorio. **El despliegue escribe el disco completo de cada destino.**

### Demostración en este anfitrión

Los destinos ya están creados. **No repitas crear ni instalar sobre VM instaladas.** Consulta los archivos `~/demo-kolla-4vm/evidencia/*.ok` antes de presentar. Cada archivo corresponde a un destino que pasó la verificación tras un apagado completo. En virt-manager enciende un destino a la vez. El arranque local usa solo el disco.

La semilla `vm-01` se identifica dentro de Debian como `pxe-controller`. SSH usa la interfaz de gestión. La API y RabbitMQ usan la IP de `enp1s0`. Si RabbitMQ indica `epmd_error`, comprueba que `getent ahostsv4 pxe-controller` resuelva a esa IP. En esta semilla se corrigieron `/etc/hosts` y `/etc/cloud/templates/hosts.debian.tmpl` con copias de respaldo de sufijo `.before-demo-4vm`.

En los pasos 5 y 6 del mapa, el controlador virtual ofrece únicamente `no-inspect` con `manual-management`. Antes del despliegue se cotejan UUID, MAC, disco único vacío y ruta de cada VM en libvirt. IPA sigue realizando la escritura por PXE. En equipos físicos se mantiene la inspección de serial o WWN de la guía Kolla.

### Hoja de ruta

- **Antes del evento** · Apartados 2 a 8. Verifica la semilla, prepara la copia y deja las cuatro VM nuevas en estado `shut off`, con los cuatro nodos en `available`.
- **Durante la demostración** · Apartado 9. Abre dos terminales. Usa una para el lote y otra para el seguimiento. Mantén cerrados los archivos de secretos.
- **Si hay un bloqueo** · Apartado 10. Conserva los registros y detén la ampliación del lote.

| Equipo de ejemplo | IP del sistema instalado | Imagen y cuenta SSH | Papel |
|---|---|---|---|
| demo-deb1 | 192.168.73.41 | Debian 13 · debian | Piloto |
| demo-ubu1 | 192.168.73.42 | Ubuntu 24.04 LTS · ubuntu | Demuestra el cambio de imagen |
| demo-deb2 | 192.168.73.43 | Debian 13 · debian | Segundo Debian |
| demo-deb3 | 192.168.73.44 | Debian 13 · debian | Cierre del lote |

## Inicio rápido en CachyOS con fish

**1. Crear las cuatro VM apagadas.** Ejecuta este bloque una sola vez en el anfitrión. Necesitas la red pxe-net activa sin DHCP, el pool default y los requisitos del apartado 3. El comando lee los bloques marcados de esta guía y crea una copia privada. No arranca la semilla.

```fish
set guia ~/Escritorio/PruebaSoloDeInstalacion/docs/DEMO_KOLLA_4_VM.md
sed -n '/^# INICIO DEMO$/,/^# FIN DEMO$/p' "$guia" | bash -s -- crear
```

**2. Revisar el inventario y las imágenes.** El paso anterior genera `~/demo-kolla-4vm/inventory/demo-kolla.csv` con tres Debian y un Ubuntu. La columna `image` usa los nombres del catálogo `~/demo-kolla-4vm/openstack/images.yml`. Los archivos ya están en `~/Escritorio/PruebaSoloDeInstalacion/artifacts/kolla-cache/`. El instalador los copia y publica en Glance. No montes ISO.

**3. Instalar con Kolla ya operativo.** Confirma que vm-01 es la semilla encendida, su IP de gestión y usuario en el CSV, la red del apartado 5 y su acceso SSH verificado. Coloca el OpenRC de administrador exclusivo del laboratorio en `~/demo-kolla-4vm/openstack/secrets/admin-openrc.sh` con permisos 600. Si la semilla aún no tiene Kolla, prepara los apartados 5 a 7.1 en la copia antes de continuar.

```fish
sed -n '/^# INICIO DEMO$/,/^# FIN DEMO$/p' ~/Escritorio/PruebaSoloDeInstalacion/docs/DEMO_KOLLA_4_VM.md | bash -s -- instalar
```

Esta segunda orden escribe los discos de los cuatro destinos por turnos. Los apartados detallados explican las mismas operaciones. Evita repetirlas si ya usaste el inicio rápido.

## 1. Guion para exponer

| Momento | Qué mostrar | Qué explicar |
|---|---|---|
| Antes de presentar | Semilla activa, destinos nuevos apagados, Glance listo, piloto ensayado con discos desechables distintos | La descarga de contenedores e imágenes se hace antes de la sesión. |
| 1. Inventario | Tabla del apartado 4 y `make preflight` | Una fila decide MAC, IP, usuario, disco e imagen. La semilla queda fuera. |
| 2. Firmware | Perfil Dell, XML de un destino y cuatro resultados SKIP | En hardware Dell se usa el BMC. En esta simulación, libvirt controla el encendido y OVMF proporciona UEFI. |
| 3. Aprovisionamiento | Estado de Ironic y visor de la VM piloto | DHCP → iPXE → agente IPA en RAM → imagen en el disco → ConfigDrive. No hay instalación interactiva. |
| 4. Persistencia | Arranque desde vda, huella SSH, UEFI, cloud-init y versión | El estado active de Ironic no demuestra por sí solo que el SO arrancó bien. |
| 5. Lote mixto | Segundo destino Ubuntu y dos Debian. Mostrar al final los cuatro informes | La infraestructura se mantiene y cambia la imagen por equipo. |

La [prueba previa del proyecto](PRUEBA_KOLLA_KVM_DEBIAN_13.md) registró unos 110 segundos hasta `active` para **un Debian**. No es una medición de cuatro equipos, de Ubuntu ni del tiempo total. Reserva un ensayo completo y conserva los informes si la exposición es corta.

```text
CachyOS · Ansible, CLI de OpenStack, libvirt y esta guía
    ├── default / virbr0 ── SSH de gestión ── semilla Debian 13
    │                                        ├─ Keystone, Glance, Ironic
    │                                        └─ DHCP/TFTP/HTTP de Ironic
    └── pxe-net / virbr-pxe2 ─────────────────┬─ NIC PXE de la semilla
                                             ├─ demo-deb1 · piloto
                                             ├─ demo-ubu1 · Ubuntu
                                             ├─ demo-deb2 · Debian
                                             └─ demo-deb3 · Debian
```

## 2. Inventario inicial antes de crear las VM

- La consulta de libvirt mostró `vm-01` a `vm-08` apagadas. `vm-01` tiene 6 GiB, 2 vCPU, disco de 40 GiB, una NIC en `pxe-net` y otra en `default`. Es **candidata** a semilla. Su SO, hostname, usuario, IP actual, espacio interno y servicios no se comprobaron con la VM apagada. Úsala solo si está dedicada a la prueba y tienes respaldo. Si contiene otro entorno, prepara una semilla nueva. No se reutiliza ningún disco de las otras VM.
- El anfitrión tiene unos **15 GiB de RAM** y en la revisión había unos **5,5 GiB disponibles**. Libera memoria antes de iniciar. Presupuesta 6 GiB para la semilla, 4 GiB por destino activo y margen para CachyOS. Cuatro destinos simultáneos más la semilla requerirían 22 GiB solo en huéspedes. El recorrido propuesto apaga cada destino verificado antes de arrancar el siguiente.
- Se observaron unos **44 GiB libres** en el sistema de archivos. Los cuatro qcow2 de 32 GiB son dispersos y pueden crecer hasta 128 GiB lógicos en conjunto. También crecen la semilla, la caché y los registros. Comprueba el espacio antes y durante el ensayo. Usa otro almacenamiento si el margen no alcanza. La semilla requiere al menos 20 GiB libres según la guía.
- `pxe-net` ya existe, sin bloque DHCP, con puente `virbr-pxe2`, gateway `192.168.73.1/24` y NAT. El segmento de difusión está separado de la LAN física. **NAT no equivale a aislamiento de salida**. La red `default` sí tiene DHCP para gestión. No conectes las NIC de los destinos a ella. No uses la otra red llamada `lab-pxe`.
- Kolla-Ansible 20.0.0, Ansible Core 2.18.20, KVM, OVMF y las utilidades de libvirt están disponibles localmente. Estos datos son una fotografía de la revisión. Vuelve a medir antes de exponer.

## 3. Dónde trabajar sin alterar el proyecto original

Origen en esta máquina: `~/Escritorio/PruebaSoloDeInstalacion`. Todas las rutas siguientes son **relativas a la copia privada** `~/demo-kolla-4vm`. Trabaja desde CachyOS salvo cuando se indique la consola de la semilla. No uses el inventario real ni el entorno de producción. Cambiar solo la opción CSV en el original seguiría regenerando archivos compartidos.

| Ruta en la copia | Acción |
|---|---|
| `inventory/demo-kolla.csv` | Crear con el bloque del apartado 4. Ajustar la primera fila a la semilla real. |
| `inventory/lab/group_vars/all/vars.yml` | Revisar IP de gestión, IP de aprovisionamiento, interfaz, red, llaves y paquetes. |
| `openstack/images.yml` | Ya contiene Debian, Ubuntu, kernel e initramfs IPA. Mantener URL y suma juntas. |
| `openstack/idrac_bios_profile.yml` | Mostrar el perfil físico. No aplicarlo a VM KVM normales. |
| `openstack/globals.yml`, `openstack/config/ironic.conf` | Plantilla y parámetros de Ironic. Conservarlos para este ejemplo. |
| `openstack/secrets/passwords.yml`, `openstack/secrets/runtime/`, `openstack/secrets/admin-openrc.sh` | Credenciales exclusivas de la demo. Nunca proyectarlas. |
| `inventory/lab/generated.yml`, `openstack/generated/{multinode,globals.yml,nodes.json,.sync.json}` | Se regeneran con make. No editar a mano ni mostrar el JSON completo. |
| `artifacts/kolla-cache/`, `evidencia/` | Caché de imágenes e informes privados de esta ejecución. |

### 3.1 Crear la copia una vez

Desde fish, abre Bash **una vez** para los bloques multilínea, los heredocs y el manejo de trabajos en segundo plano. Mantén la misma sesión. No ejecutes la demostración como root.

```fish
cd ~/Escritorio/PruebaSoloDeInstalacion
bash
```

En Bash, copia solo los insumos necesarios. Si la carpeta ya existe, detente y revisa su contenido. El entorno virtual se usa desde el origen sin instalarle paquetes ni copiar secretos.

```bash
# demo: copia
set -e -o pipefail
umask 077
export ORIGEN="$HOME/Escritorio/PruebaSoloDeInstalacion"
export DEMO="$HOME/demo-kolla-4vm"
cd "$ORIGEN"
mkdir -m 700 "$DEMO"
mkdir -p "$DEMO"/{inventory/lab/group_vars/all,openstack/config,openstack/secrets,evidencia}
cp Makefile ansible.cfg "$DEMO/"
rsync -a --exclude '__pycache__' --exclude '/keys/' --exclude '/collections/' ansible/ "$DEMO/ansible/"
rsync -a --exclude '__pycache__' scripts/ "$DEMO/scripts/"
cp inventory/lab/group_vars/all/vars.yml "$DEMO/inventory/lab/group_vars/all/"
cp inventory/lab/hosts.yml "$DEMO/inventory/lab/"
cp openstack/{images.yml,globals.yml,idrac_bios_profile.yml,requirements-kolla.txt} "$DEMO/openstack/"
cp openstack/config/ironic.conf "$DEMO/openstack/config/"
cd "$DEMO"
```

### 3.2 Al abrir una terminal Bash nueva

Si vienes de fish, ejecuta primero `bash`. Si una comprobación falla con `set -e`, vuelve a este apartado, corrige la causa y reanuda únicamente el paso pendiente. No repitas un despliegue ya iniciado.

```bash
# demo: sesion
set -e -o pipefail
umask 077
export ORIGEN="$HOME/Escritorio/PruebaSoloDeInstalacion"
export DEMO="$HOME/demo-kolla-4vm"
cd "$DEMO"
source "$ORIGEN/.venv-kolla/bin/activate"
export LC_ALL=C.UTF-8 TARGET=lab KOLLA_PROFILE=minimal CSV=inventory/demo-kolla.csv
export NODES_CSV="$DEMO/$CSV" PXE_NET_NAME=pxe-net
export LIBVIRT_DEFAULT_URI=qemu:///system
unset PILOT INVENTORY OS_CLOUD KOLLA_SYSTEM_CLOUD KOLLA_ENV_FILE IGNORE_LOCAL_GROUP_VARS
export PYTHONDONTWRITEBYTECODE=1
kolla-ansible --version
ansible --version
test -f "$VIRTUAL_ENV/share/kolla-ansible/ansible/inventory/multinode"
test -r "$HOME/.ssh/id_ed25519.pub"
virsh list --all
virsh pool-info default
virsh net-dumpxml pxe-net
free -h
df -h "$DEMO" /var/lib/libvirt/images
```

Si la llave no existe, usa `./scripts/bootstrap/setup_keys.sh` en la copia antes del chequeo. Si falta el entorno Kolla, sigue el [paso 1 de Kolla](GUIA_OPENSTACK_KOLLA.md) **en la copia**, activa su propio entorno y usa siempre la misma ruta de activación. Comprueba las colecciones con `ansible-galaxy collection list`. Si faltan, prepara `kolla-ansible install-deps` antes del evento. Evita mezclar la CLI del sistema y la del entorno.

## 4. Inventario completo para copiar

El bloque escribe **solo** `inventory/demo-kolla.csv` en la copia. Las cuatro MAC de destino son virtuales de ejemplo. La primera MAC corresponde a la NIC PXE observada de `vm-01`. La IP de gestión es la prevista en las variables del proyecto y **no una concesión confirmada**. Confirma que nombres, IP y MAC están libres. Aquí `id` y `hostname` coinciden para simplificar el paso entre PILOT, libvirt e Ironic.

```bash
# demo: csv
test "$PWD" = "$DEMO" && test ! -e "$CSV" || exit 1
cat > "$CSV" <<'CSV'
id,mac,hostname,ip,role,ram_gb,disk_gb,bmc_ip,cpus,boot_mode,root_device,user,mgmt_ip,password,image,driver,bmc_system_id
vm-01,52:54:00:11:22:01,vm-01,192.168.122.46,pxe_controller,6,40,,2,,,debian,192.168.122.46,,,,
demo-deb1,52:54:00:d4:00:11,demo-deb1,192.168.73.41,pxe_target,4,32,,2,uefi,/dev/vda,debian,,,debian-13-amd64,manual-management,
demo-ubu1,52:54:00:d4:00:12,demo-ubu1,192.168.73.42,pxe_target,4,32,,2,uefi,/dev/vda,ubuntu,,,ubuntu-24.04-amd64,manual-management,
demo-deb2,52:54:00:d4:00:13,demo-deb2,192.168.73.43,pxe_target,4,32,,2,uefi,/dev/vda,debian,,,debian-13-amd64,manual-management,
demo-deb3,52:54:00:d4:00:14,demo-deb3,192.168.73.44,pxe_target,4,32,,2,uefi,/dev/vda,debian,,,debian-13-amd64,manual-management,
CSV
chmod 600 "$CSV"
```

La columna 15 selecciona la imagen de Glance. Deja vacíos contraseña, BMC y sistema Redfish. Kolla genera ConfigDrive con la llave pública, usuario, nombre, MAC e IP estática. El controlador se administra por su IP de gestión y sirve PXE por su otra NIC. La columna `root_device` admite `/dev/vda` aquí porque es laboratorio y hay un único disco virtio. En producción física se exigirían serial o WWN e inspección IPA.

## 5. Semilla y red antes de instalar

Primero confirma que la candidata es desechable o está autorizada como semilla. Si no lo está, usa una VM Debian 13 limpia con las dos NIC indicadas, llave de administración y sudo sin contraseña. Ajusta nombre, MAC, usuario, RAM, CPU e IP en la primera fila. No reutilices las credenciales de otra nube. En el anfitrión:

```bash
# demo: red
./scripts/lab/create_pxe_network.sh
virsh domiflist vm-01
virsh domblklist vm-01
virsh domstate vm-01
# Solo si está apagada y la identificaste como semilla de la demo
if [[ "$(virsh domstate vm-01)" = "shut off" ]]; then virsh start vm-01; fi
virsh net-dhcp-leases default
```

Si la semilla ya está encendida, omite la orden de encendido. Si la red default está detenida, comprueba su definición y actívala antes de iniciar la semilla con `virsh net-start default`. El helper confirma el puente y la ausencia de DHCP de libvirt en `pxe-net`. No abre el firewall. No actives otra semilla en ese segmento. Si no aparece la concesión, consulta la consola de la VM. **Dentro de la semilla**:

```bash
# demo: semilla
hostname -s
ip -br link
ip -br -4 address
ip route
getent ahostsv4 "$(hostname -s)"
timedatectl show -p NTPSynchronized
df -h / /var/lib
sudo -n true && echo SUDO_OK
sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```

Identifica la interfaz PXE por MAC. Debe tener `192.168.73.2/24` persistente, sin segunda ruta por defecto. La NIC de gestión conserva la salida para contenedores y descargas. El hostname corto debe coincidir con el del inventario y resolver únicamente a la IP de API para RabbitMQ. Ajusta, si corresponde, `/etc/hostname`, `/etc/hosts` y la configuración persistente del gestor de red real de Debian. No configures la misma NIC con dos gestores. Si usa systemd-networkd, el ejemplo de `/etc/systemd/network/10-demo-pxe.network` en la semilla es:

```ini
[Match]
MACAddress=52:54:00:11:22:01

[Network]
DHCP=no
Address=192.168.73.2/24
```

En la **copia del anfitrión**, ajusta los campos existentes de `inventory/lab/group_vars/all/vars.yml`. No reemplaces el archivo entero. Quita la lista antigua de paquetes al asignar la lista vacía.

```yaml
provisioning_environment: lab
pxe_mgmt_ip: "192.168.122.46"
pxe_iface: "enp1s0"
pxe_ip: "192.168.73.2"
pxe_subnet: "192.168.73.0/24"
pxe_netmask: "255.255.255.0"
pxe_gateway: "192.168.73.1"
dhcp_range_start: "192.168.73.150"
dhcp_range_end: "192.168.73.199"
pxe_allowed_mac_prefix: "52:54:00:*:*:*"
ironic_ssh_pubkey_file: "~/.ssh/id_ed25519.pub"
target_ssh_pwauth: false
ironic_extra_packages: []
```

Si cambia la IP de gestión, corrige también `ip` y `mgmt_ip` de la semilla en el CSV. Si varía la red, revisa todas sus direcciones, incluidos gateway, DNS e IP de destino. Las estáticas quedan fuera del rango dinámico. Mantén el acceso SSH estricto. Verifica la primera huella contra la consola antes de aceptarla.

```bash
# demo: ssh
export SEMILLA=$(python3 -c 'import csv,os; r=next(csv.DictReader(open(os.environ["CSV"]))); print(r["user"]+"@"+r["mgmt_ip"])')
./scripts/bootstrap/setup_keys.sh "$SEMILLA"
ssh -o BatchMode=yes "$SEMILLA" 'hostname -s && ip -br a && sudo -n true && echo SUDO_OK'
```

## 6. BIOS, iDRAC y su equivalente en KVM

El [procedimiento Dell](GUIA_SERVIDORES_DELL_IDRAC.md) usa el script `scripts/kolla/configure_idrac_bios.py` para consultar y modificar por Redfish los atributos que admite el BMC. Lo ejecuta la estación de control. Es una fase separada del despliegue de Kolla. El driver `manual-management` de la VM no dispone de ese BMC. La automatización de encendido la realiza el anfitrión.

| Ajuste | Dell físico | Qué hacer en estas cuatro VM |
|---|---|---|
| BootMode | Uefi | OVMF de 4 MiB, loader de solo lectura, pflash y NVRAM propia por VM. |
| SecureBoot | Disabled | Usar CODE y VARS sin Secure Boot. Evitar variantes secboot, ms o con llaves inscritas. Comprobar dentro del huésped. |
| EmbSata | AhciMode | El disco es virtio, no SATA. Mantener vda, sin RAID, VMD ni cambios AHCI virtuales. |
| AcPwrRcvry | On | No activar autostart. El orquestador enciende solo el destino autorizado cuando Ironic lo espera. |
| ProcVirtualization | Enabled | VT-x o AMD-V activo en el anfitrión y acceso a /dev/kvm. No se necesita virtualización anidada. |
| PXE IPv4 y secuencia | Red habilitada y disco primero. Redfish puede pedir un arranque único. | Una NIC virtio con ROM PXE. Red primero solo en la fase de escritura. Tras active y apagado, dejar únicamente hd en el XML. |
| Legacy, CSM, Fastboot, WoL, Deep Sleep | Revisar los ajustes Dell de la [guía de Kolla](GUIA_OPENSTACK_KOLLA.md). | No simular menús inexistentes. Evitar SeaBIOS y no depender de WoL ni F12. |

En **virt-manager**, abre el destino apagado y entra en *Detalles*. En *General* revisa que el firmware sea UEFI. En *Opciones de arranque* confirma la NIC antes del disco para la primera fase. En *Disco* verifica el bus VirtIO y en *NIC* la red pxe-net. La plantilla de NVRAM es compartida solo como origen. Cada VM debe tener su propio archivo de variables. No cambies estos ajustes a mitad de la ejecución. El XML y la comprobación desde el huésped son la referencia si la interfaz gráfica muestra etiquetas diferentes.

En la presentación muestra el contenido de `openstack/idrac_bios_profile.yml`. Ese perfil contiene los cinco primeros atributos. El resto se revisa aparte. En Dell real se requiere BMC autorizado, credenciales protegidas, ruta del sistema y compatibilidad con sus atributos. La secuencia física es auditar, aplicar, esperar el trabajo del Lifecycle Controller y volver a auditar. **No ejecutes la escritura de BIOS ni el reinicio de iDRAC en esta demo**. Un emulador Redfish que solo maneja alimentación no acredita que se haya configurado una BIOS Dell.

## 7. Preparar Kolla antes de la presentación

En la estación, desde la copia y con el entorno del apartado 3.2 activo:

```bash
# demo: validar
make check-csv TARGET=lab CSV="$CSV"
make sync-inventory TARGET=lab CSV="$CSV"
make kolla-sync TARGET=lab CSV="$CSV" KOLLA_PROFILE=minimal
make check-kolla-target
make preflight
make kolla-bios-check
ansible-inventory -i openstack/generated/multinode --graph
grep -E '^(network_interface|ironic_dnsmasq_interface|kolla_internal_vip_address|enable_haproxy):' openstack/generated/globals.yml
if grep -q OFFLINE_PREVIEW openstack/generated/multinode; then
  echo "Falta el inventario oficial de Kolla en el entorno virtual"
  exit 1
fi
```

**Punto de control.** Debe aparecer un controlador y cuatro destinos. Espera cuatro `[SKIP]` en la auditoría BIOS. Son omisiones previstas, no escrituras ni una comprobación del estado real de Secure Boot. Comprueba que la IP interna es la de la NIC PXE de la semilla. Si cambias CSV, variables o plantillas, repite la sincronización completa. No alteres los archivos generados. Mantén la misma copia, ruta de CSV y entorno virtual.

### 7.1 Credenciales y despliegue

Solo en una nube **nueva** con semilla dedicada. Si ya hay Kolla en la semilla, recupera el directorio privado y las credenciales correspondientes a esa instalación. No generes otras para un despliegue existente. Si Docker ya está preparado, revisa en la semilla `sudo docker info`, `dpkg -s python3-docker python3-dbus` y NTP. Kolla necesita privilegios locales en post-deploy y remotos en la semilla. No proyectes contraseñas, tokens ni el contenido de los archivos de acceso.

```bash
# demo: secretos
test ! -e openstack/secrets/passwords.yml
install -m 600 "$VIRTUAL_ENV/share/kolla-ansible/etc_examples/kolla/passwords.yml" openstack/secrets/passwords.yml
kolla-genpwd -p openstack/secrets/passwords.yml
./scripts/kolla/deploy_kolla.sh --check-only
```

El preflight debe terminar sin conflictos. Si detecta un DHCP/TFTP anterior o servicios Standalone/Netboot, identifica al propietario y resuelve la colisión en la semilla dedicada. No detengas servicios del anfitrión a ciegas. Elige **una** vía de despliegue:

- Semilla limpia que requiere bootstrap: `make kolla-deploy TARGET=lab`.
- Docker y dependencias ya preparados como en la prueba KVM del proyecto: `./scripts/kolla/deploy_kolla.sh --skip-bootstrap` con `TARGET=lab` y `CSV` exportados.

Comprueba prechecks, deploy y post-deploy sin fallos. En la semilla usa `sudo docker ps --format 'table {{.Names}}\t{{.Status}}'`. Los contenedores de Keystone, Glance e Ironic deben estar activos. En la estación, comprueba el archivo generado por post-deploy antes de copiarlo. El wrapper usa `openstack/secrets/runtime` como configdir.

```bash
# demo: rc
test -s openstack/secrets/runtime/admin-openrc.sh
test ! -e openstack/secrets/admin-openrc.sh
install -m 600 openstack/secrets/runtime/admin-openrc.sh openstack/secrets/admin-openrc.sh
```

### 7.2 Conectar el cliente y cargar imágenes

En cada terminal de control, después de 3.2, ejecuta este bloque. Comprueba el endpoint **antes** de autenticarte. El anfitrión tiene acceso directo al puente PXE. Si la IP de la API no coincide con tu configuración, no continúes.

```bash
# demo: nube
source openstack/secrets/admin-openrc.sh
python3 - <<'PY'
import os, yaml
from urllib.parse import urlsplit
ip = yaml.safe_load(open("inventory/lab/group_vars/all/vars.yml"))["pxe_ip"]
if urlsplit(os.environ["OS_AUTH_URL"]).hostname != ip:
    raise SystemExit("El endpoint de Keystone no corresponde al laboratorio")
print("Keystone del laboratorio:", ip)
PY
openstack image list
./scripts/kolla/system_scope.sh node list
```

Glance usa ámbito de proyecto. Para consultas directas de Ironic usa `system_scope.sh`, que prepara el ámbito de sistema. En una nube nueva no debe aparecer ningún nodo ajeno. En este anfitrión encontré los cuatro archivos de caché y verifiqué sus sumas frente a `openstack/images.yml`. Debian ocupa 3 GiB virtuales y Ubuntu 3,5 GiB. Ambos son qcow2, aunque Ubuntu termina en .img. Para ahorrar descargas, el siguiente bloque copia los archivos existentes a la copia privada. El cargador vuelve a comprobar las sumas antes de subirlos. Si falta un archivo, intentará descargarlo por HTTPS. Los contenedores de Kolla requieren su propia preparación.

```bash
# demo: imagenes
mkdir -p artifacts/kolla-cache
for f in ipa.kernel ipa.initramfs debian-13-generic-amd64.qcow2 ubuntu-24.04-server-cloudimg-amd64.img; do
  if [[ -f "$ORIGEN/artifacts/kolla-cache/$f" && ! -e "artifacts/kolla-cache/$f" ]]; then
    cp --reflink=auto "$ORIGEN/artifacts/kolla-cache/$f" artifacts/kolla-cache/
  fi
done
make kolla-images
openstack image list
for image in ipa-kernel ipa-initramfs debian-13-amd64 ubuntu-24.04-amd64; do
  test "$(openstack image show "$image" -f value -c status)" = active
  echo "$image disponible"
done
```

El cargador lee las imágenes solicitadas en `nodes.json`, comprueba el catálogo y las sumas. Si un servidor devuelve 404 o la suma difiere, detén el ensayo y revisa la pareja URL y checksum en la copia de `openstack/images.yml`. No omitas la comprobación. Repite la sincronización si cambias el catálogo. No se ha confirmado en esta revisión la disponibilidad remota de los cuatro artefactos.

## 8. Preparar cuatro destinos nuevos, apagados

Los helpers `scripts/lab/create_target_vms.sh` y `scripts/lab/switch_vms_to_disk.sh` sirven de referencia. El primero enciende al crear y omite dominios existentes. El segundo invoca `baremetal` con su propia configuración. Para esta demostración los bloques siguientes separan definición y encendido, consultan explícitamente el ámbito Kolla y limitan los nombres. No combines ambos métodos.

### 8.1 Generar XML sin encender ni reservar discos

Ejecuta desde el anfitrión. Verifica primero que el pool default está activo en `/var/lib/libvirt/images`, que hay espacio y que la subred del ejemplo está libre. Se generan XML privados en la copia. La orden `--dry-run --print-xml` no define dominios. El identificador genérico de virt-install no selecciona el SO. Lo hace Glance.

```bash
# demo: xml
test "$PWD" = "$DEMO"
test "$(virsh pool-dumpxml default | xmllint --xpath 'string(/pool/target/path)' -)" = /var/lib/libvirt/images
CODE=/usr/share/edk2/x64/OVMF_CODE.4m.fd
VARS=/usr/share/edk2/x64/OVMF_VARS.4m.fd
if [[ ! -r "$CODE" ]]; then
  CODE=/usr/share/OVMF/OVMF_CODE_4M.fd
  VARS=/usr/share/OVMF/OVMF_VARS_4M.fd
fi
test -r "$CODE" && test -r "$VARS" || exit 1
unset PILOT
python3 scripts/targets.py lab "$CSV" > evidencia/destinos.txt
test "$(wc -l < evidencia/destinos.txt)" -eq 4
while read -r name mac ram disk cpu; do
  case "$name" in demo-deb1|demo-ubu1|demo-deb2|demo-deb3) ;; *) exit 1 ;; esac
  file="/var/lib/libvirt/images/$name.qcow2"
  if virsh dominfo "$name" >/dev/null 2>&1 || [[ -e "$file" ]]; then
    echo "Ya existe un dominio o volumen para $name. No se reutiliza."
    exit 1
  fi
  test "$ram" -ge 4
  /usr/bin/python3 /usr/bin/virt-install --connect qemu:///system --name "$name" --import \
    --memory "$((ram*1024))" --vcpus "$cpu" --os-variant generic \
    --disk "path=$file,size=$disk,format=qcow2,bus=virtio" \
    --network "network=pxe-net,model=virtio,mac=$mac" \
    --boot "network,hd,loader=$CODE,loader.readonly=yes,loader.type=pflash,nvram.template=$VARS" \
    --serial pty --graphics spice --dry-run --print-xml \
    > "evidencia/$name.xml" < /dev/null
  virt-xml-validate "evidencia/$name.xml" domain
done < evidencia/destinos.txt
```

### 8.2 Reservar discos desechables y definir dominios

Esta fase **sí crea** volúmenes y VM al ejecutarla. Revisa los XML antes. Se usan nombres nuevos y cuatro discos dispersos. Si se interrumpe, consulta `virsh vol-list default` y `virsh list --all` antes de reanudar. Nunca sustituyas un volumen existente.

```bash
# demo: definir
while read -r name mac ram disk cpu; do
  case "$name" in demo-deb1|demo-ubu1|demo-deb2|demo-deb3) ;; *) exit 1 ;; esac
  if virsh dominfo "$name" >/dev/null 2>&1; then exit 1; fi
  virsh vol-create-as default "$name.qcow2" "${disk}GiB" --allocation 0 --format qcow2
  virsh define --validate "evidencia/$name.xml"
  virsh domuuid "$name" > "evidencia/$name.uuid"
  virsh domiflist "$name"
  virsh domblklist "$name"
  test "$(virsh domstate "$name")" = "shut off"
done < evidencia/destinos.txt
```

Cada dominio debe mostrar una NIC en pxe-net, la MAC del CSV, solo vda y estado apagado. Comprueba que ningún otro dominio encendido comparte su MAC. Para revisar el firmware en pantalla:

```bash
# demo: enrolar
virsh dumpxml --inactive demo-deb1 | grep -E 'loader|nvram|boot dev|source network|mac address|target dev'
make kolla-enroll TARGET=lab PILOT=demo-deb1,demo-ubu1,demo-deb2,demo-deb3
./scripts/kolla/system_scope.sh node list
./scripts/kolla/system_scope.sh node show demo-deb1 -c provision_state -c properties -c last_error
```

El enrolamiento registra los cuatro destinos sin instalar. Exige `available`, sin error y con `root_device` apuntando a `/dev/vda`. La semilla no debe aparecer en Ironic. La [guía física](GUIA_OPENSTACK_KOLLA.md) exige inspección de disco en producción. Aquí `fleet.py` acepta el nombre de dispositivo exclusivamente con `TARGET=lab`.

## 9. Demostración desatendida por turnos

### 9.1 Preparar la verificación de identidad

En Bash de la estación, con 3.2 y 7.2 cargados. El bloque de ejecución espera que el arranque cloud de cada imagen publique la huella ED25519 en la consola serie. Comprueba esa condición en el ensayo previo. La consola se captura mediante `script` y `virsh start --console`. El registro queda en la copia privada. No publiques registros completos. La clave que entrega la red solo se acepta si su huella figura también en la consola del huésped. Si el firmware o la imagen no envían allí la huella, el proceso se detiene sin instalar el siguiente equipo. Consulta el apartado 10.

```bash
# demo: confianza
test "$TARGET" = lab
test "$PWD" = "$DEMO"
test "$CSV" = inventory/demo-kolla.csv
command -v script ssh-keyscan ssh-keygen xmllint virsh
export KNOWN="$DEMO/evidencia/known_hosts"
MGMT=$(python3 -c 'import csv,os; print(next(csv.DictReader(open(os.environ["CSV"])))["mgmt_ip"])')
if [[ ! -s "$KNOWN" ]]; then
  ssh-keygen -F "$MGMT" -f "$HOME/.ssh/known_hosts" > "$KNOWN"
fi
test -s "$KNOWN"
ssh-keygen -F "$MGMT" -f "$KNOWN" >/dev/null
export ANSIBLE_SSH_ARGS="-o UserKnownHostsFile=$KNOWN -o StrictHostKeyChecking=yes -o ConnectTimeout=5"
make check-kolla-target
make preflight PILOT=demo-deb1
```

### 9.2 Cargar las funciones en la misma terminal

Puedes evitar copiar toda la función desde el navegador. Después de revisar esta sección, en la misma terminal Bash ejecuta esta línea para cargar solo las definiciones desde el Markdown. El comando no llama a la instalación.

```sh
source <(sed -n '/^estado_ironic() {$/,/^```$/p' "$ORIGEN/docs/DEMO_KOLLA_4_VM.md" | sed '$d')
```

También puedes pegar directamente el siguiente bloque. Este bloque queda en memoria en Bash. No hace falta añadir archivos ejecutables al repositorio. Los tiempos son límites de espera. No son promesas de duración. El instalador espera en segundo plano mientras el anfitrión observa el estado. Si falla una guarda, inspecciona Ironic y los trabajos con `jobs -l`. No cortes la corriente durante la escritura.

```bash
# demo: funciones
estado_ironic() {
  ./scripts/kolla/system_scope.sh node show "$1" -f value -c provision_state
}

esperar_apagado() {
  local limite=$((SECONDS+240))
  until [[ "$(virsh domstate "$1")" == "shut off" ]]; do
    if (( SECONDS >= limite )); then echo "No se apagó $1"; return 1; fi
    sleep 3
  done
}

comprobar_dominio() {
  virsh dumpxml --inactive "$1" | python3 -c '
import os, sys, csv, pathlib, xml.etree.ElementTree as ET
name = sys.argv[1]
r, = [x for x in csv.DictReader(open(os.environ["CSV"])) if x["id"] == name]
d = ET.parse(sys.stdin).getroot()
nic, = d.findall("devices/interface")
disk, = d.findall("devices/disk")
loader = d.find("os/loader")
if not all((
    r["role"] == "pxe_target", r["driver"] == "manual-management",
    d.findtext("name") == r["hostname"] == name,
    d.findtext("uuid") == pathlib.Path("evidencia/"+name+".uuid").read_text().strip(),
    nic.find("mac").get("address") == r["mac"],
    nic.find("source").get("network") == "pxe-net",
    disk.get("device") == "disk", disk.find("target").get("dev") == "vda",
    disk.find("source").get("file") == "/var/lib/libvirt/images/"+name+".qcow2",
    loader.get("type") == "pflash", loader.get("readonly") == "yes",
    pathlib.Path(loader.text).name in ("OVMF_CODE.4m.fd","OVMF_CODE_4M.fd"),
    int(d.findtext("memory")) >= 4194304,
    [b.get("dev") for b in d.findall("os/boot")] == sys.argv[2:],
)):
    sys.exit("Dominio, disco, MAC, firmware o secuencia no autorizados")
' "$@"
}

fijar_disco() {
  local n=$1
  comprobar_dominio "$n" network hd
  test "$(estado_ironic "$n")" = active
  test "$(virsh domstate "$n")" = "shut off"
  virsh dumpxml --inactive "$n" | python3 -c '
import sys, xml.etree.ElementTree as ET
tree=ET.parse(sys.stdin)
firmware=tree.find("os")
firmware.remove(firmware.find("boot[@dev=\"network\"]"))
tree.write(sys.stdout,encoding="unicode")
' > "evidencia/$n-disco.xml"
  virt-xml-validate "evidencia/$n-disco.xml" domain
  virsh define --validate "evidencia/$n-disco.xml"
  comprobar_dominio "$n" hd
}

validar_clave() {
  local n=$1 ip=$2 limite=$((SECONDS+360)) huella
  local clave="evidencia/$n.pub"
  until (( SECONDS >= limite )); do
    if ssh-keyscan -T 4 -t ed25519 "$ip" > "$clave" 2>/dev/null && [[ -s "$clave" ]]; then
      huella=$(ssh-keygen -lf "$clave" | awk 'NR==1{print $2}')
      if [[ "$huella" == SHA256:* ]] && grep -Fq "$huella" "evidencia/$n.serie"; then
        if ! ssh-keygen -F "$ip" -f "$KNOWN" >/dev/null; then
          cat "$clave" >> "$KNOWN"
        fi
        echo "$n · huella confirmada por consola: $huella"
        return 0
      fi
    fi
    sleep 4
  done
  echo "No se pudo contrastar la huella de $n. Revisa la consola."
  return 1
}

verificar_so() {
  local n=$1
  local args="ansible-playbook -i inventory/lab/generated.yml"
  if [[ "$n" == demo-ubu1 ]]; then
    args+=" -e expected_distribution=Ubuntu -e expected_major_version=24"
  fi
  make verify-os TARGET=lab VERIFY_MODE=kolla PILOT="$n" ANSIBLE_PLAYBOOK="$args"
}

instalar_demo() (
  set -euo pipefail
  local n=$1 ip usuario imagen estado job limite previo actual otro
  case "$n" in demo-deb1|demo-ubu1|demo-deb2|demo-deb3) ;; *) exit 1 ;; esac
  test "$PWD" = "$DEMO"
  test "$TARGET" = lab
  test "$CSV" = inventory/demo-kolla.csv
  test -s "$KNOWN"
  test -n "$OS_AUTH_URL"
  python3 -c 'import os, yaml, urllib.parse
ip=yaml.safe_load(open("inventory/lab/group_vars/all/vars.yml"))["pxe_ip"]
if urllib.parse.urlsplit(os.environ["OS_AUTH_URL"]).hostname != ip:
    raise SystemExit("Endpoint ajeno a la demo")'
  for otro in demo-deb1 demo-ubu1 demo-deb2 demo-deb3; do
    test "$(virsh domstate "$otro")" = "shut off"
  done
  if [[ "$n" != demo-deb1 ]]; then test -s evidencia/demo-deb1.ok; fi
  test ! -e "evidencia/$n.ok"
  comprobar_dominio "$n" network hd
  make check-kolla-target
  make preflight PILOT="$n"
  read -r ip usuario imagen < <(python3 -c '
import csv,os,sys
r, = [r for r in csv.DictReader(open(os.environ["CSV"])) if r["id"]==sys.argv[1]]
print(r["ip"],r["user"],r["image"])
' "$n")
  if [[ "$n" == demo-ubu1 ]]; then
    test "$imagen" = ubuntu-24.04-amd64
  else
    test "$imagen" = debian-13-amd64
  fi
  test "$(estado_ironic "$n")" = available
  echo "Inicio: $n · $imagen · $ip"
  test "$(openstack image show "$imagen" -f value -c status)" = active
  make kolla-deploy-os TARGET=lab PILOT="$n" > "evidencia/$n.deploy" 2>&1 &
  job=$!
  limite=$((SECONDS+600))
  while true; do
    estado=$(estado_ironic "$n")
    echo "$n · $estado"
    case "$estado" in
      "wait call-back"|"deploy wait") break ;;
      available|deploying) ;;
      *) echo "Estado inesperado. Revisar evidencia/$n.deploy"; exit 1 ;;
    esac
    if ! kill -0 "$job" 2>/dev/null || (( SECONDS >= limite )); then
      echo "No se confirmó la espera de IPA. No se enciende $n."
      exit 1
    fi
    sleep 4
  done
  virsh start "$n"
  wait "$job"
  test "$(estado_ironic "$n")" = active
  esperar_apagado "$n"
  fijar_disco "$n"
  script -qefc "virsh -c qemu:///system start $n --console" "evidencia/$n.serie" </dev/null >/dev/null 2>&1 &
  local consola=$!
  validar_clave "$n" "$ip"
  local -a acceso=(ssh -o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=yes
    -o "UserKnownHostsFile=$KNOWN" -i "$HOME/.ssh/id_ed25519" "$usuario@$ip")
  verificar_so "$n" | tee "evidencia/$n-inicial.txt"
  previo=$("${acceso[@]}" 'cat /proc/sys/kernel/random/boot_id')
  "${acceso[@]}" 'sudo -n shutdown -h +1'
  esperar_apagado "$n"
  wait "$consola" || true
  sleep 10
  virsh start "$n"
  verificar_so "$n" | tee "evidencia/$n-frio.txt"
  actual=$("${acceso[@]}" 'cat /proc/sys/kernel/random/boot_id')
  test -n "$previo" && test -n "$actual" && test "$previo" != "$actual" || exit 1
  "${acceso[@]}" 'set -e
    hostname
    grep ^PRETTY_NAME= /etc/os-release
    ip -br -4 address
    cloud-init status --long
    test -d /sys/firmware/efi
    findmnt /
    findmnt /boot/efi
    if ls /sys/firmware/efi/efivars/SecureBoot-* >/dev/null 2>&1; then
      sb=$(sudo -n od -An -tu1 -j4 -N1 /sys/firmware/efi/efivars/SecureBoot-* | tr -d " ")
      test "$sb" = 0
    else
      sudo -n dmesg | grep -Fi "secureboot: Secure boot disabled"
    fi
    echo "UEFI confirmado, Secure Boot desactivado"
    ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub' | tee "evidencia/$n-resumen.txt"
  "${acceso[@]}" 'sudo -n shutdown -h +1'
  esperar_apagado "$n"
  printf '%s %s %s active · arranque en frío validado · VM apagada\n' "$n" "$ip" "$imagen" > "evidencia/$n.ok"
  cat "evidencia/$n.ok"
)
```

### 9.3 Una orden para iniciar el recorrido completo

Comprueba por última vez que estás en la copia privada, que los cuatro discos son nuevos, que `openstack image list` corresponde a tu laboratorio y que la semilla es el único servidor DHCP PXE. Elige **una sola** modalidad. Este bloque ejecuta los cuatro, sin solicitar F12 ni contraseñas en los destinos. El piloto debe terminar satisfactoriamente. Los dos apagados programados añaden aproximadamente dos minutos por VM.

```bash
# demo: lote
set -e -o pipefail
for n in demo-deb1 demo-ubu1 demo-deb2 demo-deb3; do
  instalar_demo "$n"
done
```

Para presentar por etapas, en lugar del bucle ejecuta `instalar_demo demo-deb1`. Tras mostrar el piloto, ejecuta por separado `instalar_demo demo-ubu1`, `instalar_demo demo-deb2` e `instalar_demo demo-deb3`. No invoques la función dentro de `if`, `||` ni `&&`, porque Bash puede suprimir la salida ante errores dentro de la función.

### 9.4 Pantalla de seguimiento y cierre

En otra terminal con 3.2 y 7.2 cargados, usa `watch -n 5 ./scripts/kolla/system_scope.sh node list`. Para ver el arranque usa la pantalla gráfica de virt-manager. La captura ya ocupa la consola serie. Para revisar únicamente el piloto puedes consultar `tail -f evidencia/demo-deb1.deploy` en privado.

```bash
# demo: resumen
./scripts/kolla/system_scope.sh node list
virsh list --all
for n in demo-deb1 demo-ubu1 demo-deb2 demo-deb3; do
  test -s "evidencia/$n.ok"
  cat "evidencia/$n.ok"
  grep -E '^PRETTY_NAME=|UEFI confirmado' "evidencia/$n-resumen.txt"
  grep 'unreachable=0' "evidencia/$n-frio.txt"
done
```

**Criterio de aceptación.** Cuatro identidades únicas, tres Debian 13 y un Ubuntu 24.04, imágenes correctas, `active` en Ironic, `last_error` vacío, `cloud-init` terminado, MAC e IP previstas, UEFI y EFI montada, Secure Boot desactivado, huella persistente, boot ID diferente y Ansible con `failed=0` y `unreachable=0` para cada destino. El estado `active` expresa aprovisionamiento, no alimentación. Al terminar, las VM quedan apagadas para liberar RAM. Para exhibir una ya instalada, usa por ejemplo `virsh start demo-ubu1` y luego `verificar_so demo-ubu1` en la sesión que tiene las funciones cargadas.

## 10. Si la demostración se interrumpe

| Síntoma | Qué revisar y cuándo reanudar |
|---|---|
| `OFFLINE_PREVIEW` o integridad incorrecta | Activa el mismo entorno Kolla, revisa ruta de copia, CSV y perfil. Repite el apartado 7. No edites .sync.json. |
| No llega al menú PXE | Comprueba MAC, puente, interfaz de la semilla y servicio DHCP único. Mira en la semilla `sudo docker logs --tail 60 ironic_dnsmasq` y `sudo docker logs --tail 60 ironic_conductor`. Revisa filtrado DHCP/TFTP y HTTP de Ironic. |
| `wait call-back` prolongado | Comprueba `virsh domstate`, consola gráfica, OVMF y la descarga de IPA. Consulta `./scripts/kolla/system_scope.sh node show demo-deb1 -c provision_state -c last_error`. No arranques otro deploy en paralelo. |
| IPA se queda sin espacio o el host intercambia memoria | Comprueba `free -h` y `df -h` en anfitrión y semilla. Mantén un solo destino y al menos 4096 MiB por destino. |
| `active` pero no se apaga | Espera el cierre del agente. Revisa registro y consola. No uses destroy ni fuerces apagado mientras haya escritura. Una vez apagada y confirmada active, usa `fijar_disco NOMBRE` solo si el XML aún tiene network y hd. |
| No se imprime la huella ED25519 por serie | No aceptes una clave sin verificar. Obtén la huella en consola local por un canal fiable con `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` o inspecciona el huésped apagado por un medio independiente. Compara con `ssh-keygen -lf evidencia/NOMBRE.pub` antes de agregar esa clave al archivo privado. Vuelve a verificar el SO y el arranque en frío. |
| Ubuntu falla en validación | Usa el usuario ubuntu del CSV y las variables del apartado 9.2. El playbook asume Debian 13 si no se sobrescriben. No valides el lote mixto entero con esos valores por defecto. |
| La verificación falla tras escribir el disco | Si el nodo ya es active, diagnostica y repite solo la verificación con el huésped arrancado. No reimplantes, no borres las huellas SSH y no inventes un archivo .ok. |
| Configuración previa de la semilla desconocida | Detente antes de Kolla. No regeneres sus secretos ni destruyas VM para repetir. Usa una semilla nueva y una copia privada nueva para otro ensayo. |

Para repetir desde cero se requieren dominios, MAC, IP y discos libres y una nube de laboratorio coherente. Conserva los resultados del ensayo anterior. No se incluyen órdenes de borrado ni de reinstalación sobre discos existentes.

## 11. Pruebas previas a la ejecución real

| Comprobación | Alcance |
|---|---|
| CSV de ejemplo, sincronización y preflight | Ejecutados sobre una copia temporal sin datos operativos. Un controlador, cuatro destinos e imágenes en proporción 3 a 1. |
| Firmware y definición | Se generaron y validaron los cuatro XML sin definir VM. Se validó también la transformación a arranque desde disco con datos simulados. |
| Instalación por turnos | Se ensayó la secuencia con dobles de prueba para Ironic, libvirt y SSH. No se escribió ningún disco ni se inició ningún equipo. |
| Archivos locales | Las sumas de los dos archivos de IPA y de ambos sistemas coincidieron con el catálogo. |
| Pendiente de ensayo real | Acceso a la semilla, recursos libres, API y contenedores, entrega PXE, huellas por consola, instalación de los dos sistemas y persistencia en frío. |

## Referencias de la presentación

- [README y formato de inventario](../README.md) · [Guía Kolla con Glance e Ironic](GUIA_OPENSTACK_KOLLA.md) · [Controles de instalación](CONTROLES_DE_INSTALACION.md).
- [iDRAC y Redfish](GUIA_SERVIDORES_DELL_IDRAC.md) · [Perfil de BIOS Dell](../openstack/idrac_bios_profile.yml) · [Implementación del chequeo](../scripts/kolla/configure_idrac_bios.py).
- [Catálogo de Glance](../openstack/images.yml) · [Selección y validación del disco](../ansible/roles/ironic/files/fleet.py) · [ConfigDrive y despliegue](../scripts/kolla/deploy_os.sh) · [Verificación del SO](../ansible/playbooks/30-validation/01_verify_os.yml).
- [Prueba KVM previa](PRUEBA_KOLLA_KVM_DEBIAN_13.md) · [Prueba Dell previa](PRUEBA_KOLLA_FISICO_DELL.md). La prueba KVM indica limitaciones de idrac-redfish en esa versión. Una demo virtual no certifica compatibilidad de hardware físico.

## Lanzador del inicio rápido

```bash
# INICIO DEMO
set -eo pipefail
GUIA="$HOME/Escritorio/PruebaSoloDeInstalacion/docs/DEMO_KOLLA_4_VM.md"
bloque_demo() {
  local texto
  texto=$(awk -v tag="# demo: $1" '$0==tag {p=1; next} p && $0=="```" {exit} p {print}' "$GUIA")
  test -n "$texto"
  echo "Paso $1"
  source <(printf '%s\n' "$texto") </dev/null
}
case "$1" in
  crear)
    export LIBVIRT_DEFAULT_URI=qemu:///system
    virsh net-list --name | grep -Fx pxe-net
    test "$(virsh net-dumpxml pxe-net | xmllint --xpath 'count(//dhcp)' -)" = 0
    bloque_demo copia
    bloque_demo sesion
    bloque_demo csv
    sed -i '/^ironic_extra_packages:$/,/^$/c\ironic_extra_packages: []' inventory/lab/group_vars/all/vars.yml
    make check-csv TARGET=lab CSV="$CSV"
    bloque_demo xml
    bloque_demo definir
    echo "Cuatro VM apagadas. Inventario en $NODES_CSV"
    ;;
  instalar)
    bloque_demo sesion
    test -s openstack/secrets/admin-openrc.sh || { echo "Falta el OpenRC del laboratorio en $DEMO/openstack/secrets/"; exit 1; }
    for n in demo-deb1 demo-ubu1 demo-deb2 demo-deb3; do
      test "$(virsh domuuid "$n")" = "$(cat "evidencia/$n.uuid")"
      test "$(virsh domstate "$n")" = "shut off"
    done
    python3 scripts/targets.py lab "$CSV" | diff evidencia/destinos.txt -
    for paso in validar nube confianza imagenes enrolar funciones lote resumen; do
      bloque_demo "$paso"
    done
    ;;
  *) exit 2 ;;
esac
# FIN DEMO
```
