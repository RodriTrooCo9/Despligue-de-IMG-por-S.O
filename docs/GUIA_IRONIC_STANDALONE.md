# Instalación de OpenStack Ironic Standalone

Despliega Debian 13 de forma masiva y desatendida sobre PCs físicas mediante PXE, HTTPBoot y OpenStack Ironic Standalone desde tu PC semilla.

**Tiempo aproximado:** 15–20 min · **Sistema:** Linux (PC semilla con Debian 13, estación de control Linux y PCs físicas destino)

## Requisitos

- [ ] Haber completado la preparación base del [README principal](../README.md) (`inventory/nodes.csv` lleno, `inventory/prod/group_vars/all/vars.yml` configurado con tu red y `pxe_iface`, y BIOS de las PCs destino en UEFI sin Secure Boot).
- [ ] Tener la **PC semilla** lista siguiendo la [guía de instalación de la PC semilla](instalacion-pc-semilla.md) y **prendida** durante todo el proceso.
- [ ] Mantener las **PCs físicas destino apagadas** hasta el Paso 6, cada una con **al menos 4 GB de RAM** (el agente de despliegue IPA descomprime la imagen en memoria).
- [ ] Revisar los [controles de instalación](../legacyDocs/CONTROLES_DE_INSTALACION.md) y usar el **mismo `PILOT`** en todas las fases del despliegue.
- [ ] *(Solo redes sin acceso a repositorios APT)* Definir `ironic_extra_packages: []` en `inventory/prod/group_vars/all/vars.yml` si la imagen ya incluye Python y SSH (el config-drive omitirá la lista de paquetes y desactivará la actualización de índices; si requieres paquetes adicionales, proporciona acceso a un repositorio antes de instalar).

## Pasos

### 1. Verifica la conexión a la PC semilla

Desde tu estación de control Linux, comprueba el acceso SSH, los permisos `sudo` sin contraseña y las interfaces de red de la PC semilla:

```bash
ssh <USUARIO>@<IP_SEMILLA> "ip -br a && sudo -n true && echo SUDO_OK"
```

Confirma que la interfaz conectada al switch aislado coincida con `pxe_iface` en `inventory/prod/group_vars/all/vars.yml`.

**Deberías ver:** `SUDO_OK` al final de la salida y la interfaz PXE en estado `UP` con su IP estática.

### 2. Genera el inventario desde `inventory/nodes.csv`

En la raíz del repositorio en tu estación de control, valida el archivo CSV y sincroniza el inventario de producción:

```bash
make check-csv TARGET=prod
make sync-inventory TARGET=prod
```

**Deberías ver:** La validación del CSV aprobada y la generación de `inventory/prod/generated.yml` sin errores.

![Salida de validación y sincronización del inventario CSV](img/ironic-standalone/01-inventario-csv.png)

### 3. Configura PXE e Ironic Standalone en la PC semilla

> **Advertencia:** Mantén todas las PCs físicas destino **apagadas** durante este paso para evitar arranques prematuros por red.

Aprovisiona los servicios PXE (`dnsmasq` y Nginx HTTPBoot) y levanta OpenStack Ironic Standalone con los nodos enrolados:

```bash
make pxe TARGET=prod
make ironic TARGET=prod
```

*(Si prefieres ejecutar todo por etapas, recuerda mantener `TARGET=prod` y el mismo `PILOT` en `make pxe`, `make ironic` y `make deploy-os`.)*

**Deberías ver:** Ambos playbooks terminan con `failed=0`, dejando activos `dnsmasq`, `nginx` e `ironic-conductor` en la PC semilla.

### 4. Comprueba la inspección previa del disco en cada nodo

> **Advertencia:** El primer despliegue físico necesita una inspección previa del disco para evitar sobrescribir el dispositivo equivocado. Si falta la inspección o no coincide el número de serie o WWN del disco, detén el proceso y revisa los [controles de instalación](../legacyDocs/CONTROLES_DE_INSTALACION.md).

Verifica que cada PC destino tenga una inspección reciente accesible y que coincida el número de serie o WWN del disco (para la primera inspección se requiere un arranque previo de IPA, el agente temporal que lee el hardware):

```bash
ssh <USUARIO>@<IP_SEMILLA> "sudo OS_AUTH_TYPE=none OS_ENDPOINT=http://<PXE_IP>:6385 baremetal node inventory save <HOSTNAME>"
```

**Deberías ver:** La salida JSON del inventario del nodo con el disco destino y su número de serie o WWN coincidente.

### 5. Lanza el despliegue y confirma el estado `wait call-back`

> **Advertencia:** Ejecuta este comando solo para el lote aprobado (mismo `PILOT`). El despliegue borrará y escribirá el disco destino de los equipos seleccionados.

Inicia el despliegue desde tu estación de control. El comando espera hasta 30 minutos a que los equipos lleguen a `active`; mientras queda en espera, abre una segunda terminal para continuar:

```bash
make deploy-os TARGET=prod
```

En la segunda terminal, confirma que todas las PCs del lote aparezcan en estado **`wait call-back`** (esperando arranque por red):

