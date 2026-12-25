# Auditoría de instalación masiva de sistemas operativos

> Informe histórico previo a las correcciones. Para operar con la versión actual consulta los [controles de instalación y pruebas locales](CONTROLES_DE_INSTALACION.md).

17 de diciembre de 2026 · Base Git `1145515` · Revisión del árbol de trabajo, incluidos el README modificado y las tres guías locales.

**Decisión recomendada — detener el despliegue masivo hasta resolver los bloqueos.** Standalone es el mejor candidato para un piloto aislado después de comprobar identidad y disco. Netboot requiere configuración adicional y Kolla tiene incompatibilidades reproducibles. Los hallazgos describen el código y las pruebas locales. No hay evidencia de que se haya borrado un disco ni de que haya ocurrido una intrusión.

## Cómo funciona el proyecto

El CSV describe controlador, destinos, hardware, direcciones y credenciales. El sincronizador Python valida y genera hosts de Ansible. Las variables de grupo completan la red y las imágenes. Cada vía utiliza estos datos de forma diferente.

| Vía | Flujo real | Límite de la automatización |
|---|---|---|
| Standalone | dnsmasq entrega iPXE por TFTP. Nginx publica el script, IPA y la imagen. Podman ejecuta Ironic. Ansible registra nodos y puertos, prepara config-drive y solicita la instalación. | Usa manual-management. Se requiere controlar el arranque PXE y el retorno a disco. El último listado de Ironic no comprueba el resultado. |
| Netboot | Reservas estáticas, iPXE, servidor HTTP Python y Debian Installer con preseed. El perfil habilita un intento por MAC e identificador. | El GET de instalación consume el intento antes de descargar el kernel. Tras una interrupción hay que revisar el disco y autorizar otro intento. |
| Kolla | Un segundo generador produce multinode, globals y nodes.json. Los scripts preparan servicios, suben imágenes a Glance, enrolan y solicitan el despliegue. | El catálogo permite elegir imagen por nodo. Requiere credenciales Keystone operativas y grupos Kolla completos. |
| Laboratorio y utilidades | libvirt crea la red NAT sin DHCP y VMs UEFI. El generador ISO local constituye otra vía de creación de config-drive. | Estos scripts leen el CSV directamente y pueden omitir las validaciones de Python. |

El rol Standalone conserva el montaje unificado de /shared. Para nodos en enroll establece capabilities, ejecuta manage, desactiva la limpieza automática y ejecuta provide. Reaplica los datos de imagen y raíz tras undeploy. El hash se calcula sobre la copia local. Kolla utiliza el UUID de Glance. La desactivación de limpieza exige una política separada si se reutilizan discos con información sensible.

## Evidencia de pruebas

| Prueba | Resultado y alcance |
|---|---|
| unittest discover | 36 de 36 correctas. Incluye CSV, plantillas, config-drive, Kolla y concurrencia del servidor Netboot. Varias pruebas comprueban texto o comandos simulados. |
| Ansible Core 2.22.1 | Sintaxis de site.yml y del playbook Netboot correcta en lab y prod. Aviso de obsolescencia DSA en la dependencia SSH. |
| Bash | Pasó el comando del proyecto. También se validaron individualmente los 11 scripts. Con varias rutas en una sola llamada a bash -n solo se analiza el primer archivo. |
| Linters en entorno temporal | yamllint pasó. ansible-lint offline pasó para site y por separado para Netboot al proporcionar debian_netboot_controller. Sin esa variable Netboot falla. ShellCheck detectó cuatro advertencias con las exclusiones del Makefile. make lint falló antes de ejecutar los analizadores. |
| CSV y renderizado | El ejemplo pasó con un controlador y siete destinos. Ansible renderizó baremetal y DHCP para ambos inventarios. Siete MAC únicas y siete reservas Standalone por entorno. dnsmasq --test aceptó las cuatro configuraciones, usando un perfil sintético para Netboot. |
| Standalone simulado | Copia temporal de mass_deploy con rutas locales y sin cambio de propietario, imagen vacía, llave ficticia y CLI simulada en available. Siete solicitudes y siete JSON con user-data YAML y hostname coincidente. Sin IPA real. |
| Netboot en modo check local | El inventario lab de fábrica se detuvo correctamente en la exigencia de destinos explícitos. No había artefactos locales. |
| Kolla | Se generaron archivos temporales para lab y prod. Con CLI OpenStack simulada, el enrolamiento aceptó puertos existentes. El deploy rechazó la ausencia de credenciales y emitió siete solicitudes con llave de prueba. Se probó por separado el parser de Kolla-Ansible 20.0.0 y la selección de grupos. |
| Descargas | Las tres URL de kernel, initramfs y Debian devolvieron HTTP 200 a HEAD. Falta validar contenido, firma, versión y arranque. |
| libvirt | Comandos sustituidos por simuladores. Se reprodujeron el falso positivo de red y siete solicitudes de apagado forzado. |

