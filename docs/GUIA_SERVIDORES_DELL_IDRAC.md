# Guía 4: Servidores Físicos Dell con iDRAC Enterprise (Redfish + BIOS Desatendida)

> Despliegue **100% Zero-Touch** sobre servidores físicos **Dell PowerEdge con iDRAC 8/9 Enterprise**: la BIOS se configura por Redfish y OpenStack Kolla Ironic enciende los servidores, arranca por PXE, instala el SO desde Glance y reinicia directo a disco local **sin presionar `F12`**. Usa el mismo `TARGET=prod` y `PILOT` en cada fase. Consulta los [controles de instalación](../legacyDocs/CONTROLES_DE_INSTALACION.md).

[← Volver al README principal](../README.md)

> **Prerrequisitos físicos y de red:**
> - **iDRAC 8/9 Enterprise** cableado en la red de gestión OOB con IP fija, **Redfish habilitado** y usuario administrador (`root` o cuenta dedicada con permisos de configuración/encendido).
> - **Controlador PXE (PC semilla)** preparado según la [guía de instalación de la PC semilla](instalacion-pc-semilla.md): >= 6 GB RAM, >= 20 GB libres, sin servicios de Opción 1/2 en puertos `67/69` y alcanzabilidad hacia **ambas redes**: iDRAC OOB (`TCP :443`) y red PXE/datos del switch aislado.
> - **Inventario `inventory/nodes.csv`:** cada servidor destino con `driver=idrac`, su IP de iDRAC en `bmc_ip`, `root_device` (`serial=...` o `wwn=...`; puede iniciarse con un marcador temporal como `serial=PENDIENTE` hasta completar la inspección IPA del Paso 5) y, opcionalmente, `image` de `openstack/images.yml` (ver formato de 17 columnas en `inventory/nodes.example.csv`).
> - **Variables de producción:** `inventory/prod/group_vars/all/vars.yml` con tu red y `pxe_iface` (en redes aisladas sin salida a Internet para los servidores destino, define `ironic_extra_packages: []` para evitar esperas o fallos de APT en `cloud-init`), más credenciales BMC en `.env` (**nunca** escribir contraseñas de iDRAC en `inventory/nodes.csv`).

---

## Paso 1 — Preparar `.venv-kolla`, contraseñas de Kolla y `.env` (BMC)

En tu estación de control, prepara el entorno virtual de Kolla y genera `passwords.yml`:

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

*(En `fish`: `set -gx PATH "$PWD/.venv-kolla/bin" $PATH`.)*

Define las credenciales de iDRAC en `.env` (ignorado en Git):

```bash
cp -n inventory/env.example .env
chmod 600 .env
```

Edita `.env` y completa:

```env
BMC_USERNAME="root"
BMC_PASSWORD="<CONTRASEÑA_IDRAC>"
REDFISH_VERIFY_CA="false"
```

---

## Paso 2 — Validar y sincronizar `inventory/nodes.csv`

Verifica que cada servidor Dell tenga `driver=idrac`, `bmc_ip` y `root_device` válidos, y genera el inventario y los artefactos de Kolla:

```bash
make check-csv TARGET=prod
make sync-inventory TARGET=prod
make kolla-sync TARGET=prod
```

---

## Paso 3 — Reconfigurar BIOS remotamente por Redfish (desatendida)

El perfil declarativo vive en `openstack/idrac_bios_profile.yml` (`BootMode: Uefi`, `SecureBoot: Disabled`, `AcPwrRcvry: On`, `ProcVirtualization: Enabled`, `EmbSata: AhciMode`).

1. **Auditar sin aplicar cambios** *(agrega `PILOT=<ID_1>,<ID_2>` para limitar equipos)*:
   ```bash
   make kolla-bios-check TARGET=prod
   ```
2. **Aplicar atributos BIOS y programar *Dell Config Job* en iDRAC** *(añade `BIOS_FLAGS="--reboot"` para reiniciar automáticamente y ejecutar el job en el POST)*:
   ```bash
   make kolla-bios TARGET=prod BIOS_FLAGS="--reboot"
   ```

Espera a que los servidores completen el reinicio del *Lifecycle Controller* (~2–4 min) y confirma con `make kolla-bios-check TARGET=prod` que no queden diferencias (`[DIFF]`).

---

## Paso 4 — Desplegar OpenStack Kolla y subir imágenes a Glance

Desde tu estación de control, libera primero los puertos DHCP/TFTP/HTTP en la PC semilla, despliega OpenStack Kolla, copia `admin-openrc.sh` desde `openstack/secrets/runtime/` (ruta requerida por `kolla-images`, `kolla-enroll` y `kolla-deploy-os`) y sube las imágenes a Glance:

```bash
ssh <USUARIO>@<IP_SEMILLA> "sudo systemctl disable --now dnsmasq nginx ironic-conductor debian-netboot-dhcp debian-netboot-http 2>/dev/null || true"
make kolla-deploy TARGET=prod
cp openstack/secrets/runtime/admin-openrc.sh openstack/secrets/admin-openrc.sh && chmod 600 openstack/secrets/admin-openrc.sh
source openstack/secrets/admin-openrc.sh
make kolla-images TARGET=prod
```

*(Si la PC semilla usa Debian 13 con Docker preinstalado, instala `python3-docker` y `python3-dbus` en la semilla y reemplaza `make kolla-deploy TARGET=prod` por `make check-kolla-target TARGET=prod && ./scripts/kolla/deploy_kolla.sh --skip-bootstrap`.)*

