"""API de demostración. Ejecutar una instancia de Uvicorn con varios consumidores."""
import asyncio
import os
import secrets
from contextlib import asynccontextmanager
from uuid import UUID
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from langgraph.checkpoint.redis.aio import AsyncRedisSaver
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.hitl import aprobar_informe
from app import observability, worker
from graph import construir, modelo_configurado
import seed_db


def base_de_redis(url: str) -> int:
    """Número de base de la URL: redis://host:6379/0 -> 0. No se conecta a Redis."""
    opciones = Redis.from_url(url).connection_pool.connection_kwargs
    return int(opciones.get("db", 0))


def cantidad_de_consumidores() -> int:
    """CONSUMIDORES del .env, entre 1 y 10. Por defecto 5: uno por petición de la prueba de carga."""
    cantidad = int(os.getenv("CONSUMIDORES", "5"))
    if cantidad < 1:
        return 1
    if cantidad > 10:
        return 10
    return cantidad


def iniciar_consumidores(redis, grafo) -> list:
    """Cada consumidor es una tarea asíncrona que toma trabajos de la cola."""
    tareas = []
    for _ in range(cantidad_de_consumidores()):
        tareas.append(asyncio.create_task(worker.consumir(redis, grafo)))
    return tareas


async def detener_consumidores(tareas: list):
    for tarea in tareas:
        tarea.cancel()
    await asyncio.gather(*tareas, return_exceptions=True)


@asynccontextmanager
async def lifespan(app):
    load_dotenv()
    if not os.getenv("REVIEW_KEY"):
        raise RuntimeError("Configurá REVIEW_KEY en .env para las aprobaciones.")
    if not seed_db.DB_PATH.exists():
        await asyncio.to_thread(seed_db.create_database, seed_db.DB_PATH)
    url = os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0")
    if base_de_redis(url) != 0:
        raise RuntimeError("REDIS_URL debe usar la base 0: RediSearch no crea índices en otras bases.")
    proveedor = observability.configurar()
    try:
        # Dos usos de Redis: `r` para la cola y el estado de los trabajos,
        # y `memoria` para los checkpoints de LangGraph (vencen a las 24 h, en minutos).
        # Al entrar, AsyncRedisSaver crea sus índices de búsqueda si no existen.
        ttl_checkpoints = {"default_ttl": worker.TTL // 60}
        async with Redis.from_url(url, decode_responses=True) as r, \
                AsyncRedisSaver.from_conn_string(url, ttl=ttl_checkpoints) as memoria:
            await r.ping()
            app.state.redis = r
            modelo = modelo_configurado(os.getenv("LLM_PROVIDER", "local"))
            grafo = construir(modelo, memoria, aprobar_informe)
            await worker.recuperar(r)
            tareas = iniciar_consumidores(r, grafo)
            try:
                yield
            finally:
                await detener_consumidores(tareas)
    finally:
        await asyncio.to_thread(observability.cerrar, proveedor)


app = FastAPI(title="PE7 · Informes comerciales", version="1.0", lifespan=lifespan)


@app.exception_handler(RedisError)
async def redis_no_responde(request: Request, exc: RedisError):
    """Si Redis se corta, cualquier endpoint responde 503 en lugar de un 500."""
    return JSONResponse({"detail": "Redis no responde"}, status_code=503)


class Tarea(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=600)


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approved: StrictBool


@app.get("/health")
async def salud(request: Request):
    conectado = await request.app.state.redis.ping()
    return {"redis": conectado, "mode": os.getenv("LLM_PROVIDER", "local")}


@app.post("/tasks", status_code=202)
async def crear(tarea: Tarea, request: Request):
    identificador = await worker.encolar(request.app.state.redis, tarea.query)
    return {"job_id": identificador, "status": "PENDING"}


@app.get("/tasks/{job_id}")
async def consultar(job_id: UUID, request: Request):
    job = await worker.obtener(request.app.state.redis, str(job_id))
    if not job:
        raise HTTPException(404, "Tarea inexistente o expirada")
    # Solo se devuelven estos campos: la pregunta y la decisión quedan internas.
    return {"job_id": job["job_id"], "status": job["status"], "result": job["result"],
            "review": job["review"], "error": job["error"]}


@app.post("/tasks/{job_id}/approve", status_code=202)
async def revisar(job_id: UUID, revision: Revision, request: Request,
                  x_review_key: str = Header(default="")):
    # compare_digest compara en tiempo constante: no deja adivinar la clave midiendo tiempos.
    if not secrets.compare_digest(x_review_key.encode(), os.environ["REVIEW_KEY"].encode()):
        raise HTTPException(403, "Se requiere una clave de revisión válida")
    codigo = await worker.decidir(request.app.state.redis, str(job_id), revision.approved)
    if codigo != 202:
        raise HTTPException(codigo, "Tarea inexistente o sin aprobación pendiente")
    return {"job_id": str(job_id), "status": "PENDING"}
