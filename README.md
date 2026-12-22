# PE7 · API asíncrona para informes comerciales

**Rodolfo Javier Berrone · AI Engineering · Python 3.12**

El usuario solicita un informe y recibe un identificador. Mientras Redis conserva el estado, un consumidor ejecuta el grafo de la PE6. Si el total alcanza el umbral de revisión, la API oculta el informe hasta recibir una decisión humana.

**Evidencia de la corrida local** · [Cinco consultas](screenshots/01_cinco_consultas.png) · [Latencia p95](screenshots/02_p95_y_costo.png) · [Detalle de la delegación](screenshots/03_delegacion.png) · [Respuestas en JSON](screenshots/carga_local.json)

## Probar con Docker Compose

1. Copiá `.env.example` a `.env` y completá `REVIEW_KEY` con un valor propio. Conservá `LLM_PROVIDER=local` para la demostración sin API externa. La clave de revisión se usa únicamente en el endpoint de aprobación.
2. Ejecutá `docker compose up --build` desde la raíz. Esperá a que Phoenix termine de iniciar y abrí [Swagger](http://127.0.0.1:8000/docs) y [Phoenix](http://127.0.0.1:6006).
3. Desde otra terminal, en la misma carpeta:

```bash
docker compose exec api python scripts/carga.py
docker compose exec api python scripts/revision.py
```

La segunda instrucción crea el informe de Carlos García y muestra su ID. Para probar persistencia, ejecutá `docker compose restart api`, esperá a que responda [health](http://127.0.0.1:8000/health) y reemplazá ID_RECIBIDO por el valor impreso.

```bash
docker compose exec api python scripts/revision.py --id ID_RECIBIDO --decision aprobar
```

También podés crear otra solicitud y usar `--decision rechazar`. Al terminar, `docker compose down` detiene los servicios y conserva los volúmenes. Se probó la ejecución con procesos locales de Python, Redis y Phoenix. El arranque conjunto con Compose queda pendiente de prueba.

## Ejecución sin Docker

En un entorno de Python 3.12, instalá `python -m pip install -r requirements-dev.txt`. Iniciá un Redis dedicado y configurá `REDIS_URL`. En otro entorno instalá `python -m pip install arize-phoenix==23.2.0` y ejecutá `python -m phoenix.server.main serve`. Si ambos servicios usan sus puertos predeterminados, las direcciones de `.env.example` ya sirven. Configurá la clave de revisión y ejecutá desde la raíz:

```bash
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
# En otra terminal con el entorno del proyecto activo
python scripts/carga.py --salida resultados/mi_carga.json
python scripts/revision.py
```

Para hacer una corrida con LLM configurá `LLM_PROVIDER=openai`, `OPENAI_API_KEY` y `OPENAI_MODEL` o las variables equivalentes de Anthropic. Elegí un modelo con salida estructurada. Asigná un nombre nuevo a `PHOENIX_PROJECT`, reiniciá la API y repetí el script de carga. Con Compose, recreá el contenedor de la API para cargar el nuevo entorno. Las llamadas pueden generar costos. Una ejecución local sin tokens no permite estimar el gasto con un modelo comercial.

## Cómo se resuelve una tarea

```mermaid
flowchart TD
    A[POST /tasks] --> B[(Redis)]
    B --> C[Consumidor asíncrono]
    C --> D[Supervisor de PE6]
    D --> I[Investigador]
    D --> N[Analista]
    I --> D
    N --> D
    D --> V{Validación}
    V -->|Corregir| D
    V -->|Aprobado| H{Umbral}
    H -->|Bajo| F[Síntesis]
    H -->|Alcanzado| P[Pausa en Redis]
    P --> R{Revisión humana}
    R -->|Autorizar| F
    R -->|Denegar| X[Rechazado]
    X --> B
    F --> B
    B --> Q[GET /tasks/id]
```

La aprobación es una regla de demostración. El umbral de $100.000 se configura con `UMBRAL_REVISION`. Carlos García suma $140.000 en pedidos válidos y activa la pausa. Ana López suma $14.500 y pasa directamente. El caso no ejecuta transacciones financieras.

| Solicitud | Resultado |
|---|---|
| `POST /tasks` con `{"query":"Informe de Carlos García"}` | HTTP 202, identificador y PENDING |
| `GET /tasks/{id}` | Estado, resultado, revisión o error. Durante la pausa el resultado es nulo. |
| `POST /tasks/{id}/approve` con `{"approved":true}` y cabecera `X-Review-Key` | HTTP 202 y reanudación. Con false termina en REJECTED. |
| `GET /health` | Conexión a Redis y modo de ejecución |

Una clave de revisión inválida recibe 403, un ID desconocido 404 y una segunda decisión 409. Un fallo del grafo termina en FAILED y la API comunica la clase de error. Las cinco consultas de carga se eligieron por debajo del umbral para medir la ejecución completa sin incluir el tiempo de una persona.

### Decisiones de implementación

- [API](app/main.py) y [consumidores](app/worker.py). Redis recibe la tarea y guarda su estado en una transacción. Cinco consumidores asíncronos procesan la cola por defecto. Los trabajos interrumpidos se recuperan al iniciar una única instancia. La recuperación admite reejecución, por lo que las herramientas solo leen datos.
- [Grafo](graph.py) y [estado](state.py). Se reutiliza el constructor de la PE6. El investigador y el analista trabajan sobre contratos separados. Las reglas de consistencia están en [validation.py](validation.py).
- [Checkpoints](app/checkpoints.py). Implementé un adaptador asíncrono de BaseCheckpointSaver sobre hashes Redis con serialización tipada. Guarda el estado y las escrituras pendientes por hilo durante 24 horas. Está acotado al grafo de esta práctica, sin búsqueda histórica ni subgrafos. La prueba local usó Redis 6.2.14. El servicio de Compose usa Redis 8.
- [Aprobación](app/hitl.py). La pausa usa `interrupt` y se reanuda con `Command(resume=...)` en el mismo hilo. Una transacción con WATCH evita aceptar dos decisiones. Se probó apagar el proceso de la API, iniciarlo de nuevo y aprobar el trabajo pendiente.
- [Observabilidad](app/observability.py). OpenInference instrumenta LangChain y LangGraph. Se conservan todas las trazas de esta demostración. El proyecto de Phoenix debe ser exclusivo de cada tanda para medir el p95 sin mezclar ejecuciones.
- [Recorrido](docs/recorrido.md). Qué reutilicé desde la PE1 y por qué la fuente comercial es SQLite.

## Lectura de la prueba de carga

El 22 de diciembre de 2026 usé [cinco peticiones concurrentes](scripts/carga.py). Phoenix registró **5 trazas correctas**. El gráfico de latencia mostró **0,13 s de p95** con el redondeo del panel. Cada encabezado de traza indicó **USD 0**. Se usó el modo local, sin llamadas a modelos comerciales ni tokens facturables. El gráfico agregado de costo aparece sin datos. Para demostrar el costo calculado a partir de tokens todavía hace falta una corrida con un proveedor.

| Informe | Duración en Phoenix | Costo visible | Captura del detalle |
|---|---:|---:|---|
| Ana, producto del último pedido | 129 ms | USD 0 | [Ejecución 1](screenshots/costo_1.png) |
| Lucía, sin pedidos | 116 ms | USD 0 | [Ejecución 2](screenshots/costo_2.png) |
| Marta, resumen | 122 ms | USD 0 | [Ejecución 3](screenshots/costo_3.png) |
| Juan, producto y promedio | 138 ms | USD 0 | [Ejecución 4](screenshots/costo_4.png) |
| Ana, resumen | 128 ms | USD 0 | [Ejecución 5](screenshots/costo_5.png) |

El cliente midió **177,66 ms de p95** de punta a punta. Incluye la aceptación, la cola y las consultas de estado cada 50 ms. Se usó el método de rango más próximo, que con cinco datos toma el mayor. La muestra es pequeña y sirve para comprobar el flujo.

En la traza de Juan, la primera investigación llevó 21 ms y la segunda 9 ms. El cálculo aparece por debajo de 1 ms. Una mejora a evaluar sería traer los artículos en la primera consulta cuando el usuario pide expresamente el producto más caro. Esto ahorraría una segunda delegación. El tiempo del LLM queda por medir.

![Cinco trazas y p95 en Phoenix](screenshots/02_p95_y_costo.png)

## Pruebas y límites

Ejecutá `python -m pytest -q`. Para incluir las pruebas de integración, definí antes `TEST_REDIS_URL` con una base dedicada y accesible, por ejemplo `redis://127.0.0.1:6379/14`. La automatización de GitHub incluye Redis como servicio. Las pruebas cubren reanudación, rechazo, doble decisión, errores y separación de hilos. La llamada de prueba al SDK usa un transporte HTTP simulado.

La API está pensada para una demostración local con datos ficticios. No exponerla a internet ni cargar datos personales. La aprobación protege la entrega del resultado por la API. Los operadores de Redis y Phoenix pueden ver los datos intermedios. Los endpoints de creación y consulta carecen de autenticación de usuarios. Usar una instancia de Uvicorn y un Redis dedicado.

## Verificación manual con OpenAI en GitHub

El propietario puede abrir [Actions → Verificar con OpenAI](https://github.com/javi2481/pre-entrega-7-api-monitoreo/actions/workflows/openai.yml) y ejecutar **Run workflow** sobre `main`. La prueba realiza una consulta de ejemplo a través de FastAPI y Redis y comprueba el total y el promedio del cliente ficticio 102. Una consulta puede generar varias llamadas facturables al modelo.

La clave se configura en **Settings → Secrets and variables → Actions → New repository secret** con el nombre `OPENAI_API_KEY`. El modelo predeterminado es `gpt-6-luna` y se puede cambiar con la variable de repositorio `OPENAI_MODEL`. Solo el paso manual de prueba recibe la clave. Los tests de cada push y pull request funcionan sin ella. Para una copia local se usa el archivo privado `.env`.

Esta prueba individual desactiva la exportación de trazas. Para medir el costo y la latencia de cinco peticiones con Phoenix, seguí las instrucciones de carga anteriores.
