# Guía Completa: Instalación Masiva de Sistemas Operativos (OpenStack Ironic / Bifrost / PXE)

Lee los [controles de instalación](CONTROLES_DE_INSTALACION.md) antes del piloto. Esta guía describe cómo desplegar **Debian 13 (`trixie`)** de forma masiva y paralela mediante **dnsmasq + iPXE + Nginx + OpenStack Ironic Standalone**, tanto en **laboratorio QEMU/KVM (`libvirt`)** como en **PCs físicas Dell OptiPlex 3020M**.

---

## 1. Arquitectura de aprovisionamiento

```mermaid
flowchart LR
    Host["PC de Administración (Ansible / libvirt)"]
    Ctrl["Controlador PXE + Ironic (node-03)\ndnsmasq (:67/:69) + Nginx (:8089) + Ironic (:6385)"]
    Targets["Nodos Destino (pxe_targets)\nnode-01, node-02, node-04..node-08"]
    Host -- "SSH / Ansible" --> Ctrl
    Ctrl -- "Red aislada PXE (DHCP/TFTP/HTTP/IPA)" --> Targets
```

---

## 2. Flujo paso a paso en Laboratorio QEMU/KVM

### Paso 1. Crear red aislada `pxe-net` (SIN DHCP) y reglas `ufw`
En sistemas como CachyOS, Arch o Ubuntu, `ufw` bloquea silenciosamente DNS/TCP de redes virtuales si no se permiten los bridges `virbr0` y `virbr-pxe2`. El script lo resuelve automáticamente:

```bash
make lab-net
```

### Paso 2. Configurar acceso SSH al controlador (`node-03`)
Asegúrate de que tu VM controladora (`node-03`) tenga Debian 13, acceso SSH con llave y `sudo NOPASSWD`, además de una segunda interfaz en `pxe-net` con IP estática `192.168.73.2/24` (sin `gateway` en esa interfaz):

```bash
./scripts/bootstrap/setup_keys.sh debian@192.168.122.46
ansible node-03 -m ping
```

### Paso 3. Ajustar inventario y variables
Edita solo estos archivos si cambian IPs, MACs o interfaz (`enp7s0`):
- `inventory/lab/generated.yml`
- `inventory/lab/group_vars/all/vars.yml`
- `inventory/nodes.csv`

### Paso 4. Desplegar controlador PXE + OpenStack Ironic Standalone
```bash
make pxe        # Instala y configura dnsmasq, iPXE y Nginx :8089
make ironic     # Instala Podman, descarga IPA + Debian 13 qcow2, levanta Ironic :6385 y enrola nodos
make deploy-os  # Transiciona nodos (manage -> --no-automated-clean -> provide), genera config-drive y lanza deploy
```

Al terminar `make deploy-os`, todos los nodos destino deben aparecer en estado **`wait call-back`**.

### Paso 5. Crear y encender las VMs destino por PXE en paralelo
```bash
make lab-vms
```
> **Requisitos obligatorios verificados:**
> - **4096 MB (4 GB) de RAM mínimo** por VM destino (IPA descomprime ~1.45 GB en RAM + imagen `qcow2`).
> - **UEFI sin Secure Boot** (`OVMF_CODE.4m.fd` en Arch/CachyOS o `OVMF_CODE_4M.fd` en Debian/Ubuntu).

### Paso 6. Monitorear la instalación en vivo
En el controlador (`ssh debian@192.168.122.46`):
```bash
export OS_AUTH_TYPE=none OS_ENDPOINT=http://192.168.73.2:6385
watch -n5 'baremetal node list'
```
Secuencia esperada: `wait call-back` → `deploying` → **`active`** (~3 minutos). Al llegar a `active`, IPA apaga las VMs.

### Paso 7. Arrancar desde disco y verificar SSH + Ansible
```bash
make lab-boot-disk
# Esperar ~20 segundos al primer arranque de cloud-init
make verify-os
```

---

## 3. Preparación de BIOS en PCs físicas Dell OptiPlex 3020M

En PCs físicas Dell OptiPlex 3020M (sin BMC/iDRAC/Redfish), configura cada equipo **una sola vez** antes del despliegue:

### Opción A — Configuración manual (`F2`)
| Sección BIOS (`F2`) | Parámetro | Valor obligatorio |
| :--- | :--- | :--- |
| `General → Boot Sequence` | `Boot List Option` | **`UEFI`** *(SSD 1.º, NIC marcada `[X]` para `F12`)* |
| `General → Advanced Boot Options` | `Enable Legacy Option ROMs` | Desmarcado *(marcar solo si la BIOS oculta la NIC en UEFI)* |
| `System Configuration → Integrated NIC` | `Integrated NIC` | **`Enabled w/PXE`** |
| `System Configuration → SATA Operation` | `SATA Operation` | **`AHCI`** *(nunca `RAID On`)* |
| `Secure Boot` | `Secure Boot Enable` | **`Disabled`** |
| `Power Management` | `Deep Sleep Control` | **`Disabled`** |
| `Power Management` | `Wake on LAN` | **`LAN Only`** *(o `LAN with PXE Boot`)* |
| `Power Management` | `AC Recovery` | **`Power On`** |
| `POST Behavior` | `Fastboot` | **`Thorough`** |
| `POST Behavior` | `Keyboard Errors` | **`Disabled`** |

Guardar siempre con **`Apply` → `Exit`**.
- **Nota de hardware:** Si una Dell 3020M pierde los cambios al desconectarla de la corriente, reemplaza la pila CMOS **`CR2032`**.
- **Nota de migración Legacy → UEFI:** Al pasar de Legacy a UEFI, un disco instalado previamente en Legacy dejará de arrancar hasta que lo reinstales por PXE en UEFI (`F12` → `UEFI PXE IPv4`).

### Opción B — Automatizada con `cctk` y `efibootmgr` (si ya tiene Linux o USB Live)
```bash
sudo /opt/dell/dcc/cctk --embnic1=onpxe --embsataraid=ahci --secureboot=disable \
  --deepsleepctrl=disable --wakeonlan=lanonly --acpwrrcvry=on --fastboot=thorough
sudo efibootmgr -v
sudo efibootmgr -n <BootXXXX_NIC_PXE>
sudo reboot
```

---

## 4. Troubleshooting rápido

| Síntoma | Causa probable | Solución |
| :--- | :--- | :--- |
| `apt` o DNS colgado en controlador con `ping` OK | `ufw` activo bloqueando tráfico de bridges libvirt | Ejecutar `make lab-net` (aplica reglas `ufw` en `virbr0` y `virbr-pxe2`) |
| `deploy failed`: `[Errno 28] No space left on device` | VM destino con menos de 4096 MB de RAM | Subir VM a 4096 MB de RAM y relanzar `make deploy-os` |
| `Access denied` / Secure Boot violation | Firmware OVMF con Secure Boot activo | Usar `OVMF_CODE.4m.fd` / `OVMF_CODE_4M.fd` sin Secure Boot |
| `No DHCP offers` / `PXE-E16` | Interfaz `pxe_iface` incorrecta o `pxe_allowed_mac_prefix` no coincide | Verificar `journalctl -u dnsmasq` y `vars.yml` |
| Nodo atascado en `clean wait` | `provide` lanzó limpieza sin nodo encendido | `baremetal node abort <n>` → `manage` → `set --no-automated-clean` → `provide` |
| `Missing are: ['instance_info.image_source']` | `undeploy` borra `instance_info` | Ejecutar `make deploy-os` (re-aplica `instance_info` y relanza `deploy`) |
