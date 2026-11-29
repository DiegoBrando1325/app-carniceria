# Mostrador · app para carnicería y verdulería

Primera versión funcional del mockup. Trae un negocio de ejemplo (Carnicería y Verdulería El Fresno, ficticio) con 120 días de historia que siempre termina ayer, para enseñarla a clientes.

## Arrancar

```bash
pip install -r requirements.txt
python run.py            # abre http://127.0.0.1:5000 (la primera vez crea los datos de prueba)
python run.py --demo     # borra todo y vuelve a crear el negocio de ejemplo
python -m pytest -q      # pruebas
```

Para verla en el celular dentro de la misma red: `HOST=0.0.0.0 python run.py` y abre `http://IP-de-tu-compu:5000`.

## Qué hace

| Pantalla | Qué resuelve |
|---|---|
| Inicio | Pronóstico de hoy, venta de ayer, pedidos por estado, alertas (inventario, merma, fiados, pagos) y rutas en curso |
| Botón + | Pedido, merma, abono de fiado, gasto o pago, mercancía que llegó, subir ventas |
| Pedidos | Por estado; cada pedido muestra si está pagado, por cobrar o fiado, con comprobante (foto o PDF) |
| Armar rutas | Reparte los pedidos listos entre los carros y ordena las paradas respetando la hora de cada cliente; compara contra el orden de captura |
| Ruta | Paradas, entregar y cobrar (con comprobante), corte de efectivo del repartidor |
| Inventario | Existencia al último corte menos la merma de hoy, días que alcanza, productos del CSV sin coincidencia |
| Merma | Registro rápido por empleado, producto, cantidad, motivo y foto |
| Pedido sugerido | Por proveedor, con mensaje listo para WhatsApp |
| Negocio | Punto de equilibrio, ventas + pronóstico, margen por producto y alerta de costos, merma por motivo, clientes que dejaron de comprar, ventas por canal |
| Fiados, Pagos, Turnos, Contador | Saldos y recordatorios, próximos pagos, turnos por día con alerta de repartidores, reporte del mes y Excel |

## Archivo de ventas (CSV)

Columnas: `fecha, hora, ticket, producto, cantidad, precio_unitario, total, metodo_pago, canal`. Acepta nombres parecidos, coma o punto y coma, coma decimal y fechas `AAAA-MM-DD` o `DD/MM/AAAA`. El mismo archivo no se puede cargar dos veces. En `datos/` queda un ejemplo con las ventas de hoy para probar el botón.

## Cómo está hecho

- Python + Flask + SQLite, sin servicios externos obligatorios. Plantillas HTML pensadas para celular.
- `app/rutas.py`: optimizador propio (inserción con arrepentimiento + mejoras locales). Se probó contra fuerza bruta. Usa distancia en línea recta × 1.35 a 24 km/h; se puede cambiar por una matriz real de tiempos.
- `app/analisis.py`: inventario, pronóstico (promedio ponderado del mismo día de la semana con tendencia) e indicadores.
- `app/importador.py`: lectura del CSV y corte de inventario.
- Comprobantes: solo JPG, PNG, WEBP o PDF (se revisa el contenido, no solo el nombre), con nombre aleatorio, hasta 8 MB.
- Formularios protegidos contra envíos falsos (token CSRF).

## Pendiente para la versión real

- Ubicación exacta: definir `GOOGLE_MAPS_API_KEY` activa la geocodificación de Google; sin llave se usa el centro de la colonia.
- Mapa real de fondo y tiempos con tráfico (Google Routes u OSRM).
- WhatsApp: hoy abre WhatsApp con el mensaje escrito (enlaces wa.me). Los envíos automáticos requieren la API de WhatsApp Cloud.
- Usuarios y permisos por perfil, respaldos automáticos y despliegue en servidor.

## Demo en GitHub Pages

GitHub Pages no puede correr Python, así que se publica una copia estática de la demo en `docs/`:

```bash
python exportar_pages.py      # vuelve a generar docs/ con datos de prueba al día
```

En GitHub: Settings › Pages › Source: Deploy from a branch › rama `main`, carpeta `/docs` › Save.
Se puede navegar todo; los formularios muestran un aviso en lugar de guardar.
