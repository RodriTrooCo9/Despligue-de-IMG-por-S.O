# Instalación de Debian 13 con Ironic Standalone en KVM

Prueba del 17 de diciembre de 2026 en dos VM desechables. La controladora ejecutó dnsmasq, Nginx e Ironic de Metal3 en Podman. El destino tenía dos CPU virtuales, 4096 MiB, disco virtio qcow2 de 30 GiB, firmware OVMF en pflash y variables UEFI nuevas.

La red PXE usó un socket Unix punto a punto entre procesos QEMU. Solo la controladora tuvo una segunda interfaz NAT de gestión, con SSH publicado en loopback. Se usó un inventario temporal de un destino y una clave SSH efímera. Las imágenes se precargaron con comprobación de integridad. No se probó la descarga directa desde una controladora física.

## Incidencias reproducidas

- La referencia anterior de Metal3 devolvía HTTP 404. Se fijó el digest amd64 verificado en ambos inventarios.
- Se evitó que APT iniciara servicios PXE antes de configurarlos y que la reaplicación del rol sobrescribiera el menú HTTP de Ironic.
- Tras interrumpirse la controladora, Metal3 reemplazó SQLite y perdió el registro del nodo. Con la corrección, el UUID coincidió antes y después de reiniciar la controladora. Véanse las [precauciones de actualización](GUIA_IRONIC_STANDALONE.md#persistencia-y-actualizaciones-de-metal3).
- En el primer arranque desde disco, SSH funcionó pero la verificación de Ansible falló. El esquema de cloud-init rechazó la lista vacía de paquetes. Se corrigió la generación del config-drive y se repitió la instalación con disco y variables UEFI nuevos.

## Alcance

El destino usó IP estática tras la instalación y `ironic_extra_packages: []`. Quedan fuera de esta prueba la instalación de paquetes adicionales, el encendido por BMC, los controladores de red y disco físicos, la selección entre varios discos y la concurrencia de varios destinos. Antes de ampliar el lote, validar un solo equipo aislado con identidad y disco confirmados según los [controles de instalación](CONTROLES_DE_INSTALACION.md).

## Evidencia del despliegue corregido

- dnsmasq entregó `ipxe.efi` por TFTP. Nginx respondió HTTP 200 al menú, la configuración por MAC, el kernel, el ramdisk y la imagen qcow2.
- IPA ejecutó `write_image`. Ironic pasó de `wait call-back` a `active` sin error. Desde el encendido PXE hasta el fin del playbook transcurrieron 111 segundos. La comprobación del qcow2 apagado no detectó errores.
- Debian 13.8 arrancó desde disco con kernel `6.12.122+deb13-amd64`, UEFI, Secure Boot desactivado, raíz ext4 y partición EFI vfat montada.
- La huella ED25519 de SSH coincidió con la consola serie. La identidad de ConfigDrive coincidió con el UUID de Ironic. Ambos esquemas de cloud-init fueron válidos y el estado final fue `done` sin errores recuperables.
- El playbook de validación terminó sin fallos ni equipos inaccesibles. Un segundo arranque en frío produjo un identificador de arranque distinto, mantuvo la clave SSH y repitió las comprobaciones sin unidades fallidas.
- Pasaron 50 pruebas unitarias, la sintaxis Ansible de laboratorio y producción, la sintaxis individual de los scripts Bash y ansible-lint.
