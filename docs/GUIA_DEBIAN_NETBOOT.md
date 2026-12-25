# Instalación de Debian 13 con Netboot y Preseed

Despliega Debian 13 de forma masiva y desatendida sobre PCs físicas mediante arranque por red (PXE/iPXE) y archivo de respuestas automáticas (Preseed) desde tu PC semilla.

**Tiempo aproximado:** 15–20 min · **Sistema:** Linux (PC semilla con Debian 13, estación de control Linux y PCs físicas destino)

## Requisitos

- [ ] Haber completado la preparación base del [README principal](../README.md) (`inventory/nodes.csv` lleno con IP estática por destino, `inventory/prod/group_vars/all/vars.yml` configurado con tu red y `pxe_iface`, y BIOS de las PCs destino con disco local 1.º y **Secure Boot** desactivado).
- [ ] Tener la **PC semilla** lista siguiendo la [guía de instalación de la PC semilla](instalacion-pc-semilla.md) y **prendida** durante todo el proceso (sin Ironic ni Kolla activos en los puertos `67/69`).
- [ ] Mantener las **PCs físicas destino apagadas** hasta el Paso 5 y con salida a un mirror de Debian y DNS.
- [ ] Conocer el `disk_id` (identificador exacto en `/dev/disk/by-id`) del disco destino de cada equipo en producción.
- [ ] Revisar los [controles de instalación](../legacyDocs/CONTROLES_DE_INSTALACION.md) y usar el **mismo `PILOT`** en todas las fases del despliegue.

## Pasos

### 1. Prepara los artefactos Netboot e iPXE

En tu estación de control Linux, descarga el núcleo (`linux`) y la imagen inicial (`initrd.gz`) oficiales de Debian 13 (*trixie*), clona iPXE (el cargador de arranque por red) en el commit fijado y compila los binarios en `artifacts/debian-netboot/`:

```bash
mkdir -p /tmp/debian13-netboot
curl -fsSL https://deb.debian.org/debian/dists/trixie/main/installer-amd64/current/images/netboot/debian-installer/amd64/linux -o /tmp/debian13-netboot/linux
curl -fsSL https://deb.debian.org/debian/dists/trixie/main/installer-amd64/current/images/netboot/debian-installer/amd64/initrd.gz -o /tmp/debian13-netboot/initrd.gz
git init /tmp/ipxe-src && git -C /tmp/ipxe-src remote add origin https://github.com/ipxe/ipxe.git
git -C /tmp/ipxe-src fetch --depth 1 origin 582852868c6a68db138cd5c99719b8395ce24686
bash network/ipxe/debian-netboot/prepare-artifacts.sh /tmp/debian13-netboot /tmp/ipxe-src
```

*(Si Debian actualizó los hashes upstream, valida `linux` e `initrd.gz` contra el `SHA256SUMS` oficial de Debian y pasa ese manifiesto de 2 líneas como 4.º argumento: `bash network/ipxe/debian-netboot/prepare-artifacts.sh /tmp/debian13-netboot /tmp/ipxe-src artifacts/debian-netboot /tmp/debian13-netboot/debian13.sha256`.)*

**Deberías ver:** El script termina sin errores y genera `linux`, `initrd.gz`, `undionly.kpxe`, `snponly.efi` y `SHA256SUMS` dentro de `artifacts/debian-netboot/`.

### 2. Verifica la PC semilla y libera los puertos DHCP/TFTP

> **Advertencia:** Este paso detiene y deshabilita `dnsmasq`, `nginx` e `ironic-conductor` en la PC semilla para liberar los puertos `UDP 67/69`.

Desde tu estación de control, comprueba el acceso SSH, los permisos `sudo` sin contraseña y libera los puertos de arranque por red en la PC semilla:

```bash
ssh <USUARIO>@<IP_SEMILLA> "ip -br a && sudo -n true && echo SUDO_OK"
ssh <USUARIO>@<IP_SEMILLA> "sudo systemctl disable --now dnsmasq nginx ironic-conductor 2>/dev/null || true"
```

Confirma que la interfaz conectada al switch aislado coincida con `pxe_iface` en `inventory/prod/group_vars/all/vars.yml`.

**Deberías ver:** `SUDO_OK` al final de la primera salida y la interfaz PXE en estado `UP` con su IP estática.

### 3. Configura los destinos y sincroniza el inventario

> **Advertencia:** Verifica el `disk_id` exacto de cada PC destino antes de continuar; el instalador borrará y particionará el disco indicado.

Copia la plantilla de configuración Netboot en el inventario de producción:

```bash
cp inventory/netboot.example.yml inventory/prod/group_vars/all/netboot.yml
```

Edita `inventory/prod/group_vars/all/netboot.yml` y define la llave SSH pública y cada PC destino con su disco, su `disk_id` (nombre exacto en `/dev/disk/by-id`, sin la ruta) y un identificador único de intento (`attempt`):

```yaml
debian_netboot_public_key_file: "{{ lookup('env', 'HOME') }}/.ssh/id_ed25519.pub"
debian_netboot_targets:
  <ID_DESTINO>:
    disk: /dev/sda
    disk_id: "<ENLACE_EN_DEV_DISK_BY_ID>"
    attempt: "netboot-01"
```

Valida el archivo CSV y sincroniza el inventario *(añade `CSV_FLAGS=--allow-low-spec` si los equipos tienen menos de 4 GB de RAM)*:

```bash
make check-csv TARGET=prod CSV_FLAGS=--allow-low-spec
make sync-inventory TARGET=prod CSV_FLAGS=--allow-low-spec
```

