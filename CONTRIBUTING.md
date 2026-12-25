# Contribuir

## Ejecutar las verificaciones

Instala Python 3.14, Git, Make y `xorriso` para las pruebas de config-drive. Desde la raíz del repositorio ejecuta los comandos siguientes, compatibles con fish.

```sh
python3 -m venv .venv-lint
fish_add_path --prepend --path "$PWD/.venv-lint/bin"
python -m pip install -r requirements-lint.txt
make test
make syntax-check INVENTORY=inventory/prod/hosts.yml
make lint
```

CI ejecuta estas comprobaciones en cada pull request y al actualizar `main`. Usa datos de prueba y la plantilla del inventario. La validación del arranque PXE, iDRAC y la instalación de discos se realiza en un piloto separado sobre una red de aprovisionamiento aislada.

Usa el estado **Pruebas y validación** como comprobación obligatoria al configurar una regla de protección para `main` en GitHub. Mantén fuera de los commits los inventarios reales, las credenciales y las imágenes de disco.

## Publicar una versión

El proyecto usa etiquetas `vMAJOR.MINOR.PATCH` y registra sus cambios en [CHANGELOG.md](CHANGELOG.md). Desde `v1.0.0`, incrementa MAJOR para cambios incompatibles, MINOR para funcionalidades compatibles y PATCH para correcciones compatibles. Antes de `v1.0.0`, registra los cambios incompatibles en MINOR y explícalos en las notas.

1. Mueve las notas de **Sin publicar** a un encabezado como `## [0.1.0]` y fusiona el cambio en `main`.
2. Actualiza la rama y envía una etiqueta anotada para el commit que quieras publicar.

   ```sh
   git switch main
   git pull --ff-only
   git tag -a v0.1.0 -m 'Versión 0.1.0'
   git push origin refs/tags/v0.1.0
   ```

3. Comprueba el resultado en **Actions → Release**. GitHub repite CI para la etiqueta y crea la versión con las notas del changelog y los archivos fuente que GitHub genera automáticamente.

La publicación distribuye el código fuente. Ejecuta cada despliegue físico desde la estación de control siguiendo la guía de la variante elegida.
