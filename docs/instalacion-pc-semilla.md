# Instalación de la PC semilla (Debian 13 Trixie)

Prepara una PC física con Debian 13 e IP estática como controlador PXE, lista para ejecutar cualquiera de las 4 guías de despliegue masivo del repositorio.

**Tiempo aproximado:** 35 min · **Sistema:** Linux (Debian 13 Trixie en la PC semilla y estación de control Linux)

## Requisitos

- [ ] Una PC física dedicada como semilla con **>= 6 GB de RAM** (mínimo para OpenStack Kolla; >= 2 GB para Debian Netboot) y **>= 20 GB libres** en disco.
- [ ] Dos interfaces de red en la PC semilla: una para gestión/Internet y otra conectada al **switch físico aislado** de la red PXE (sin otro servidor DHCP activo).
- [ ] Un USB booteable con la imagen oficial `netinst` de Debian 13 (`trixie`) descargada desde [debian.org/distrib](https://www.debian.org/distrib/).
- [ ] Una estación de control Linux con este repositorio clonado y `git`, `python3`, `ansible-playbook`, `make` y `ssh` instalados.
- [ ] Acceso físico inicial (teclado y monitor) en la PC semilla y permisos de administrador (`root` / `sudo`).

## Pasos

### 1. Instala Debian 13 mínimo en la PC semilla

> **Advertencia:** Esta instalación borra el disco seleccionado en la PC semilla. Haz respaldo si el equipo tiene datos previos.

1. Arranca la PC semilla desde el USB de Debian 13 y elige **Install** (o **Graphical install**).
2. Asigna el nombre de equipo `pxe-controller` y el dominio `baremetal.local`.
3. Crea el usuario administrador `debian` (deja vacía la contraseña de `root` si quieres que el instalador configure `sudo` automáticamente, o define una contraseña de `root` e instala `sudo` en el paso siguiente).
4. En **Selección de programas**, desmarca todos los entornos de escritorio y marca únicamente **Servidor SSH** y **Utilidades estándar del sistema**.
5. Finaliza la instalación, retira el USB y reinicia.

**Deberías ver:** La pantalla de inicio de sesión en consola de texto (`pxe-controller login:`).

### 2. Identifica las interfaces de red en la PC semilla

Inicia sesión en la consola local de la PC semilla y lista los nombres de tus tarjetas de red:

```bash
ip -br link
```

Anota qué interfaz va hacia la red de gestión/Internet (ejemplo: `enp1s0`) y cuál va hacia el switch PXE aislado (ejemplo: `enp2s0`, con MAC ejemplo `00:00:00:00:00:03`).

**Deberías ver:** Una línea por tarjeta con su nombre, estado (`UP` o `DOWN`) y dirección MAC de 6 octetos.

### 3. Configura IP estática en la red PXE y en la red de gestión

> **Advertencia:** No pongas `gateway` en la interfaz PXE aislada (`enp2s0`). Si defines dos puertas de enlace predeterminadas, la PC semilla perderá la ruta correcta hacia Internet o hacia la estación de control.

Edita `/etc/network/interfaces` en la PC semilla (reemplaza `enp1s0`, `enp2s0` y las IPs por las de tu red si cambian):

```bash
sudo tee /etc/network/interfaces >/dev/null <<'EOF'
source /etc/network/interfaces.d/*

auto lo
iface lo inet loopback

# Interfaz de gestión e Internet (reemplaza enp1s0 y el gateway por los de tu red)
auto enp1s0
iface enp1s0 inet static
    address 192.168.1.30/24
    gateway 192.168.1.1
    dns-nameservers 1.1.1.1

# Interfaz PXE aislada (sin gateway por defecto)
auto enp2s0
iface enp2s0 inet static
    address 10.200.29.30/24
EOF
```

Aplica los cambios y verifica las direcciones:

```bash
sudo systemctl restart networking
ip -br a
```

**Deberías ver:** `enp1s0` en estado `UP` con `192.168.1.30/24` y `enp2s0` en estado `UP` con `10.200.29.30/24`.

### 4. Habilita `sudo` sin contraseña para el usuario `debian`

> **Advertencia:** Un error de sintaxis en los archivos de `sudoers` bloquea el uso de `sudo`. Valida siempre el archivo con `visudo -cf` justo después de crearlo.

Ansible necesita ejecutar comandos administrativos sin pedir contraseña interactiva. En la PC semilla (si no instalaste `sudo`, ejecuta primero `su -c "apt-get update && apt-get install -y sudo"`):

```bash
sudo usermod -aG sudo debian
echo "debian ALL=(ALL) NOPASSWD: ALL" | sudo tee /etc/sudoers.d/debian-nopasswd >/dev/null
sudo chmod 0440 /etc/sudoers.d/debian-nopasswd
sudo visudo -cf /etc/sudoers.d/debian-nopasswd
```

**Deberías ver:** `/etc/sudoers.d/debian-nopasswd: parsed OK`.

### 5. Copia tu llave SSH y registra `known_hosts` desde la estación de control

En tu **estación de control Linux**, dentro de la carpeta del repositorio, genera la llave `~/.ssh/id_ed25519` (si no existe) y cópiala a la PC semilla:

```bash
./scripts/bootstrap/setup_keys.sh debian@192.168.1.30
```

Registra la huella del servidor en `~/.ssh/known_hosts` (necesario porque el proyecto usa `StrictHostKeyChecking=yes`):

```bash
mkdir -p ~/.ssh && chmod 700 ~/.ssh
ssh-keyscan -H 192.168.1.30 >> ~/.ssh/known_hosts
```

Si también te conectarás directo por la red PXE (`10.200.29.30`), registra esa IP:

```bash
ssh-keyscan -H 10.200.29.30 >> ~/.ssh/known_hosts
```

Prueba el acceso SSH y `sudo` sin contraseña desde la estación de control:

```bash
ssh debian@192.168.1.30 "sudo -n true && echo SUDO_OK"
```

**Deberías ver:** `SUDO_OK` sin que te pida contraseña en ningún momento.

### 6. Configura zona horaria, NTP y `/etc/hosts` limpio

OpenStack Kolla (en especial `RabbitMQ`) exige que exista `/etc/timezone`, que el reloj esté sincronizado por NTP (protocolo de sincronización de hora) y que el nombre del host no apunte a `127.0.1.1`.

Ejecuta desde la estación de control (o directamente en la PC semilla):

```bash
ssh debian@192.168.1.30 "sudo timedatectl set-timezone Etc/UTC && echo 'Etc/UTC' | sudo tee /etc/timezone >/dev/null && sudo timedatectl set-ntp true"
```

Deja `/etc/hosts` limpio apuntando `pxe-controller` a su IP fija de gestión (`192.168.1.30`):

```bash
ssh debian@192.168.1.30 "sudo tee /etc/hosts >/dev/null <<'EOF'
127.0.0.1 localhost
192.168.1.30 pxe-controller.baremetal.local pxe-controller
EOF"
```

Comprueba fecha, zona y resolución del host:

```bash
ssh debian@192.168.1.30 "cat /etc/timezone && timedatectl status | grep -E 'Time zone|NTP' && getent hosts pxe-controller"
```

**Deberías ver:** `Etc/UTC`, `System clock synchronized: yes` (o `NTP service: active`) y `192.168.1.30 pxe-controller.baremetal.local pxe-controller`.

### 7. Abre los puertos necesarios en `nftables` y verifica puertos libres

> **Advertencia:** Si el firewall `nftables` tiene `policy drop` y solo permites tráfico desde la subred `10.200.29.0/24`, el firewall descartará los paquetes `DHCPDISCOVER` (enviados desde `0.0.0.0:68` hacia `255.255.255.255:67`) y ningún equipo arrancará por PXE.

Puertos que utiliza la PC semilla según la guía que vayas a ejecutar:

| Opción / Guía | Puertos UDP en `enp2s0` (PXE) | Puertos TCP en `enp2s0` / gestión |
| :--- | :--- | :--- |
| **Guía 1 — Ironic Standalone** | `67`, `68`, `69` (DHCP/TFTP) | `22` (SSH), `6385` (Ironic API), `8089` (Nginx HTTPBoot) |
| **Guía 2 — Debian Netboot** | `67`, `68`, `69` (DHCP/TFTP) | `22` (SSH), `8088` (HTTP Netboot/Preseed) |
| **Guía 3 — OpenStack Kolla** | `67`, `68`, `69` (DHCP/TFTP) | `22` (SSH), `5000` (Keystone), `6385` (Ironic), `8089` (HTTP), `9292` (Glance) |
| **Guía 4 — Dell iDRAC (Redfish)** | `67`, `68`, `69` (DHCP/TFTP) | Igual que Guía 3 + salida `TCP 443` hacia las IPs de iDRAC |

Instala `nftables` en la PC semilla y escribe una configuración base que permita SSH, DHCP/TFTP en `enp2s0` y los puertos TCP de aprovisionamiento (ajusta `enp2s0` si tu interfaz PXE tiene otro nombre):

```bash
ssh debian@192.168.1.30 "sudo apt-get update && sudo apt-get install -y nftables"
ssh debian@192.168.1.30 "sudo tee /etc/nftables.conf >/dev/null <<'EOF'
#!/usr/sbin/nft -f
flush ruleset

table inet filter {
    chain input {
        type filter hook input priority 0; policy drop;
        iif lo accept
        ct state established,related accept
        ip protocol icmp accept
        tcp dport 22 accept
        iifname \"enp2s0\" udp dport { 67, 68, 69 } accept
        iifname \"enp2s0\" tcp dport { 5000, 6385, 8088, 8089, 9292 } accept
        tcp dport { 5000, 6385, 8089, 9292 } accept
    }
    chain forward {
        type filter hook forward priority 0; policy accept;
    }
    chain output {
        type filter hook output priority 0; policy accept;
    }
}
EOF"
```

Valida la sintaxis antes de recargar el firewall y activa el servicio:

```bash
ssh debian@192.168.1.30 "sudo nft -c -f /etc/nftables.conf && sudo systemctl enable --now nftables && sudo systemctl reload nftables"
```

Detén cualquier servicio previo en conflicto y comprueba que los puertos estén libres:

```bash
ssh debian@192.168.1.30 "sudo systemctl disable --now dnsmasq nginx ironic-conductor debian-netboot-dhcp debian-netboot-http 2>/dev/null || true"
ssh debian@192.168.1.30 "ss -H -uln '( sport = :67 or sport = :69 )'; ss -H -tln '( sport = :5000 or sport = :6385 or sport = :8088 or sport = :8089 or sport = :9292 )'"
```

**Deberías ver:** Sin errores en `nft -c -f /etc/nftables.conf` y salida completamente vacía en el comando `ss` (todos los puertos libres).

### 8. Prepara Docker y dependencias Python (solo si usarás Opción 3 o 4 con `--skip-bootstrap`)

Omite este paso si solo usarás **Guía 1 (Ironic Standalone)** o **Guía 2 (Debian Netboot)**, o si dejarás que `kolla-ansible bootstrap-servers` instale Docker por ti.

Si vas a usar **OpenStack Kolla** con Docker preinstalado en Debian 13 (`./scripts/kolla/deploy_kolla.sh --skip-bootstrap`), instala los paquetes requeridos en la PC semilla:

```bash
ssh debian@192.168.1.30 "sudo apt-get update && sudo apt-get install -y docker.io python3-docker python3-dbus && sudo systemctl enable --now docker"
```

**Deberías ver:** El servicio `docker` activo (`sudo systemctl is-active docker` devuelve `active`).

### 9. Registra la PC semilla en `inventory/nodes.csv`

En tu **estación de control Linux**, crea `inventory/nodes.csv` desde la plantilla si todavía no existe:

```bash
cp -n inventory/nodes.example.csv inventory/nodes.csv
```

Edita `inventory/nodes.csv` y configura la fila de `pxe_controller` con la MAC real de `enp2s0`, la IP fija PXE (`10.200.29.30`) en la columna `ip` y la IP de gestión (`192.168.1.30`) en la columna `mgmt_ip`:

```csv
id,mac,hostname,ip,role,ram_gb,disk_gb,bmc_ip,cpus,boot_mode,root_device,user,mgmt_ip,password,image,driver,bmc_system_id
node-03,00:00:00:00:00:03,pxe-controller,10.200.29.30,pxe_controller,16,128,,4,,,debian,192.168.1.30,,,,
```

Reemplaza `00:00:00:00:00:03` por la MAC de la interfaz PXE (`enp2s0`) que anotaste en el Paso 2, y agrega debajo las filas `pxe_target` de tus equipos destino.

**Deberías ver:** Una única fila con `role=pxe_controller` y las columnas `ip` y `mgmt_ip` con sus IPs estáticas.

### 10. Ajusta `inventory/prod/group_vars/all/vars.yml` y sincroniza el inventario

En tu **estación de control Linux**, edita `inventory/prod/group_vars/all/vars.yml` y verifica estas 6 variables clave:

```yaml
admin_user: "debian"
pxe_subnet: "10.200.29.0/24"
pxe_allowed_mac_prefix: "64:00:6a:*:*:*"   # 6 octetos: OUI del hardware destino + 3 comodines
pxe_ip: "10.200.29.30"
pxe_mgmt_ip: "192.168.1.30"
pxe_iface: "enp2s0"
```

Valida el CSV y genera el inventario de producción:

```bash
make check-csv TARGET=prod
make sync-inventory TARGET=prod
```

**Deberías ver:** Ambos comandos terminan sin errores y crean `inventory/prod/generated.yml`.

## Verificar

Ejecuta esta comprobación rápida desde tu estación de control para confirmar que la PC semilla quedó lista:

```bash
ssh debian@192.168.1.30 "ip -br a && sudo -n true && echo SUDO_OK && cat /etc/timezone && sudo nft list ruleset | grep -q 'dport { 67, 68, 69 }' && echo NFT_OK"
ansible -i inventory/prod/generated.yml pxe_controller -m ping
```

Debes ver `SUDO_OK`, `Etc/UTC`, `NFT_OK` y respuesta `pong` de Ansible.

A partir de aquí, continúa directamente con la guía de tu elección:

1. [Guía 1: OpenStack Ironic Standalone](GUIA_IRONIC_STANDALONE.md)
2. [Guía 2: Debian 13 Netboot + Preseed](GUIA_DEBIAN_NETBOOT.md)
3. [Guía 3: OpenStack Kolla (Glance + Ironic)](GUIA_OPENSTACK_KOLLA.md)
4. [Guía 4: Servidores Físicos Dell con iDRAC Enterprise](GUIA_SERVIDORES_DELL_IDRAC.md)

## Problemas comunes

| Problema | Solución |
| :--- | :--- |
| `Host key verification failed` al correr Ansible o scripts | Registra la huella SSH en la estación de control con `ssh-keyscan -H 192.168.1.30 >> ~/.ssh/known_hosts`. |
| `sudo: a password is required` | Revisa `/etc/sudoers.d/debian-nopasswd` (permisos `0440`) y confirma `debian ALL=(ALL) NOPASSWD: ALL` con `sudo visudo -cf /etc/sudoers.d/debian-nopasswd`. |
| Los equipos destino no reciben IP por PXE (`DHCPDISCOVER` sin respuesta) | Verifica que `enp2s0` esté `UP` con `10.200.29.30/24`, que no haya otro DHCP en el switch y que exista la regla `iifname "enp2s0" udp dport { 67, 68, 69 } accept` en `/etc/nftables.conf`. |
| La PC semilla pierde acceso a Internet al levantar `enp2s0` | Quita cualquier línea `gateway` de la interfaz `enp2s0` en `/etc/network/interfaces` y reinicia con `sudo systemctl restart networking`. |
| `kolla-ansible prechecks` falla por RabbitMQ o zona horaria | Verifica `/etc/timezone` (`Etc/UTC`) y que `/etc/hosts` resuelva `pxe-controller` únicamente a `192.168.1.30` (sin `127.0.1.1`). |
| `kolla-ansible` falla con `--skip-bootstrap` por falta de módulos Docker | Instala `python3-docker` y `python3-dbus` en la PC semilla (`sudo apt-get install -y python3-docker python3-dbus`). |
| Error `Puerto 67/69 o 6385/8089 ocupado` al cambiar entre opciones | Detén los servicios de las otras opciones con `sudo systemctl disable --now dnsmasq nginx ironic-conductor debian-netboot-dhcp debian-netboot-http`. |

## Desinstalar

Para revertir la preparación en la PC semilla y limpiar los servicios de aprovisionamiento y el firewall:

1. Detén y deshabilita cualquier servicio de aprovisionamiento activo:
   ```bash
   ssh debian@192.168.1.30 "sudo systemctl disable --now dnsmasq nginx ironic-conductor debian-netboot-dhcp debian-netboot-http 2>/dev/null || true"
   ```
2. Si instalaste Docker para Kolla y deseas eliminarlo junto con sus contenedores:
   ```bash
   ssh debian@192.168.1.30 "sudo systemctl disable --now docker 2>/dev/null || true && sudo apt-get purge -y docker.io python3-docker"
   ```
3. Restaura el firewall `nftables` y elimina la regla de `sudo` sin contraseña:
   ```bash
   ssh debian@192.168.1.30 "sudo nft flush ruleset && sudo systemctl disable --now nftables && sudo rm -f /etc/sudoers.d/debian-nopasswd"
   ```
4. En tu estación de control, limpia el inventario generado si ya no lo necesitas:
   ```bash
   rm -f inventory/prod/generated.yml
   ```
