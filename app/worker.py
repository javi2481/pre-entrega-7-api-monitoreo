"""Cola en Redis, ejecución del grafo y estados de cada trabajo.

Estados: PENDING -> RUNNING -> DONE, REJECTED o FAILED.
Si el grafo se pausa para la revisión humana, el trabajo queda en WAITING_APPROVAL.
"""
import asyncio
import json
import logging
import sqlite3
from uuid import uuid4

import anthropic
import openai
from langchain_core.exceptions import OutputParserException
from langgraph.types import Command
from pydantic import ValidationError
from redis.exceptions import RedisError, WatchError
from graph import config, entrada

TTL = 86400  # segundos: los trabajos y sus checkpoints se guardan 24 horas
TIEMPO_MAXIMO = 180  # segundos que puede durar una ejecución del grafo
COLA = "pe7:cola"  # trabajos esperando un consumidor
ACTIVOS = "pe7:activos"  # trabajos que algún consumidor está procesando
logger = logging.getLogger(__name__)


def clave(identificador):
    return f"pe7:tarea:{identificador}"


async def obtener(redis, identificador):
    valor = await redis.get(clave(identificador))
    if valor is None:
        return None
    return json.loads(valor)


async def guardar(redis, job):
    await redis.set(clave(job["job_id"]), json.dumps(job), ex=TTL)


async def encolar(redis, pregunta):
    identificador = str(uuid4())
    job = {"job_id": identificador, "status": "PENDING", "query": pregunta,
           "result": None, "review": None, "error": None}
    # El estado inicial se guarda antes de encolar, en la misma transacción.
    async with redis.pipeline() as p:
        p.set(clave(identificador), json.dumps(job), ex=TTL)
        p.lpush(COLA, identificador)
        await p.execute()
    return identificador


async def decidir(redis, identificador, aprobado):
    """Registra la decisión del revisor y vuelve a encolar el trabajo. Devuelve un código HTTP.

    WATCH hace que, si dos decisiones llegan a la vez, solo una se guarde (la otra recibe 409).
    """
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
            job["status"] = "PENDING"
            job["decision"] = aprobado
            job["review"] = None
            p.multi()
            p.set(key, json.dumps(job), ex=TTL)
            p.lpush(COLA, identificador)
            await p.execute()
            return 202
        except WatchError:
            return 409


async def armar_entrada(grafo, job):
    """Qué recibe el grafo: la pregunta nueva, o la decisión del revisor si es una reanudación."""
    if "decision" not in job:
        return entrada(job["query"])

    estado = await grafo.aget_state(config(job["job_id"]))
    if estado.interrupts:
        return Command(resume=job["decision"])
    if estado.values.get("aprobado") is not None:
        # La decisión ya se aplicó antes de un corte: se sigue desde el último checkpoint.
        return None
    raise RuntimeError("No existe la pausa a reanudar")


def anotar_resultado(job, salida):
    """Pasa la salida del grafo al trabajo: pausa, rechazo o informe terminado."""
    if salida.get("__interrupt__"):
        job["status"] = "WAITING_APPROVAL"
        job["review"] = salida["__interrupt__"][0].value
    elif salida.get("aprobado") is False:
        job["status"] = "REJECTED"
        job["result"] = salida["respuesta"]
    else:
        job["status"] = "DONE"
        job["result"] = salida["respuesta"]


def mensaje_de_error(exc):
    """Texto para el usuario. El detalle técnico queda en el log."""
    if isinstance(exc, sqlite3.Error):
        causa = "no pude leer la base de datos de la tienda."
    elif isinstance(exc, (openai.AuthenticationError, anthropic.AuthenticationError)):
        # Esperar no lo arregla: hay que corregir la clave.
        return ("No pude completar el informe: el servicio del modelo de lenguaje rechazó la clave. "
                "Revisá la configuración antes de volver a intentar.")
    elif isinstance(exc, (openai.APIError, anthropic.APIError, ValidationError, OutputParserException)):
        causa = "el modelo de lenguaje no respondió o devolvió una respuesta inválida."
    elif isinstance(exc, asyncio.TimeoutError):
        causa = "tardó más de lo permitido."
    else:
        causa = "ocurrió un error inesperado."
    return f"No pude completar el informe: {causa} Intentá de nuevo en unos minutos."


async def procesar(redis, grafo, identificador):
    job = await obtener(redis, identificador)
    if job is None or job["status"] not in ("PENDING", "RUNNING"):
        await redis.lrem(ACTIVOS, 1, identificador)
        return

    job["status"] = "RUNNING"
    await guardar(redis, job)
    try:
        dato = await armar_entrada(grafo, job)
        salida = await asyncio.wait_for(grafo.ainvoke(dato, config(identificador)), timeout=TIEMPO_MAXIMO)
        anotar_resultado(job, salida)
    except Exception as exc:
        # Cualquier error del agente termina en FAILED, así el cliente deja de esperar.
        logger.error("Fallo en el trabajo %s (%s)", identificador, type(exc).__name__)
        job["status"] = "FAILED"
        job["error"] = mensaje_de_error(exc)

    # Estado final y salida de la lista de activos, en una sola transacción.
    async with redis.pipeline() as p:
        p.set(clave(identificador), json.dumps(job), ex=TTL)
        p.lrem(ACTIVOS, 1, identificador)
        await p.execute()


async def recuperar(redis):
    """Al arrancar la (única) instancia, devuelve a la cola los trabajos que quedaron a medias."""
    movido = await redis.rpoplpush(ACTIVOS, COLA)
    while movido is not None:
        movido = await redis.rpoplpush(ACTIVOS, COLA)


async def consumir(redis, grafo):
    identificador = None
    while True:
        try:
            if identificador is None:
                # BRPOPLPUSH saca un trabajo de la cola y lo anota en ACTIVOS en un solo paso:
                # si la API se cae a mitad de camino, recuperar() lo encuentra ahí.
                identificador = await redis.brpoplpush(COLA, ACTIVOS, timeout=2)
            if identificador:
                await procesar(redis, grafo, identificador)
            identificador = None
        except RedisError as exc:
            # Redis se cortó: se conserva el identificador para reintentar el mismo trabajo.
            logger.error("Error de cola (%s)", type(exc).__name__)
            await asyncio.sleep(1)
        except Exception as exc:
            # Un error de otro tipo se repetiría siempre: se sigue con el próximo trabajo.
            logger.error("Error del consumidor (%s)", type(exc).__name__)
            identificador = None
            await asyncio.sleep(1)