No se ejecutaron cambios en equipos, arranques de VM, servicios DHCP, instalación de Kolla, escritura de discos ni pruebas de carga. Quedan pendientes el firmware físico, la red real, la capacidad del controlador y el tiempo por lote.

## P0 — Resolver antes de permitir escrituras

1. **Selección de equipo y disco.** En `ansible/roles/ironic/tasks/main.yml:149-160` cualquier error con Conflict o already exists puede pasar como éxito. En `scripts/kolla/enroll_nodes.sh:138-145` basta con que exista el puerto. Ninguna ruta comprueba de nuevo que MAC, UUID y nombre pertenezcan al mismo destino antes del deploy. El disco es opcional en baremetal y Netboot confirma particionado por nombre de dispositivo. Comparar inventario y estado real de todo el lote antes de escribir. Rechazar conflictos, dispositivos ambiguos y diferencias de identidad. Para varios discos, contrastar serie o WWN contra el destino aprobado. Probar que un puerto ajeno o un disco ausente dejan el contador de deploy en cero.
2. **Entorno y alcance.** `make -n deploy-all TARGET=prod` seleccionó lab en las tres fases. La guía Standalone documenta ambas variables, pero el Makefile las resuelve por separado. La opción --limit selecciona el controlador y mass_deploy recorre todos los destinos. El CSV de ejemplo también pasó kolla-sync para prod pese a tener IP de laboratorio. Derivar INVENTORY de TARGET, validar subred, direcciones reservadas y controlador único por segmento. Mostrar entorno, MAC, disco, imagen y cantidad antes de ejecutar. Admitir un subconjunto explícito para el piloto.
3. **Exclusión del controlador en Netboot.** `ansible/roles/debian_netboot/tasks/main.yml:2-19` comprueba pertenencia a baremetal y excluye solo el host actual. Con otro controlador o un controlador elegido incorrectamente puede aceptar un equipo de gestión. Exigir que el servidor pertenezca a pxe_controller y los destinos a pxe_targets menos todos los controladores. Mantener la lista vacía por defecto. Probar un inventario con dos controladores.
4. **Apagado forzado.** `scripts/lab/create_target_vms.sh` y `switch_vms_to_disk.sh` usan virsh destroy por coincidencia de nombre. Esto corta la ejecución de la VM y puede interrumpir escrituras. Verificar dominio, MAC, red y pertenencia al laboratorio. Omitir dominios existentes por defecto. Exigir active para cambiar a disco y usar apagado ordenado con tiempo límite. Probar que un estado intermedio impide apagar.
5. **Borrado local del config-drive.** `cloud-init/scripts/generate_configdrive.sh:32-58,151-153` usa directamente el hostname del CSV en un borrado recursivo. Solo valida la MAC en ese tramo. El directorio predecible también permite colisiones entre ejecuciones. Unificar el parser, validar rol y hostname, usar mktemp -d con umask 077 y limpiar únicamente el directorio creado por esa ejecución. Rechazar nombres vacíos o con separadores antes de tocar archivos. Hallazgo por inspección, sin probar borrados peligrosos.

## P1 — Bloqueos funcionales y exposición

