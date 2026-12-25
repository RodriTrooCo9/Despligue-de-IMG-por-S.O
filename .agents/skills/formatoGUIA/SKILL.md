---
name: formatoGUIA
description: Crea guías de instalación en un archivo .md, directas y fáciles de entender, para cualquier cosa (programas, apps, librerías, sistemas operativos, servidores, hardware, equipos o proyectos propios). Úsala siempre que el usuario pida instalar, configurar, montar o poner en marcha algo y quiera una guía, manual, instructivo, pasos o un README, aunque no diga "guía de instalación".
---

# Guía de instalación

Objetivo: que alguien sin experiencia instale sin tener que preguntar nada.

## 1. Reunir los puntos clave

Toma los datos de lo que el usuario ya dio (mensaje, archivos, código):

- Qué se instala y para qué sirve
- Versión
- Sistema o equipo de destino (Windows, Linux, macOS, móvil, físico)
- Requisitos: hardware, software, permisos, cuentas, herramientas, internet
- De dónde se obtiene (fuente oficial)
- Pasos en orden y configuración inicial
- Cómo comprobar que funciona
- Errores comunes

Si no se sabe qué se instala o en qué sistema, haz una sola pregunta. Lo demás, asúmelo e indícalo.

No inventes comandos, versiones, enlaces ni rutas. Si es un producto real, verifica en la documentación oficial cuando haya búsqueda. Lo que no se pueda confirmar se marca como `[COMPLETAR]`.

## 2. Escribir el .md

Usa esta estructura y borra las secciones que no apliquen:

```markdown
# Instalación de [nombre] [versión]

Una línea: qué es y qué tendrás al terminar.

**Tiempo aproximado:** X min · **Sistema:** Y

## Requisitos
- [ ] Requisito

## Pasos
### 1. [Verbo + objeto]
Una instrucción.

    comando o ruta de menú

**Deberías ver:** resultado esperado.

## Verificar
Cómo confirmar que quedó bien.

## Problemas comunes
| Problema | Solución |
|---|---|

## Desinstalar
Pasos breves.
```

## 3. Estilo

- Una acción por paso, empezando con verbo: "Descarga", "Abre", "Escribe".
- Frases cortas y palabras simples. Si usas un término técnico, explícalo en pocas palabras.
- Comandos en bloques de código, listos para copiar.
- Botones y menús en negrita: **Archivo > Ajustes**.
- Advertencias (pérdida de datos, riesgo eléctrico, permisos de administrador) antes del paso, no después.
- Si cambia según el sistema, separa una sección por sistema.
- Sin introducciones largas ni teoría.

## 4. Revisión final

- ¿Se puede seguir de arriba abajo sin saltar ni adivinar?
- ¿Cada paso importante dice qué debería verse?
- ¿Quedó algún `[COMPLETAR]`? Avísalo al usuario.

Entrega el archivo como `instalacion-[nombre].md`.
