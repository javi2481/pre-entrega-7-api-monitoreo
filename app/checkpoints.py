"""Checkpoints asíncronos en Redis estándar para un único grafo sin subgrafos.

Cada hilo y namespace tiene un hash. Guardamos valores completos, no deltas.
La serialización tipada es la que proporciona LangGraph. No usamos pickle.
"""
from langgraph.checkpoint.base import BaseCheckpointSaver, CheckpointTuple, WRITES_IDX_MAP

TTL = 86400


def clave(cfg):
    c = cfg["configurable"]
    return f"pe7:checkpoint:{c['thread_id']}:{c.get('checkpoint_ns', '')}"


class MemoriaRedis(BaseCheckpointSaver):
    def __init__(self, redis):
        super().__init__()
        self.redis = redis  # conexión binaria

    def codificar(self, valor):
        tipo, datos = self.serde.dumps_typed(valor)
        return tipo.encode() + b"\0" + datos

    def leer(self, contenido):
        tipo, datos = contenido.split(b"\0", 1)
        return self.serde.loads_typed((tipo.decode(), datos))

    async def aput(self, config, checkpoint, metadata, new_versions):
        key = clave(config)
        cid = checkpoint["id"]
        c = config["configurable"]
        padre = c.get("checkpoint_id")
        datos = self.codificar([checkpoint, metadata, padre])
        async with self.redis.pipeline() as pipe:
            pipe.hset(key, mapping={"ultimo": cid, f"paso:{cid}": datos})
            pipe.expire(key, TTL)
            await pipe.execute()
        return {"configurable": {"thread_id": c["thread_id"],
                "checkpoint_ns": c.get("checkpoint_ns", ""), "checkpoint_id": cid}}

    async def aput_writes(self, config, writes, task_id, task_path=""):
        key = clave(config)
        cid = config["configurable"]["checkpoint_id"]
        async with self.redis.pipeline() as pipe:
            for idx, (canal, valor) in enumerate(writes):
                campo = f"salida:{cid}:{task_id}:{WRITES_IDX_MAP.get(canal, idx)}"
                dato = self.codificar([task_id, canal, valor])
                if canal in WRITES_IDX_MAP:
                    pipe.hset(key, campo, dato)
                else:
                    pipe.hsetnx(key, campo, dato)
            pipe.expire(key, TTL)
            await pipe.execute()

    async def aget_tuple(self, config):
        campos = await self.redis.hgetall(clave(config))
        if not campos or b"ultimo" not in campos:
            return None
        c = config["configurable"]
        cid = c.get("checkpoint_id") or campos[b"ultimo"].decode()
        contenido = campos.get(f"paso:{cid}".encode())
        if contenido is None:
            return None
        paso, meta, padre = self.leer(contenido)
        pendientes = [tuple(self.leer(v)) for k, v in sorted(campos.items())
                      if k.startswith(f"salida:{cid}:".encode())]
        def con_id(identificador):
            return {"configurable": {"thread_id": c["thread_id"],
                    "checkpoint_ns": c.get("checkpoint_ns", ""), "checkpoint_id": identificador}}
        return CheckpointTuple(con_id(cid), paso, meta, con_id(padre) if padre else None, pendientes)

    async def adelete_thread(self, thread_id):
        await self.redis.delete(f"pe7:checkpoint:{thread_id}:")
