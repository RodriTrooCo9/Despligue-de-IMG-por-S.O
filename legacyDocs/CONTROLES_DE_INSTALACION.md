# Controles de instalación y pruebas locales

## Pruebas sin infraestructura

Desde la raíz, con Python 3, PyYAML, Ansible, make, OpenSSL y xorriso instalados, estos comandos funcionan en fish y Bash. Las pruebas de la flota usan ejecutables simulados e inventarios temporales. El servidor de pruebas de Netboot solo usa loopback.

```sh
python3 -m venv .venv-lint
.venv-lint/bin/python -m pip install -r requirements-lint.txt
make test
make lint
make syntax-check
make syntax-check TARGET=prod
make check-csv CSV=inventory/nodes.example.csv
make -n deploy-all TARGET=prod
```

La última orden muestra la selección de inventario. Los objetivos de instalación de Ansible rechazan los archivos de ejemplo hosts.yml. No uses un playbook completo con --check como sustituto de estas pruebas, ya que algunas tareas consultan servicios incluso en ese modo.

## Antes de un piloto

1. Usa una red de aprovisionamiento aislada y un único controlador con una sola fuente DHCP. Verifica las huellas SSH por un canal independiente y regístralas en known_hosts. Tras una reinstalación comprueba la nueva huella antes de actualizarla. El helper de red ya no abre reglas UFW.
2. Revisa la interfaz, la red, la IP de gestión, el gateway y el rango DHCP del entorno. El sincronizador excluye las IP estáticas del rango dinámico. En el CSV usa la columna root_device para Ironic. Las VMs del helper usan /dev/vda y un disco. Para producción especifica serial=VALOR o wwn=VALOR según la inspección de IPA. Revisa que esta corresponda al hardware actual.
3. Ejecuta make check-csv y make sync-inventory con el mismo TARGET. El resultado es inventory/<entorno>/generated.yml con permisos 0600, excluido de Git. Para equipos de poca RAM añade CSV_FLAGS=--allow-low-spec solo al validar y sincronizar para Netboot. Mantén privados el CSV, .env y los archivos generados. Usa una clave pública explícita o habilita la autenticación SSH por contraseña con un hash válido.
4. Limita todas las fases al mismo PILOT, una lista de IDs del CSV separada por comas, sin espacios. Omitir PILOT selecciona todos los destinos del entorno en Ironic. El parámetro --limit de Ansible solo restringe el controlador. Para consultar el plan local ejecuta make preflight TARGET=lab PILOT=ID, sustituyendo ID. Revisa el resultado antes de ejecutar cualquier fase.
5. Comprueba la procedencia de los artefactos al cambiar de versión. Mantén juntos URL y suma. Las referencias actuales se obtuvieron de [OpenDev](https://tarballs.opendev.org/openstack/ironic-python-agent/dib/files/ipa-centos9-stable-2024.1.sha256) y [Debian](https://cloud.debian.org/images/cloud/trixie/20261217-2695/SHA512SUMS). Se usa el digest del contenedor de Metal3. La comprobación de sumas protege frente a archivos cambiados. La validación de firmas de los publicadores es una tarea separada.

## Standalone y Kolla

En producción separa las fases de infraestructura, enrolamiento, inspección e instalación. Comprueba la API, el puerto, el estado y el inventario antes de arrancar el lote. Un equipo recién enrolado puede requerir gestión e inspección antes de disponer de datos de disco. Usa un cliente con soporte para baremetal node inventory save. El control exige un solo puerto asociado al UUID y un único disco coincidente con la serie o WWN. Ante cambios de hardware, vuelve a inspeccionar. La API Standalone sin autenticación debe permanecer aislada, con acceso restringido al controlador y al tráfico necesario de IPA.

El despliegue espera hasta 1800 segundos. Durante esa espera arranca por PXE los equipos autorizados cuando Ironic esté esperando a IPA. Al alcanzar active, cambia a disco. En el laboratorio, switch_vms_to_disk.sh requiere que el cliente baremetal local esté configurado para el controlador de laboratorio. El script verifica MAC, dominio, disco, red y estado, y espera un apagado ordenado. Si no concluye en 60 segundos se detiene. No fuerces un reinicio durante la escritura.

Para Kolla prepara un entorno separado. En fish se activa con los siguientes comandos.

```fish
python3 -m venv .venv-kolla
.venv-kolla/bin/python -m pip install -r openstack/requirements-kolla.txt
source .venv-kolla/bin/activate.fish
```

Usa la CLI OpenStack con el complemento Ironic y las colecciones de Kolla instaladas para la versión seleccionada. Genera con make kolla-sync dentro de ese entorno. Sin la plantilla oficial solo se genera una vista previa que no se puede desplegar. El directorio privado openstack/secrets/runtime recibe las copias de globals.yml y passwords.yml. Configura OS_CLOUD o el archivo de credenciales del proyecto para la nube correcta. Cada imagen del catálogo necesita checksum con prefijo sha256 o sha512. La verificación de Glance lee la imagen completa, también cuando ya existe.

## Debian Netboot

Copia [el ejemplo desarmado](../inventory/netboot.example.yml) a inventory/<entorno>/group_vars/all/netboot.yml. Sustituye el ID por un destino con IP estática, elige el disco y comprueba la clave pública. La interfaz, CIDR, DNS y gateway se derivan del entorno. En producción configura disk_id con el nombre exacto del enlace en /dev/disk/by-id, sin la ruta. El instalador contrasta ese enlace con disk antes del particionado. En laboratorio sin disk_id exige un único disco.

Prepara los archivos siguiendo la [guía de artefactos](../network/ipxe/debian-netboot/README.md). El intento vacío permite volver al arranque local. Solo un valor nuevo de attempt autoriza entregar el instalador una vez. El primer GET consume el intento aunque falle la descarga posterior. Antes de rearmar revisa el disco y el estado de la instalación. Usa un identificador diferente para cada intento. El fichero de perfiles se entrega mediante LoadCredential de systemd.

## Verificación posterior

Usa make verify-os con el mismo TARGET y PILOT. Selecciona VERIFY_MODE=standalone, VERIFY_MODE=netboot o VERIFY_MODE=kolla. Para Kolla genera también el inventario de Ansible, configura las credenciales de la CLI y proporciona resolución DNS si usas DHCP. Para Standalone se consulta la concesión de dnsmasq. Por defecto se exige Debian 13. Si usas otra imagen, define expected_distribution y expected_major_version por nodo en las variables de host.

Antes de ampliar el lote comprueba el arranque en frío desde disco, la ausencia de reinstalación, el acceso SSH y la persistencia de red. Las pruebas locales no certifican firmware, aislamiento de la red, acceso al disco real ni rendimiento por lote.
