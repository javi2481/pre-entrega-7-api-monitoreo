"""Cola Redis, ejecución del grafo y transiciones del trabajo."""
import asyncio
import json
import logging
from uuid import uuid4

from langgraph.types import Command
from redis.exceptions import WatchError
from graph import config, entrada
from app.checkpoints import TTL

COLA = "pe7:cola"
ACTIVOS = "pe7:activos"
logger = logging.getLogger(__name__)


def clave(identificador):
    return f"pe7:tarea:{identificador}"


async def obtener(redis, identificador):
    valor = await redis.get(clave(identificador))
    return json.loads(valor) if valor else None


async def encolar(redis, pregunta):
    identificador = str(uuid4())
    job = {"job_id": identificador, "status": "PENDING", "query": pregunta,
           "result": None, "review": None, "error": None}
    async with redis.pipeline() as p:
        p.set(clave(identificador), json.dumps(job), ex=TTL)
        p.lpush(COLA, identificador)
        await p.execute()
    return identificador


async def decidir(redis, identificador, aprobado):
    """La comparación y el cambio de estado impiden dos aprobaciones simultáneas."""
    key = clave(identificador)
    async with redis.pipeline() as p:
        try:
            await p.watch(key)
            contenido = await p.get(key)
            if not contenido:
                return 404
            job = json.loads(contenido)
            if job["status"] != "WAITING_APPROVAL":
                return 409
            job.update(status="PENDING", decision=aprobado, review=None)
            p.multi()
            p.set(key, json.dumps(job), ex=TTL)
            p.lpush(COLA, identificador)
            await p.execute()
            return 202
        except WatchError:
            return 409


async def procesar(redis, grafo, identificador):
    job = await obtener(redis, identificador)
    if not job or job["status"] not in ("RUNNING", "PENDING"):
        await redis.lrem(ACTIVOS, 1, identificador)
        return
    job["status"] = "RUNNING"
    await redis.set(clave(identificador), json.dumps(job), ex=TTL)
    try:
        cfg = config(identificador)
        dato = entrada(job["query"])
        if "decision" in job:
            # Si ya se procesó el comando antes de un corte, recuperar el último estado.
            snapshot = await grafo.aget_state(cfg)
            if snapshot.interrupts:
                dato = Command(resume=job["decision"])
            elif snapshot.values.get("aprobado") is not None:
                dato = None
            else:
                raise RuntimeError("No existe la pausa a reanudar")
        salida = await asyncio.wait_for(grafo.ainvoke(dato, cfg), timeout=180)
        if salida.get("__interrupt__"):
            job.update(status="WAITING_APPROVAL", review=salida["__interrupt__"][0].value)
        else:
            estado = "REJECTED" if salida.get("aprobado") is False else "DONE"
            job.update(status=estado, result=salida["respuesta"])
    except Exception as exc:
        logger.error("Fallo en el trabajo %s (%s)", identificador, type(exc).__name__)
        job.update(status="FAILED", error=type(exc).__name__)
    async with redis.pipeline() as p:
        p.set(clave(identificador), json.dumps(job), ex=TTL)
        p.lrem(ACTIVOS, 1, identificador)
        await p.execute()


async def recuperar(redis):
    """En el arranque de la única instancia, recuperar trabajos que quedaron en curso."""
    while await redis.rpoplpush(ACTIVOS, COLA):
        pass


async def consumir(redis, grafo):
    while True:
        try:
            identificador = await redis.brpoplpush(COLA, ACTIVOS, timeout=2)
            if identificador:
                await procesar(redis, grafo, identificador)
        except Exception as exc:
            logger.error("Error de cola (%s)", type(exc).__name__)
            await asyncio.sleep(1)