Confirma que los contenedores estén **`Up`** y las imágenes (`ipa-kernel`, `ipa-initramfs` y tus SO) queden **`active`**:

```bash
openstack image list
```

---

## Paso 5 — Enrolar e inspeccionar discos con IPA (`root_device` obligatorio en `prod`)

> **Obligatorio en producción (`TARGET=prod`):** `fleet.py` bloquea el despliegue si `root_device` no usa `serial=<VALOR>` o `wwn=<VALOR>` o si Ironic no tiene el inventario de inspección IPA coincidiendo con **exactamente un disco** (evitando sobrescribir discos equivocados).

En OpenStack Kolla 2025.1, Ironic requiere ámbito de sistema (`OS_SYSTEM_SCOPE=all`), por lo que todos los comandos baremetal manuales deben ejecutarse con `./scripts/kolla/system_scope.sh` para evitar `403 Forbidden`.

1. **Enrolar los servidores Dell** en Kolla Ironic (`driver=idrac` con `bios_interface=idrac-redfish`; agrega `PILOT=<NODO>` si trabajas por piloto o sublote):
   ```bash
   make kolla-enroll TARGET=prod
   ./scripts/kolla/system_scope.sh node list
   ```
2. **Pasar cada servidor a `manageable` y lanzar la inspección IPA** *(con `driver=idrac`, Ironic enciende el servidor por Redfish, arranca IPA sin tocar `F12`, guarda el inventario de hardware y devuelve el nodo a `manageable`)*:
   ```bash
   ./scripts/kolla/system_scope.sh node manage <NODO>
   ./scripts/kolla/system_scope.sh node inspect <NODO>
   ./scripts/kolla/system_scope.sh node show <NODO> -c provision_state -c last_error
   ```
3. **Consultar el `serial` / `wwn` real del disco o Virtual Disk** reportado por IPA una vez que `<NODO>` regrese a `manageable`:
   ```bash
   ./scripts/kolla/system_scope.sh node inventory save <NODO> | python3 -c '
   import json, sys
   data = json.load(sys.stdin)
   for d in data.get("inventory", data).get("disks", []):
       print(d.get("name"), "serial=" + str(d.get("serial")), "wwn=" + str(d.get("wwn")), d.get("size"))
   '
   ```
4. **Actualizar `root_device` en `inventory/nodes.csv`** con el `serial=<VALOR>` o `wwn=<VALOR>` exacto, resincronizar y re-enrolar para aplicar `properties.root_device` y pasar el servidor a **`available`**:
   ```bash
   make check-csv TARGET=prod
   make sync-inventory TARGET=prod
   make kolla-sync TARGET=prod
   make kolla-enroll TARGET=prod
   ./scripts/kolla/system_scope.sh node show <NODO> -c provision_state -c properties
   ```

---

## Paso 6 — Desplegar SO Zero-Touch (sin tocar `F12`)

Con los servidores inspeccionados y en estado **`available`**, lanza el despliegue masivo *(agrega `PILOT=<ID_1>,<ID_2>` si despliegas por piloto o lote)*:

```bash
make kolla-deploy-os TARGET=prod
```

A partir de aquí el flujo es **100% automático**: Ironic enciende cada servidor vía Redfish, fija el arranque PXE de una sola vez, descarga IPA, estampa la imagen de Glance en `root_device`, cambia el arranque al disco local/RAID y reinicia el servidor.

Monitorea hasta que todos pasen a **`active`** (~3–5 min):

```bash
./scripts/kolla/system_scope.sh node list
```

---

## Paso 7 — Verificar instalación

Cuando todos los servidores aparezcan en **`active`** y hayan arrancado desde su disco local (~30–60 s tras el reinicio), valida servicios y acceso SSH:

```bash
source openstack/secrets/admin-openrc.sh
make verify-os TARGET=prod VERIFY_MODE=kolla
```

Si termina con **`failed=0`** y **`unreachable=0`**, los servidores Dell quedaron instalados y listos.

---

## Si algo falla

- **Timeout o conexión rechazada al iDRAC (`TCP :443`):** verifica ruteo y firewall desde la estación de control y desde la semilla hacia la subred OOB (`curl -sk https://<BMC_IP>/redfish/v1/`).
- **Error TLS / certificado autofirmado:** confirma `REDFISH_VERIFY_CA="false"` en `.env`, vuelve a correr `make kolla-sync TARGET=prod` y re-enrola con `make kolla-enroll TARGET=prod`.
- **Disco no encontrado con controladora Dell PERC (RAID):** crea el *Virtual Disk* en iDRAC/PERC antes del despliegue (o cambia la controladora a modo HBA/Non-RAID) y valida que `root_device` (`serial=...` o `wwn=...`) coincida con el disco expuesto por IPA en el Paso 5.
- **Aviso RBAC en `--no-automated-clean` durante `kolla-enroll`:** es benigno; `automated_clean = false` ya está fijado globalmente en `openstack/config/ironic.conf`. Si iDRAC rechaza operaciones Redfish con `403`, verifica que `BMC_USERNAME` tenga rol *Administrator* en iDRAC.
- **El *Config Job* de BIOS queda `Scheduled`:** el servidor no se reinició tras el `PATCH`; relanza con `BIOS_FLAGS="--reboot"` o reinicia el servidor desde iDRAC para que el *Lifecycle Controller* aplique los cambios.
- **Reinstalar un servidor específico:** con `admin-openrc.sh` cargado ejecuta `./scripts/kolla/system_scope.sh node undeploy <HOSTNAME>` y repite `make kolla-deploy-os TARGET=prod PILOT=<ID_DESTINO>`.