```bash
ssh <USUARIO>@<IP_SEMILLA> "sudo OS_AUTH_TYPE=none OS_ENDPOINT=http://<PXE_IP>:6385 baremetal node list"
```

**Deberías ver:** Todos los nodos listados con `Provisioning State` en `wait call-back`.

![Nodos en estado wait call-back en OpenStack Ironic](img/ironic-standalone/02-ironic-wait-callback.png)

### 6. Enciende las PCs físicas destino

Enciende los equipos del lote usando uno de estos dos métodos:

- **Por red (Wake-on-LAN desde la PC semilla):**
  ```bash
  ssh <USUARIO>@<IP_SEMILLA> "wakeonlan <MAC_1> <MAC_2>"
  ```
- **Manual:** enciende cada PC y presiona **F12 > UEFI PXE IPv4** *(si el disco está vacío, entrará sola a PXE)*.

**Deberías ver:** Cada equipo obtiene IP por DHCP, carga `ipxe.efi` y `boot.ipxe` por HTTPBoot y descarga `deploy_kernel` y `deploy_ramdisk` de IPA.

![Arranque UEFI PXE descargando IPA por HTTPBoot](img/ironic-standalone/03-arranque-pxe-ipa.png)

### 7. Monitorea el aprovisionamiento hasta el estado `active`

Consulta el estado de los nodos cada ~30 segundos hasta que terminen de escribir Debian 13 en disco (~2–4 min):

```bash
ssh <USUARIO>@<IP_SEMILLA> "sudo OS_AUTH_TYPE=none OS_ENDPOINT=http://<PXE_IP>:6385 baremetal node list"
```

Al pasar a **`active`**, cada PC reinicia sola directamente desde su SSD.

**Deberías ver:** Todos los nodos en estado `active` en la tabla de Ironic y, tras el reinicio automático (~30 s), la pantalla de inicio de sesión de Debian 13 en la consola de cada equipo.

![Nodos en estado active tras completar el despliegue](img/ironic-standalone/04-ironic-active.png)

![Consola de inicio de sesión de Debian 13 recién instalado](img/ironic-standalone/05-debian-instalado-consola.png)

## Verificar

Espera ~30 segundos después de que todas las PCs pasen a `active` y ejecuta la verificación automática desde tu estación de control:

```bash
make verify-os TARGET=prod
```

**Deberías ver:** El resumen `PLAY RECAP` con **`failed=0`** y **`unreachable=0`** en todos los equipos, confirmando SSH, identidad de red y Debian 13 operativo.

![Resultado exitoso de make verify-os](img/ironic-standalone/06-verify-os.png)

## Problemas comunes

| Problema | Solución |
| :--- | :--- |
| Una PC destino no toma IP en PXE | Revisa los registros de `dnsmasq` en la PC semilla: `ssh <USUARIO>@<IP_SEMILLA> "sudo journalctl -u dnsmasq -n 30 --no-pager"`. |
| Error de firma al arrancar por PXE | Entra a la BIOS (**F2**) en la PC destino y desactiva **Secure Boot**. |
| Error `No space left on device` durante el despliegue | La PC destino tiene menos de 4 GB de RAM. Usa la [Guía 2: Debian Netboot](GUIA_DEBIAN_NETBOOT.md). |
| Falla la instalación de paquetes en una red sin acceso a APT | Configura `ironic_extra_packages: []` en `inventory/prod/group_vars/all/vars.yml` si la imagen ya incluye Python y SSH (omite paquetes extra y desactiva la actualización de índices). Si necesitas paquetes adicionales, habilita acceso a un repositorio antes de instalar. |
| Actualización del digest de Metal3 con base de datos existente | Ironic guarda su base en `/var/lib/ironic/db/ironic.sqlite` de la PC semilla y define `IRONIC_SKIP_DBSYNC=true` cuando el archivo ya contiene datos para impedir que la imagen probada lo sustituya al arrancar (el arranque con una base existente omite la migración automática). Antes de cambiar el digest de Metal3, guarda una copia consistente de la base y prueba la migración de esquema y la recuperación en una controladora aislada. |

## Desinstalar

### Reinstalar o liberar una PC física específica

1. En la PC semilla, retira el despliegue del nodo indicado:
   ```bash
   ssh <USUARIO>@<IP_SEMILLA> "sudo OS_AUTH_TYPE=none OS_ENDPOINT=http://<PXE_IP>:6385 baremetal node undeploy <HOSTNAME>"
   ```
2. Cuando vuelva a `available`, relanza el despliegue únicamente para ese equipo sustituyendo su identificador:
   ```bash
   make deploy-os TARGET=prod PILOT=<ID_DEL_DESTINO>
   ```

### Detener Ironic Standalone y PXE en la PC semilla

Si vas a cambiar de método de instalación o desactivar el servicio en la PC semilla:

```bash
ssh <USUARIO>@<IP_SEMILLA> "sudo systemctl disable --now ironic-conductor dnsmasq nginx"
```
