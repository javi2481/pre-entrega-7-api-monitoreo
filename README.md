# PE7 · API asíncrona para informes comerciales

**Javier Berrone · AI Engineering · Python 3.12**

[![Pruebas](https://github.com/javi2481/pre-entrega-7-api-monitoreo/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/javi2481/pre-entrega-7-api-monitoreo/actions/workflows/tests.yml)

El usuario pide un informe y recibe un identificador al instante. Un consumidor en segundo plano ejecuta el sistema multiagente de la [PE6](https://github.com/javi2481/pre-entrega-6-orquestador-multiagente) y Redis guarda el estado del trabajo y los checkpoints del grafo. Si el total del cliente alcanza el umbral de revisión, el grafo se pausa con `interrupt` y el informe queda oculto hasta que una persona lo aprueba. Phoenix recibe una traza por ejecución, con el costo calculado a partir de los tokens. Una tarea con aprobación deja dos: hasta la pausa y desde la decisión.

**Evidencia de la corrida real con `gpt-4o-mini`** · [Costo por ejecución](screenshots/openai_01_costo_por_ejecucion.png) · [p95, costo y tokens](screenshots/openai_02_p95_y_costo.png) · [Traza por nodo](screenshots/openai_03_traza_por_nodo.png) · [Tokens por llamada](screenshots/openai_04_tokens_por_llamada.png) · [Respuestas](screenshots/carga_openai.json) · [Métricas exportadas de Phoenix](screenshots/metricas_phoenix_openai.json)

## Qué pide la consigna y dónde está

| Requisito | Implementación |
|---|---|
| Endpoint asíncrono que encola y devuelve un `job_id` | `POST /tasks` en [app/main.py](app/main.py) guarda el estado inicial y encola en una misma transacción ([worker.py](app/worker.py), `encolar`). Responde 202 sin esperar al grafo. |
| Estado del trabajo en Redis, con FAILED ante errores | [app/worker.py](app/worker.py): PENDING → RUNNING → DONE, REJECTED o FAILED. Cualquier excepción del agente o un tiempo mayor a 180 s termina en FAILED, con un mensaje claro en `error`. Si Redis se corta, el consumidor reintenta el mismo trabajo cuando vuelve. |
| Checkpoints de LangGraph en Redis | `AsyncRedisSaver` de `langgraph-checkpoint-redis`, con vencimiento a las 24 h ([app/main.py](app/main.py)). |
| Trazas de cada nodo | OpenInference instrumenta LangChain y LangGraph y envía a Phoenix ([app/observability.py](app/observability.py)). |
| Revisión humana | Nodo con `interrupt` en [app/hitl.py](app/hitl.py). `POST /tasks/{id}/approve` reanuda con `Command(resume=...)`. Sobrevive a un reinicio de la API. |
| 5 peticiones concurrentes, costo y p95 | [scripts/carga.py](scripts/carga.py) y las capturas de [screenshots/](screenshots). |

## Probar con Docker Compose

Requisitos: Docker con Compose. Los servicios usan los puertos 8000 (API) y 6006 (Phoenix), solo en `127.0.0.1`.

1. Copiá `.env.example` a `.env` y completá `REVIEW_KEY` con un valor propio. Con `LLM_PROVIDER=local` funciona sin API externa: las decisiones las toman reglas locales y no hay tokens. Para usar el modelo, poné `LLM_PROVIDER=openai` y completá `OPENAI_API_KEY` y `OPENAI_MODEL=gpt-4o-mini`. Las dos son obligatorias en ese modo: si falta una, la API no arranca. Usá un `PHOENIX_PROJECT` nuevo en cada tanda para que el p95 no mezcle ejecuciones.
2. Desde la raíz: `docker compose up --build`. Phoenix puede tardar hasta un minuto en responder la primera vez. Después abrí [Swagger](http://127.0.0.1:8000/docs), [health](http://127.0.0.1:8000/health) y [Phoenix](http://127.0.0.1:6006).
3. En otra terminal, en la misma carpeta:

```bash
docker compose exec api python scripts/carga.py      # 5 peticiones concurrentes
docker compose exec api python scripts/revision.py   # crea una tarea crítica y muestra su ID
```

Para comprobar que la aprobación sobrevive a un reinicio, ejecutá `docker compose restart api`, esperá a que responda health y reemplazá `ID_RECIBIDO` por el ID impreso:

```bash
docker compose exec api python scripts/revision.py --id ID_RECIBIDO --decision aprobar
```

Con `--decision rechazar` el trabajo termina en REJECTED sin mostrar cifras. `docker compose down` detiene los servicios y conserva los volúmenes de Redis y Phoenix.

## Ejecución sin Docker

También hace falta el `.env` del paso 1, o al menos la variable `REVIEW_KEY`: sin ella la API no arranca. Redis tiene que incluir los módulos Search y JSON, que trae Redis 8. Sin `redis-server` instalado, alcanza con un contenedor:

```bash
docker run -d --rm --name redis-pe7 -p 127.0.0.1:6379:6379 redis:8-alpine
python -m pip install -r requirements-dev.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
# En otra terminal
python scripts/carga.py --salida resultados/mi_carga.json
python scripts/revision.py
```

`REDIS_URL` tiene que apuntar a la **base 0**, porque RediSearch no crea índices en otras bases. La API lo valida al arrancar. Para Phoenix podés usar el servicio de Compose (`docker compose up phoenix`) o, en otro entorno, `pip install arize-phoenix==23.2.0` y `python -m phoenix.server.main serve`. Si sin Docker no querés trazas, poné `PHOENIX_ENABLED=false`.

## Abrir el dashboard de Phoenix

Con `docker compose up --build`, Phoenix ya queda en marcha y conectado a la API. Para ver las trazas:

1. Generá ejecuciones: `docker compose exec api python scripts/carga.py`.
2. Abrí <http://127.0.0.1:6006>. No pide usuario ni contraseña. Desde la terminal: `start http://127.0.0.1:6006` en Windows, `open` en macOS o `xdg-open` en Linux.
3. Entrá al proyecto con el nombre de `PHOENIX_PROJECT`. La pestaña *Traces* lista las ejecuciones y *Metrics* muestra la latencia y el costo.

Si la API corre sin Docker, levantá solo Phoenix con `docker compose up -d phoenix`. Compose también pide el `.env` con `REVIEW_KEY` para ese comando.

Ninguna variable de observabilidad es obligatoria, porque todas tienen un valor por defecto:

| Variable | Valor por defecto | Para qué sirve |
|---|---|---|
| `PHOENIX_ENABLED` | `true` | Con `false` no se envían trazas. |
| `PHOENIX_PROJECT` | `pe7-tienda` | Proyecto de Phoenix donde se agrupan las trazas. |
| `PHOENIX_ENDPOINT` | `http://127.0.0.1:6006/v1/traces` | Colector OTLP. Compose lo reemplaza por `http://phoenix:6006/v1/traces`. |

El costo y los tokens solo aparecen con un modelo real (`LLM_PROVIDER=openai`, `OPENAI_API_KEY` y `OPENAI_MODEL`). En modo local se ven las trazas y la latencia.

## Endpoints

| Solicitud | Resultado |
|---|---|
| `POST /tasks` con `{"query": "Informe de Carlos García"}` | HTTP 202, `job_id` y PENDING |
| `GET /tasks/{id}` | Estado, resultado, revisión pendiente o error. Durante la pausa el resultado es nulo. |
| `POST /tasks/{id}/approve` con `{"approved": true}` y la cabecera `X-Review-Key` | HTTP 202 y reanudación. Con `false` termina en REJECTED. |
| `GET /health` | Conexión a Redis y modo de ejecución. |

Una clave de revisión inválida recibe 403, un ID desconocido 404 y una segunda decisión 409. Si Redis no contesta, todos los endpoints responden 503. Si dos decisiones llegan a la vez, `WATCH` deja pasar solo una.

## Cómo se resuelve una tarea

```mermaid
flowchart TD
    A[POST /tasks] --> B[(Redis: estado y cola)]
    B --> C[Consumidor asíncrono]
    C --> D{Supervisor}
    D --> I[Investigador]
    D --> N[Analista]
    D --> V[Validar]
    I --> D
    N --> D
    V --> D
    D -->|Informe validado| H{Aprobación}
    D -->|Falta información| F[Síntesis]
    H -->|Debajo del umbral| F
    H -->|Umbral alcanzado| P[interrupt: pausa en Redis]
    P --> R[POST /approve]
    R -->|Command resume| H
    F --> B
    B --> Q[GET /tasks/id]
```

El supervisor es un LLM que elige entre las rutas que el código permite en cada estado. Decide al inicio (investigar o aclarar) y al cierre (finalizar, aclarar o pedir el detalle), y nunca puede cerrar sin validación. El investigador primero descarta con palabras clave lo que está fuera de alcance (períodos, comparaciones, rankings, un pedido puntual). Después interpreta la pregunta con el LLM y elige con tool calling qué herramientas de lectura usar sobre SQLite. El código revisa esa elección: solo acepta pedidos de un cliente que salga de la pregunta. La validación compara cada cifra con la fuente. Si el supervisor decide aclarar con el informe ya validado, la respuesta muestra igual el informe, y por eso ese camino también pasa por la aprobación.

La aprobación es una regla de demostración. El umbral de $100.000 se configura con `UMBRAL_REVISION`. Carlos García suma $140.000 en pedidos válidos y activa la pausa, mientras que Ana López suma $14.500 y pasa directo. El sistema no ejecuta transacciones.

## Corrida real con `gpt-4o-mini`

El 28 de diciembre de 2026 a las 20:58 (GMT-3) lancé las 5 peticiones concurrentes de [scripts/carga.py](scripts/carga.py) contra `docker compose up`, con el proyecto exclusivo `pe7-final-gpt-4o-mini`. Las 5 terminaron en DONE. Hubo 37 llamadas a `gpt-4o-mini-2024-07-18`.

| Métrica de Phoenix | Valor |
|---|---:|
| Trazas | 5, sin errores |
| Latencia p50 / **p95** | 9,14 s / **10,84 s** |
| **Costo total** | **USD 0,003240** |
| Tokens | 17.158 de prompt y 1.111 de completion |

| Ejecución | Latencia | Tokens | Costo (USD) |
|---|---:|---:|---:|
| Producto más caro del último pedido de Juan Pérez y promedio | 11,19 s | 4.280 | 0,000755 |
| Informe de compras de Ana López | 9,46 s | 3.584 | 0,000674 |
| Producto más caro del último pedido de la cliente 102 y porcentaje | 9,14 s | 3.649 | 0,000647 |
| Promedio y último pedido de Marta García | 8,14 s | 3.405 | 0,000588 |
| ¿Cuánto pidió Lucía Fernández? | 8,07 s | 3.351 | 0,000576 |

El cliente midió **11,24 s de p95** de punta a punta, incluida la cola y las consultas de estado cada 50 ms. Con cinco datos, el método de rango más próximo toma el mayor. Es una muestra chica: sirve para comprobar el flujo, no para estimar la latencia de producción.

### Cómo leer el costo y el p95 en Phoenix

- **p95:** pestaña *Metrics*, gráfico *Trace latency*. Pasando el mouse sobre el punto del día aparecen p50, p95 y p99 ([captura](screenshots/openai_02_p95_y_costo.png)).
- **Costo:** Phoenix lo calcula solo a partir de los tokens y del precio del modelo. La columna *total cost* de la pestaña *Traces* muestra "<$0.01" porque redondea los montos menores a un centavo. Al pasar el mouse sobre cada celda aparece el monto con cuatro decimales. La [captura](screenshots/openai_01_costo_por_ejecucion.png) une cinco recortes de esa tabla, uno por ejecución (la fila resaltada).
- **Valores exactos:** los de las tablas de arriba salen de la API GraphQL de Phoenix (`costSummary` y `latencyMsQuantile`). Están exportados en [metricas_phoenix_openai.json](screenshots/metricas_phoenix_openai.json).

### Dónde se concentran la latencia y los tokens

| Nodo | Llamadas al LLM | Tokens | % | Tiempo de LLM |
|---|---:|---:|---:|---:|
| Investigador | 19 | 9.162 | 50 % | 22,5 s |
| Supervisor | 12 | 8.255 | 45 % | 17,2 s |
| Analista | 6 | 852 | 5 % | 5,5 s |
| Validar, síntesis y aprobación | 0 | 0 | — | menos de 15 ms cada uno |

Casi toda la latencia viene de las llamadas al modelo, porque las consultas a SQLite y la validación tardan milisegundos. El investigador consume la mitad de los tokens: interpreta la pregunta y después hace una llamada por cada paso del tool calling, reenviando la conversación. El supervisor le sigue, porque decide al inicio y al cierre con su instrucción completa. La consulta de Juan Pérez fue la más cara: el analista pidió el detalle de artículos y tuvo que calcular de nuevo. La primera optimización a medir sería evitar la última llamada del investigador, que solo confirma que terminó. El [árbol de una traza](screenshots/openai_03_traza_por_nodo.png) muestra cada nodo con sus herramientas y los tokens de cada llamada.

El 22 de diciembre, con el grafo anterior, la misma carga hizo 17 llamadas, tuvo un p95 de 6,15 s y costó USD 0,001017. La decisión inicial del supervisor y el tool calling explican la diferencia: el modelo decide más, a cambio de más tiempo y tokens.

## Revisión humana y persistencia

El nodo de aprobación no tiene efectos antes de `interrupt`, porque LangGraph lo vuelve a ejecutar al reanudar. La decisión se guarda en Redis y el trabajo vuelve a la cola. El consumidor lee el checkpoint y reanuda con `Command(resume=decision)` en el mismo `thread_id`.

Pruebas con `gpt-4o-mini` del 28 de diciembre, con el grafo actual en Docker Compose:

- **Pausa y reinicio:** dos tareas de Carlos García quedaron en WAITING_APPROVAL, maté el contenedor de la API con SIGKILL y lo volví a levantar. La aprobación sin clave recibió 403, la aprobación 202 y la repetida 409. Una terminó en DONE con $140.000 y la otra, rechazada, en REJECTED.
- **Trabajos en curso:** maté la API con tres trabajos en RUNNING. Al arrancar, los trabajos que quedaron en la lista de activos vuelven a la cola y los tres terminaron en DONE.
- **Reinicio normal:** otra tarea en pausa sobrevivió a `docker compose restart api` y terminó en DONE al aprobarla.

## Decisiones de implementación

- **Grafo.** Es el de la PE6 del 24 de diciembre: supervisor con LLM al inicio y al cierre y tool calling en el investigador. `contribuciones` registra qué aportó cada agente, incluida la aprobación. La PE7 agrega el nodo de aprobación y la inyección del checkpointer.
- **Alcance.** Lo decide el código con palabras clave, igual que en la PE6. Al probar que lo decidiera `gpt-4o-mini`, rechazó por error 7 de 10 veces "¿Cuánto pidió Lucía Fernández?". Las palabras clave no reconocen todo: "¿Cuánto gastó Ana López este verano?" pasa el filtro y el informe trae el total de todo el historial.
- **Errores.** En la PE6 cada nodo atrapa sus errores y responde con un mensaje. Acá no, por dos motivos: el trabajo terminaría en DONE en vez de FAILED, y la pausa de LangGraph también es una excepción, así que atraparla mostraría el informe sin aprobar. El mensaje claro lo arma el worker.
- **Consumidores.** Cinco tareas asíncronas dentro de la misma instancia de Uvicorn toman trabajos con `BRPOPLPUSH`. La recuperación puede reejecutar un trabajo, y eso es seguro porque las herramientas solo leen datos.
- **Checkpoints.** `AsyncRedisSaver` reemplazó a un adaptador propio. Necesita Redis con Search y JSON, en la base 0.
- **Phoenix en Compose.** La imagen 23.2.0 activa la autenticación por defecto y rechazaba las trazas con 401. Para esta demo local se desactiva con `PHOENIX_ENABLE_AUTH=false`. En un entorno compartido habría que activarla y configurar una API key del colector.
- **Fuente de datos.** SQLite con datos ficticios. En [docs/recorrido.md](docs/recorrido.md) explico qué reutilicé de entregas anteriores y por qué no hace falta una base vectorial.

## Pruebas

`pytest` está en `requirements-dev.txt`, que también instala las dependencias de `requirements.txt`. En un entorno limpio con Python 3.12:

```bash
python -m venv .venv
source .venv/bin/activate          # En PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python -m pytest -q                # 62 pasan y 14 se saltean, porque falta Redis
```

Para correr la suite completa, levantá un Redis 8 dedicado y definí `TEST_REDIS_URL` con la **base 0**:

```bash
docker run -d --rm --name redis-pe7-tests -p 127.0.0.1:6390:6379 redis:8-alpine
export TEST_REDIS_URL=redis://127.0.0.1:6390/0      # En PowerShell: $env:TEST_REDIS_URL = "redis://127.0.0.1:6390/0"
python -m pytest -q                                 # 76 pasan
docker stop redis-pe7-tests
```

Las pruebas del grafo usan el modo local y un LLM simulado, así que no llaman a ninguna API ni necesitan el `.env`. Las 14 que se saltean sin Redis son las de integración con FastAPI. La suite cubre la reanudación, el rechazo, la doble decisión, la clave de revisión inválida, el FAILED por errores de la base y del modelo, la clave del modelo rechazada, un corte de Redis, la separación de hilos, el bloqueo del atajo "aclarar" sin aprobación y la base de Redis distinta de 0. Las cifras con el modelo real de este README vienen de las corridas descriptas arriba, no de los tests.

**Registro de la suite completa:** `72 passed` en [GitHub Actions](https://github.com/javi2481/pre-entrega-7-api-monitoreo/actions/runs/52836692857), con Python 3.12 y Redis 8, el 30 de diciembre de 2026. El 2 de enero de 2027 dio el mismo resultado en un clon nuevo del repositorio, con Python 3.12.10 en Windows 11 y un entorno virtual vacío.

**Registro del recorrido con Docker Compose:** el 2 de enero de 2027, en el mismo clon, con la imagen construida sin caché, volúmenes vacíos y `LLM_PROVIDER=local`. Las variables se pasaron con un archivo de Compose temporal en lugar del `.env`. Las 5 peticiones concurrentes terminaron en DONE, la tarea crítica quedó en WAITING_APPROVAL, sobrevivió a `docker compose restart api` y terminó en DONE al aprobarla. Phoenix recibió 7 trazas: 5 de la carga y 2 de la tarea con aprobación. Ese día repetí el recorrido con el `.env` y `gpt-4o-mini`, fijando `OPENAI_MODEL` y `PHOENIX_PROJECT` en otro archivo temporal. Los estados fueron los mismos y las 7 trazas sumaron 21.589 tokens y USD 0,003811.

## Límites

- Demo local con datos ficticios. No exponerla a internet: los endpoints de creación y consulta no tienen autenticación y Phoenix corre sin login.
- La aprobación protege la entrega del resultado por la API. Quien opere Redis o Phoenix puede ver los datos intermedios.
- Una sola instancia de Uvicorn. La recuperación de trabajos al arrancar asume que no hay otra instancia leyendo la misma cola.
- Cada tarea es una conversación nueva: `thread_id` es el `job_id`. Una pregunta de seguimiento como "¿Y su último pedido?" tiene que nombrar al cliente.
- El modelo interpreta las preguntas. Por ejemplo, ante "Resumen de Carlos García y última compra válida", `gpt-4o-mini` decidió sumar el producto más caro. Las cifras igual pasan por la validación contra SQLite.
- Al cierre, el supervisor a veces antepone un aviso innecesario ("El informe no incluye...") a un informe que sí responde. El informe se muestra completo, y si alcanza el umbral pasa igual por la aprobación.

## Corrida local sin LLM

Antes de la corrida real medí la misma carga en modo local: 5 trazas, p95 de 0,13 s en Phoenix y USD 0, porque no hay tokens. Esas capturas quedan en [screenshots/local/](screenshots/local) como referencia del flujo sin modelo. No sirven como evidencia de costo.

## Verificación manual con OpenAI en GitHub

El propietario puede abrir [Actions → Verificar con OpenAI](https://github.com/javi2481/pre-entrega-7-api-monitoreo/actions/workflows/openai.yml) y ejecutar **Run workflow** sobre `main`. La prueba hace una consulta de ejemplo a través de FastAPI y Redis y comprueba el total y el promedio del cliente ficticio 102.

La clave se configura en **Settings → Secrets and variables → Actions → New repository secret** con el nombre `OPENAI_API_KEY`. El modelo por defecto es `gpt-4o-mini` y se puede cambiar con la variable de repositorio `OPENAI_MODEL`. Solo el paso manual recibe la clave: los tests de cada push y pull request funcionan sin ella. Esta prueba desactiva las trazas. Para medir costo y latencia con Phoenix, seguí las instrucciones de carga de arriba.