| Evidencia | Corrección y criterio de aceptación |
|---|---|
| `scripts/kolla/deploy_kolla.sh` ubica las opciones antes del subcomando. El parser 20.0.0 rechazó la invocación. Su paquete exige ansible-core >=2.17 y <2.19. Además, su ansible.py incorpora globals.yml y passwords.yml desde configdir. | Fijar una combinación compatible en un entorno propio. Invocar primero el subcomando y preparar un configdir privado completo. Probar las cuatro órdenes con la CLI seleccionada y validar prechecks en laboratorio. |
| `scripts/kolla/sync_kolla_from_csv.py:98` genera grupos generales. La consulta de ironic-api, ironic-conductor, keystone y glance-api devolvió cero hosts. El site.yml de Kolla 20.0.0 selecciona estos grupos en las líneas 479, 523 y 537. | Partir del multinode de la versión instalada y sustituir solo los hosts. Verificar cada grupo contra el controlador y excluir destinos. Comparación con la [guía oficial de Kolla 2025.1](https://docs.openstack.org/kolla-ansible/2025.1/user/quickstart.html) y el [paquete 20.0.0](https://pypi.org/project/kolla-ansible/20.0.0/). |
| `docs/GUIA_DEBIAN_NETBOOT.md` indica sincronizar y ejecutar make netboot, pero faltan interfaz, CIDR, gateway, DNS, credenciales, artefactos y mapa de destinos con disco e intento. La variable de release indicada no está en defaults. | Publicar un ejemplo desarmado con las variables del rol y documentar el armado por nodo. Validar manifiesto, GET único, reinicio y retorno a disco. Documentar --allow-low-spec para equipos pequeños. |
| `ansible/roles/pxe_controller/tasks/main.yml:61-70` ignora fallos de copia de iPXE. verify-os comprueba boot.ipxe, pero no los cargadores ni IPA. | Fallar si faltan binarios necesarios. Comprobar TFTP, HTTP y tamaño de los artefactos. Separar validaciones por vía. Netboot no necesita nginx ni ironic-conductor. |
| `mass_deploy.yml` y `scripts/kolla/deploy_os.sh` omiten estados sin consolidar fallos de flota. verify-os muestra distribución y kernel sin exigir la versión esperada. Un destino DHCP puede carecer de dirección resoluble. | Registrar por UUID los estados, errores y omitidos. Esperar active con límite, resolver concesión, esperar SSH y cloud-init cuando corresponda, validar SO, red y reinicio desde disco. Un destino fallido debe afectar el resultado final. |
| El sincronizador escribe hashes opcionales en hosts.yml versionados. Netboot guarda preseed en settings.json con modo 0644 bajo directorio 0755. El helper ISO conserva datos en /tmp y puede tomar la primera clave de authorized_keys. | Separar inventarios generados de ejemplos, usar Vault o referencias a secretos, proteger tareas sensibles con no_log y entregar settings mediante credenciales de systemd o acceso restringido compatible con DynamicUser. Exigir llave explícita y comprobar acceso SSH si solo hay contraseña con ssh_pwauth desactivado. No se verificó exposición de credenciales reales. |
| Standalone usa cliente sin autenticación, contenedor privilegiado en red host y etiqueta latest. Nginx escucha sin dirección específica y permite listar archivos. Ansible y el preflight Kolla desactivan la verificación del host SSH. dnsmasq reconoce además un prefijo MAC completo. | Restringir servicios a la red de provisión, limitar la API a los interlocutores necesarios, comprobar autenticación efectiva, fijar claves de host y retirar autoindex. Permitir únicamente MAC inventariadas salvo modo de descubrimiento aislado. No se midió exposición externa. |
| IPA y Debian se reutilizan si existen. El SHA-256 local no acredita procedencia. Glance acepta imágenes por nombre y la caché por nombre de archivo. | Fijar versiones y digest del contenedor. Validar sumas de origen confiable antes de publicar o reutilizar, y estado y digest en Glance. Conservar la verificación de manifiesto de Netboot. |

## P2 — Fiabilidad de herramientas

- **Makefile, líneas 33–39.** La receta de lint contiene texto SSH incrustado en PATH. Bash intentó ejecutar baremetal y falló con código 127. Retirar ese texto y ejecutar los tres analizadores en un entorno reproducible. Sustituir el lote de bash -n por un bucle que invoque cada archivo y propague errores.
- **Red de laboratorio.** create_pxe_network.sh ignora el fallo de net-start, habilita autostart antes de inspeccionar DHCP y puede anunciar éxito con red inactiva. Validar XML antes de iniciar, comprobar estado después y acotar las reglas UFW. ShellCheck SC2337 afecta a ese script en línea 36 y create_target_vms.sh en línea 34. Capturar la salida completa antes de filtrar.
- **Compilación iPXE.** SC2164 en network/ipxe/compilar-ipxe-custom.sh, líneas 353 y 368. Verificar cd, propagar errores de make a través de tee, fijar el commit y evitar reset --hard sobre un árbol reutilizado. Comprobar que un fallo no publique binarios antiguos.
- **CSV y portabilidad.** Los lectores Bash con IFS por coma no manejan igual que Python campos entrecomillados, comas o columnas reordenadas. Unificar lectura y eliminar direcciones de respaldo independientes del inventario. Probar contraseñas sintéticas con comas, CSV sin salto final y cambios de subred.

## Repetición local y salida a piloto

Desde la raíz, con las herramientas instaladas, estas comprobaciones no despliegan sistemas. La última muestra la selección de inventario sin ejecutar la receta.

```sh
python3 -m unittest discover -s tests -v
make syntax-check
make syntax-check INVENTORY=inventory/prod/hosts.yml
make check-csv CSV=inventory/nodes.example.csv
find scripts/ network/ cloud-init/ -name '*.sh' -exec bash -n {} \;
yamllint -c .yamllint .
ansible-lint --offline ansible/site.yml
find scripts/ network/ cloud-init/ -name '*.sh' -exec shellcheck -e SC1090,SC1091,SC2034,SC2086,SC2012 {} +
make -n deploy-all TARGET=prod
```

1. Añadir regresiones para cada P0, el parser y los grupos Kolla, así como la selección de entorno. Exigir cero escrituras ante incoherencias.
2. En una red desechable con un solo DHCP, usar una VM UEFI sin Secure Boot, al menos 4096 MB para IPA y un disco de prueba de 30 GB. Mantener fuera del inventario del piloto todos los demás equipos.
3. Verificar API, MAC, UUID, disco y transiciones. Registrar arranque PXE, descarga de IPA, escritura, active, arranque local, fin de cloud-init, versión de Debian y SSH. Repetir el arranque para descartar reinstalación. Para Netboot comprobar el consumo del intento y la protección del segundo arranque.
4. Probar un fallo controlado de descarga y la recuperación de un único destino. Ampliar a dos equipos y luego a un lote pequeño midiendo RAM, espacio, ancho de banda y duración. Detener el lote ante identidad incorrecta, destino inesperado o error sin explicar.
