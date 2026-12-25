# Prueba de Kolla-Ansible e Ironic en KVM

18 de diciembre de 2026. Laboratorio desechable con dos VM QEMU/KVM y un socket Unix punto a punto para PXE. La controladora tuvo NAT de gestión con SSH publicado únicamente en loopback. El destino solo tuvo acceso al segmento virtual. Las credenciales, el inventario de prueba y los discos fueron temporales.

## Correcciones previas

- Se corrigió el encabezado de la columna BMC del CSV local, conservando sus valores. La regeneración en el entorno Kolla incluyó las interfaces iDRAC y los datos de gestión de los siete destinos. Ninguno de esos destinos se usó en la instalación.
- Se verificó el bloqueo de una copia modificada de globals.yml antes de SSH. La prueba automatizada cubre también el CSV, el entorno, el manifiesto de nodos y el inventario.
- Keystone rechazó el acceso de proyecto a Ironic y Glance rechazó el acceso de sistema. Los comandos usan ahora el ámbito correspondiente a cada servicio. Se conservó la política de autorización del servidor.

## Ejecución aislada

1. Controladora Debian 13 con 5600 MiB y cuatro CPU virtuales. Se prepararon Docker y sus dependencias con APT en la VM en lugar de ejecutar bootstrap-servers. Se esperó la sincronización NTP y se configuró la resolución única del hostname en la interfaz de API para RabbitMQ.
2. Kolla-Ansible 20.0.0, OpenStack 2025.1 y perfil minimal. Prechecks terminó con 53 tareas correctas. Deploy registró 163 tareas correctas, cero fallos finales y una comprobación inicial de MariaDB ignorada por el rol antes de crear la base. MariaDB quedó saludable. Post-deploy generó los archivos de acceso dentro de la controladora.
3. El cliente de OpenStack accedió a las API privadas por un túnel SSH. Glance devolvió las tres imágenes activas. Se descargaron y comprobaron los SHA-256 del kernel y el ramdisk de IPA y el SHA-512 de Debian.
4. Destino con dos CPU virtuales, 4096 MiB, disco virtio qcow2 de 30 GiB y OVMF sin Secure Boot. Se usó manual-management, DHCP durante PXE e IP estática después. Se deshabilitaron los paquetes adicionales porque el destino no tenía Internet.

## Resultados del destino

La API de Ironic permitió enrolar la VM, crear su puerto y pasar a available. El servidor DHCP quedó limitado a la interfaz PXE. iPXE recibió el menú y la configuración por MAC. El kernel y el ramdisk devolvieron HTTP 200. IPA solicitó la imagen de 3 GiB y el conductor confirmó la escritura. Desde el encendido PXE hasta el estado active transcurrieron aproximadamente 110 segundos.

Con la VM apagada, qemu-img check no encontró errores. Debian 13.8 arrancó desde disco con kernel 6.12.122+deb13-amd64, UEFI, Secure Boot desactivado, raíz ext4 y partición EFI vfat. La huella ED25519 observada mediante SSH coincidió con la consola serie. ConfigDrive contenía el mismo UUID que Ironic. Los esquemas de usuario y red fueron válidos y cloud-init terminó sin errores. El playbook de verificación terminó sin fallos ni destinos inaccesibles.

Pasaron 55 pruebas automatizadas, la sintaxis de Ansible y Bash, ansible-lint y git diff --check.

## Persistencia

Se reinició la controladora y se volvió a encender el destino desde el disco. Cambiaron ambos identificadores de arranque. Los 16 contenedores volvieron a ejecutarse y los servicios con comprobación de salud estaban saludables. El nodo conservó su UUID, estado active y last_error vacío. Glance conservó sus tres imágenes activas. Se repitieron las comprobaciones de SSH con la misma clave de host, UEFI, ConfigDrive y cloud-init sin errores.

## Límites

El CSV operativo solo se validó localmente. La instalación usó un inventario independiente adaptado al túnel SSH, sin ejecutar el flujo de producción ni utilizar sus credenciales. No se probó gestión de energía física, iDRAC, concurrencia de siete nodos ni instalación de paquetes externos en el destino. El conductor registró que idrac-redfish está obsoleto y sin soporte en esta versión. Evaluar Redfish estándar con un solo equipo antes de ampliar el lote.
