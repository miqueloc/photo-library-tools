# photo-library-tools

Herramientas para limpiar bibliotecas de Fotos de macOS (`.photoslibrary`) trabajando directamente sobre los ficheros, sin pasar por la app Fotos.

## Qué hace

**Dedup de originales.** Busca ficheros idénticos byte a byte dentro de `originals/` de una biblioteca y borra las copias sobrantes, dejando una.

- Detecta por contenido (SHA-256), no por nombre: Fotos renombra cada importación con un UUID.
- Por defecto solo informa (dry-run). Borrar requiere un flag explícito.

## Aviso

Borrar en `originals/` deja la base de datos de Fotos inconsistente: Fotos mostrará fotos sin original. Asumido: la biblioteca se usa como almacén de ficheros (se abre con "Mostrar contenido del paquete"), no desde Fotos.

## Estructura de una `.photoslibrary`

```
Library.photoslibrary/
├── originals/0..F/<UUID>.<ext>   # originales importados (jpeg, heic, mov, png, aae…)
├── database/                     # Photos.sqlite: no se lee ni se toca
├── resources/                    # miniaturas y derivados: no se tocan
└── …
```

Solo se actúa sobre `originals/`.
