"""API de demostración. Ejecutar una instancia de Uvicorn con varios consumidores."""
import asyncio
import os
import secrets
from contextlib import asynccontextmanager
from uuid import UUID
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from redis.asyncio import Redis

from app.checkpoints import MemoriaRedis
from app.hitl import aprobar_informe
from app import observability, worker
from graph import construir, modelo_configurado
import seed_db


@asynccontextmanager
async def lifespan(app):
    load_dotenv()
    if not os.getenv("REVIEW_KEY"):
        raise RuntimeError("Configurá REVIEW_KEY en .env para las aprobaciones.")
    if not seed_db.DB_PATH.exists():
        await asyncio.to_thread(seed_db.create_database, seed_db.DB_PATH)
    url = os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0")
    proveedor = observability.configurar()
    try:
        async with Redis.from_url(url, decode_responses=True) as r, Redis.from_url(url) as binario:
            await r.ping()
            app.state.redis = r
            grafo = construir(modelo_configurado(os.getenv("LLM_PROVIDER", "local")),
                              MemoriaRedis(binario), aprobar_informe)
            await worker.recuperar(r)
            cantidad = max(1, min(int(os.getenv("CONSUMIDORES", "5")), 10))
            tareas = [asyncio.create_task(worker.consumir(r, grafo)) for _ in range(cantidad)]
            try:
                yield
            finally:
                for tarea in tareas:
                    tarea.cancel()
                await asyncio.gather(*tareas, return_exceptions=True)
    finally:
        await asyncio.to_thread(observability.cerrar, proveedor)


app = FastAPI(title="PE7 · Informes comerciales", version="1.0", lifespan=lifespan)


class Tarea(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=600)


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approved: StrictBool


@app.get("/health")
async def salud(request: Request):
    return {"redis": await request.app.state.redis.ping(), "mode": os.getenv("LLM_PROVIDER", "local")}


@app.post("/tasks", status_code=202)
async def crear(tarea: Tarea, request: Request):
    identificador = await worker.encolar(request.app.state.redis, tarea.query)
    return {"job_id": identificador, "status": "PENDING"}


@app.get("/tasks/{job_id}")
async def consultar(job_id: UUID, request: Request):
    job = await worker.obtener(request.app.state.redis, str(job_id))
    if not job:
        raise HTTPException(404, "Tarea inexistente o expirada")
    return {campo: job[campo] for campo in ("job_id", "status", "result", "review", "error")}


@app.post("/tasks/{job_id}/approve", status_code=202)
async def revisar(job_id: UUID, revision: Revision, request: Request,
                  x_review_key: str = Header(default="")):
    if not secrets.compare_digest(x_review_key.encode(), os.environ["REVIEW_KEY"].encode()):
        raise HTTPException(403, "Se requiere una clave de revisión válida")
    codigo = await worker.decidir(request.app.state.redis, str(job_id), revision.approved)
    if codigo != 202:
        raise HTTPException(codigo, "Tarea inexistente o sin aprobación pendiente")
    return {"job_id": str(job_id), "status": "PENDING"}
