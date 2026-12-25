# Opción 3: OpenStack Kolla (Keystone + Glance + Ironic)

Este directorio contiene la configuración y automatización para desplegar **OpenStack Ironic + Glance** mediante **Kolla-Ansible 2025.1 (Epoxy)** como **Opción 3** de aprovisionamiento masivo de SO, compartiendo la misma fuente de verdad (`inventory/nodes.csv`) que la **Opción 1** (Ironic Standalone en Podman) y la **Opción 2** (Debian Netboot).

> **Exclusión mutua obligatoria:** No ejecutes la Opción 3 (OpenStack Kolla) en el mismo controlador donde estén activos servicios de la Opción 1 (`dnsmasq`, `nginx`, `ironic-conductor` en Podman) o la Opción 2 (`debian-netboot-dhcp`, `debian-netboot-http`). Compiten por los puertos UDP `67`/`69` y TCP `6385`/`8089`.
>
> `scripts/kolla/deploy_kolla.sh` ejecuta una **guarda de preflight obligatoria** antes de invocar `kolla-ansible` y aborta automáticamente si detecta servicios, contenedores Podman o puertos ocupados. Para limpiar el controlador antes de cambiar a Kolla:
>
> ```bash
> sudo systemctl disable --now dnsmasq.service nginx.service ironic-conductor.service debian-netboot-dhcp.service debian-netboot-http.service
> ```

## Perfil por defecto

- **Perfil mínimo bare-metal (`KOLLA_PROFILE=minimal`, por defecto):** despliega únicamente `keystone`, `glance`, `ironic`, `mariadb` y `rabbitmq` (adecuado para controladores con 6–8 GB de RAM).
- **Sin HAProxy/Keepalived por defecto (controlador único):** `enable_haproxy: "no"` y `enable_keepalived: "no"`, enlazando directamente a la IP del controlador. Si deseas habilitar HAProxy/Keepalived con VIP dedicada, pasa `--vip <IP>` a `scripts/kolla/sync_kolla_from_csv.py`.
- **Perfil completo opcional:** ejecuta `make kolla-sync KOLLA_PROFILE=full` si deseas incluir Nova, Neutron/OVN y Horizon (requiere >= 16 GB de RAM en el controlador).

## Archivos

- `globals.yml`: plantilla base de Kolla 2025.1 apuntando a `quay.io` (sin dependencias de registros externos privados).
- `images.yml`: catálogo declarativo de imágenes para Glance (`ipa_kernel`, `ipa_initramfs` y `os_images`, con `debian-13-amd64` por defecto).
- `config/ironic.conf` y `config/glance.conf`: overrides de Ironic (`automated_clean = false`, `default_boot_option = local`) y Glance (`file` store).
- `inventory/multinode.example`: plantilla de referencia de inventario Kolla.
- `secrets/*.example`: plantillas de credenciales (`passwords.yml.example`, `admin-openrc.sh.example`). Los archivos reales están ignorados por Git.
- `generated/` (ignorado por Git): artefactos generados dinámicamente desde `inventory/nodes.csv`:
  - `generated/multinode`: inventario Kolla solo con `pxe_controller`.
  - `generated/globals.yml`: configuración final sin placeholders `<...>`.
  - `generated/nodes.json` (`0600`): manifiesto de nodos destino (`pxe_target`) con MAC en minúscula, hash de contraseña y columna opcional `image`.

## Flujo de ejecución (`make kolla-*`)

1. **Preparar inventario compartido y credenciales:**
   - Completa `inventory/nodes.csv` (opcionalmente usando la columna `image` para elegir la imagen Glance por nodo; si está vacía usa `debian-13-amd64`).
   - Copia `openstack/secrets/passwords.yml.example` a `openstack/secrets/passwords.yml` y genera contraseñas reales (`kolla-genpwd -p openstack/secrets/passwords.yml`).
   - Copia `openstack/secrets/admin-openrc.sh.example` a `openstack/secrets/admin-openrc.sh` y configura la IP/contraseña de administrador (o usa `OS_CLOUD`).

2. **Ejecutar paso a paso o flujo completo:**

   ```bash
   # Paso 1: Generar openstack/generated/{multinode,globals.yml,nodes.json} desde inventory/nodes.csv
   make kolla-sync CSV=inventory/nodes.csv TARGET=prod KOLLA_PROFILE=minimal

   # Paso 2: Validar conflictos (servicios/Podman/puertos) y desplegar Kolla-Ansible
   make kolla-deploy

   # Paso 3: Descargar en caché y subir IPA + imágenes de SO a Glance
   make kolla-images

   # Paso 4: Enrolar nodos destino en Kolla Ironic y pasarlos a available
   make kolla-enroll

   # Paso 5: Generar config-drive (cloud-init) y lanzar deploy masivo
   make kolla-deploy-os
   ```

   O todo en secuencia:

   ```bash
   make kolla-all CSV=inventory/nodes.csv TARGET=prod
   ```

3. **Solo verificar conflictos antes de desplegar:**

   ```bash
   ./scripts/kolla/deploy_kolla.sh --check-only
   ```
