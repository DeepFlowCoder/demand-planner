# 3. QGIS para la geografía

**Decisión.** Las zonas de influencia de las tiendas (polígonos de Voronoi recortados a la ciudad, con población,
vivienda, escolaridad, autos y competidores) las calcula un modelo de QGIS 3.44 LTR versionado en `geo/`, y los
mapas del README salen de un proyecto `.qgz` versionado, exportado con `qgis_process`.

**Por qué.** El análisis espacial es el trabajo de QGIS y su resultado se puede abrir y revisar ahí. El modelo y el
proyecto están en git; CI los ejecuta en la imagen oficial `qgis/qgis:3.44` y compara el resultado con la tabla
guardada. La versión LTR evita que un cambio de versión mueva los números.

**Descartado.** Calcular las zonas con geopandas (funciona, pero no deja nada que un analista abra en QGIS), y
una máquina virtual local para QGIS (en una Mac de 8 GB pesa demasiado; en Mac se usa QGIS LTR nativo).