**Deberías ver:** La validación del CSV aprobada y la generación del inventario de producción sin errores.

![Salida de validación y sincronización del inventario CSV](img/debian-netboot/01-inventario-netboot.png)

### 4. Despliega el servidor Netboot en la PC semilla

> **Advertencia:** Mantén todas las PCs físicas destino **apagadas** durante este paso para evitar arranques prematuros por red.

Aprovisiona los servicios DHCP/TFTP y HTTP de Debian Netboot en la PC semilla:

```bash
make netboot TARGET=prod
```

Confirma que ambos servicios queden activos (`UDP 67/69` y `TCP 8088`):

```bash
ssh <USUARIO>@<IP_SEMILLA> "sudo systemctl is-active debian-netboot-dhcp debian-netboot-http"
```

**Deberías ver:** El playbook termina con `failed=0` y la verificación devuelve `active` para `debian-netboot-dhcp` y `active` para `debian-netboot-http`.

![Despliegue de make netboot y servicios debian-netboot activos](img/debian-netboot/02-servicios-netboot.png)

### 5. Enciende las PCs físicas destino

> **Advertencia:** Al arrancar por red, cada equipo aprobado iniciará la instalación desatendida y borrará el disco configurado en `netboot.yml`. Usa el mismo `PILOT` acordado para el lote.

Enciende los equipos del lote usando uno de estos dos métodos:

- **Por red (Wake-on-LAN desde la PC semilla):**
  ```bash
  ssh <USUARIO>@<IP_SEMILLA> "wakeonlan <MAC_1> <MAC_2>"
  ```
- **Manual:** enciende cada PC y presiona **F12 > UEFI PXE IPv4** *(un solo arranque por red; al reiniciar entrará directo al disco)*.

**Deberías ver:** Cada equipo obtiene IP por DHCP, descarga el instalador de Debian 13 por red y avanza de forma automática por la pantalla de instalación del sistema base.

![Instalación desatendida de Debian 13 por red](img/debian-netboot/03-arranque-ipxe-preseed.png)

### 6. Monitorea el progreso hasta el reinicio

Sigue los registros en vivo desde la PC semilla durante la instalación (~7–12 min):

```bash
ssh <USUARIO>@<IP_SEMILLA> "sudo journalctl -u debian-netboot-dhcp -u debian-netboot-http -f"
```

El permiso `attempt` es de un solo disparo: se consume al iniciar la instalación. Al terminar y reiniciar, si un equipo consulta PXE nuevamente recibe `LOCAL_BOOT` y arranca desde su disco sin reinstalar.

**Deberías ver:** En los registros de `debian-netboot-http`, las peticiones `GET /install/<MAC>`, `GET /debian13/linux`, `GET /debian13/initrd.gz`, `GET /preseed/<MAC>/netboot-01` y, tras el reinicio, `LOCAL_BOOT` y la pantalla de inicio de sesión de Debian 13 en cada equipo.

![Registros HTTP de instalación y respuesta LOCAL_BOOT tras el reinicio](img/debian-netboot/04-logs-netboot-http.png)

![Consola de inicio de sesión de Debian 13 recién instalado](img/debian-netboot/05-debian-instalado-consola.png)

## Verificar

Espera ~30 segundos después de que las PCs arranquen desde su disco local y ejecuta la verificación automática desde tu estación de control:

```bash
make verify-os TARGET=prod VERIFY_MODE=netboot
```

*(Para limitar la comprobación a un lote específico, agrega `PILOT=<ID_1>,<ID_2>`.)*

**Deberías ver:** El resumen `PLAY RECAP` con **`failed=0`** y **`unreachable=0`**, confirmando que todas las PCs quedaron instaladas con Debian 13 y accesibles por SSH.

![Resultado exitoso de make verify-os en modo netboot](img/debian-netboot/06-verify-os-netboot.png)

## Problemas comunes

| Problema | Solución |
| :--- | :--- |
| Error de checksum en `prepare-artifacts.sh` | Debian Trixie actualizó `linux` o `initrd.gz` upstream. Verifica ambos archivos contra el `SHA256SUMS` oficial de Debian y pasa el manifiesto de 2 líneas como 4.º argumento del script. |
| Una PC no toma IP en PXE o los puertos `67/69` están ocupados | Detén los servicios de Ironic/Kolla en la PC semilla (`sudo systemctl disable --now dnsmasq nginx ironic-conductor`) y revisa `ssh <USUARIO>@<IP_SEMILLA> "sudo journalctl -u debian-netboot-dhcp -n 30 --no-pager"`. |
| Error de firma al arrancar por PXE | Entra a la BIOS (**F2**) en la PC destino y desactiva **Secure Boot**. |
| La PC se detiene en el menú UEFI o vuelve a PXE tras reiniciar | La BIOS tiene arranque por red antes que el disco. Coloca el disco local 1.º en el orden de arranque y usa **F12 > UEFI PXE IPv4** para arrancar por red una sola vez. |
| Necesitas reinstalar una PC específica | Cada `attempt` es de un solo disparo. Cambia `attempt` a un valor nuevo en `inventory/prod/group_vars/all/netboot.yml` (por ejemplo, `netboot-02`) y ejecuta de nuevo `make netboot TARGET=prod`. |

## Desinstalar

Si terminaste el despliegue o vas a cambiar a otro método de instalación, detén y deshabilita los servicios de Debian Netboot en la PC semilla:

```bash
ssh <USUARIO>@<IP_SEMILLA> "sudo systemctl disable --now debian-netboot-dhcp debian-netboot-http"
```
