# Chronex

Chronex es una aplicación web para configurar, ejecutar, administrar y analizar experimentos de tiempo de reacción. Permite definir variables dinámicas, recibir participaciones anónimas y consultar resultados descriptivos y exploratorios sin modificar el código para cada experimento.

## Capturas

### Panel de experimentos

![Panel de experimentos de Chronex](docs/screenshots/figura_09_panel_investigador.png)

### Prueba de tiempo de reacción

![Prueba de tiempo de reacción](docs/screenshots/figura_14_prueba_reaccion.png)

### Resumen de resultados

![Resumen de resultados de un experimento](docs/screenshots/figura_15a_resultados_resumen.png)

## Tecnologías

- Python y Django 5.2.
- PostgreSQL 18.
- Bootstrap 5.3.8 servido localmente.
- HTML, CSS y JavaScript para la interfaz y la prueba de reacción.

## Funcionalidades principales

- Autenticación por correo electrónico y roles `ADMIN` y `RESEARCHER`.
- Panel administrativo funcional propio en `/administration/`.
- Gestión y ciclo de vida de experimentos.
- Variables numéricas, booleanas, de opción única y de opción múltiple.
- Participación pública anónima mediante enlace.
- Fases de práctica y de intentos oficiales.
- Resultados individuales y agregados.
- Relaciones exploratorias mediante Pearson y agrupaciones categóricas.
- Exportaciones CSV de participaciones, intentos oficiales y resultados.
- Auditoría de operaciones relevantes.

El análisis disponible es descriptivo y exploratorio. No implementa inferencia estadística ni convierte la medición web en instrumental clínico o de laboratorio.

## Ejecución local

Requisitos recomendados:

- Python compatible con Django 5.2.
- PostgreSQL 18.
- Git.

Desde la raíz del repositorio:

1. Crear y activar un entorno virtual.
2. Instalar las dependencias:

   ```powershell
   python -m pip install -r requirements.txt
   ```

3. Copiar `.env.example` como `.env` y completar la configuración local. No deben incorporarse credenciales reales al repositorio.
4. Crear en PostgreSQL la base indicada por `POSTGRES_DB`.
5. Aplicar las migraciones:

   ```powershell
   python app/manage.py migrate
   ```

6. Crear una cuenta administradora cuando sea necesario:

   ```powershell
   python app/manage.py createsuperuser
   ```

7. Iniciar el servidor:

   ```powershell
   python app/manage.py runserver
   ```

La interfaz administrativa normal de Chronex se encuentra en `/administration/`. Django Admin, disponible en `/admin/`, se reserva como herramienta técnica auxiliar y no reemplaza ese panel funcional.

## Variables de entorno

`.env.example` documenta la configuración esperada para:

- clave secreta, depuración y hosts permitidos;
- conexión con PostgreSQL;
- backend y parámetros de correo electrónico.

El proyecto admite el backend de consola para desarrollo. El envío mediante un proveedor SMTP externo depende de la configuración del entorno y no forma parte de la validación local documentada.

## Datos de demostración

Con el entorno local configurado y `DEBUG=True`, se pueden crear datos sintéticos reproducibles:

```powershell
python app/manage.py seed_demo_experiment
```

El comando genera:

- `[DEMO] Correlaciones TFI`: experimento finalizado con 20 participaciones sintéticas para consultar métricas, Pearson y agrupaciones categóricas.
- `[DEMO] Flujo en vivo`: experimento activo y vacío para recorrer el flujo público.

La ejecución es idempotente. Para regenerar deliberadamente los datos:

```powershell
python app/manage.py seed_demo_experiment --reset
```

Para eliminar únicamente los registros reservados de la demostración:

```powershell
python app/manage.py clear_demo_data
```

Los datos demo son sintéticos y no constituyen evidencia experimental real.

## Pruebas

La suite completa se ejecuta desde la raíz con:

```powershell
Set-Location app
python manage.py test
```

La suite contiene actualmente 553 pruebas. La última ejecución técnica documentada registró las 553 pruebas aprobadas.

## Proceso de desarrollo

Chronex fue construido con Django y PostgreSQL mediante un proceso de desarrollo asistido por IA, iteración y validación funcional. La asistencia se utilizó para apoyar la generación y revisión de código; el trabajo también incluyó comprensión del producto, definición de requisitos, pruebas, detección de problemas, ajustes y verificación de los flujos implementados.

## Alcance validado

Chronex fue validado para ejecución local con Django y PostgreSQL. Los recursos de Bootstrap se sirven desde el propio proyecto, por lo que la interfaz principal no depende de una CDN. No se afirma validación de despliegue productivo, alta disponibilidad, escalabilidad distribuida, endurecimiento operativo ni entrega real mediante un proveedor SMTP externo.
