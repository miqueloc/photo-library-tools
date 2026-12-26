# photo-library-tools

Herramientas sobre ficheros de bibliotecas `.photoslibrary` de macOS. Ver README para el propósito.

## Alcance

- Solo bibliotecas con estructura de Fotos (`*.photoslibrary`). Carpetas sueltas u otros formatos quedan fuera.
- Solo se lee y modifica `originals/`. Nunca `database/`, `resources/`, `private/`, `scopes/`, `internal/` ni `external/`.
- No se usa la app Fotos, AppleScript ni `Photos.sqlite`. Se acepta que la biblioteca quede inconsistente para Fotos.

## Regla de borrado (dura, no negociable)

Un fichero solo se puede borrar si existe otro fichero en la misma biblioteca que es idéntico. Idéntico significa, todo a la vez:

1. Mismo tamaño en bytes.
2. Mismo SHA-256. No MD5: tiene colisiones conocidas y aquí un falso positivo borra una foto. No hashes perceptuales: detectan parecidos, no copias.
3. Comparación byte a byte completa justo antes de borrar.

Además:

- Solo dentro de una misma biblioteca: una copia en otra biblioteca no cuenta.
- Nunca se borra la última copia de un grupo: de cada grupo se conserva exactamente una, la de ruta menor en orden lexicográfico (determinista).
- Nada de "parecidos": misma foto recomprimida, redimensionada o con otros metadatos no es duplicado y no se toca.
- Por defecto, dry-run: solo informe. Borrar exige un flag explícito (`--apply`) y escribe un log con cada fichero borrado, su hash y la copia conservada.
- Si un fichero cambia o desaparece entre el escaneo y el borrado, se salta.

## Stack

- Python 3, solo librería estándar salvo necesidad justificada. Type hints, `black`.
- Tests con `pytest` sobre bibliotecas falsas creadas en `tmp_path`. Nunca tests contra el disco real.

## Datos reales

- Las rutas locales están en `.env` (no versionado; plantilla en `.env.example`). `PHOTO_ROOT` es la carpeta con las bibliotecas.
- Contra datos reales, solo dry-run salvo confirmación explícita del usuario.
