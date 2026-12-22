"""Cinco tareas simultáneas de bajo importe. Mide el tiempo observado por el cliente."""
import argparse
import asyncio
import json
import math
import time
from pathlib import Path

import httpx

PREGUNTAS = [
    "Informe de compras de Ana López",
    "Producto más caro del último pedido de Juan Pérez y promedio de compra",
    "Promedio y último pedido de Marta García",
    "¿Cuánto pidió Lucía Fernández?",
    "Producto más caro del último pedido de la cliente 102 y porcentaje del último pedido",
]


async def lanzar(cliente, pregunta):
    inicio = time.perf_counter()
    r = await cliente.post("/tasks", json={"query": pregunta})
    r.raise_for_status()
    aceptada = time.perf_counter()
    identificador = r.json()["job_id"]
    while time.perf_counter() - inicio < 200:
        r = await cliente.get(f"/tasks/{identificador}")
        r.raise_for_status()
        job = r.json()
        if job["status"] not in ("PENDING", "RUNNING"):
            return {**job, "query": pregunta, "aceptacion_ms": round((aceptada - inicio)*1000, 2),
                    "total_ms": round((time.perf_counter() - inicio)*1000, 2)}
        await asyncio.sleep(0.05)
    raise TimeoutError(identificador)


async def carga(url, destino):
    async with httpx.AsyncClient(base_url=url, timeout=30, trust_env=False) as cliente:
        salud = (await cliente.get("/health")).raise_for_status().json()
        salidas = await asyncio.gather(*(lanzar(cliente, p) for p in PREGUNTAS))
    tiempos = sorted(r["total_ms"] for r in salidas)
    resumen = {"modo": salud["mode"], "peticiones": len(salidas),
               "p95_cliente_ms": tiempos[math.ceil(.95 * len(tiempos)) - 1],
               "metodo": "Rango más próximo. Incluye cola y consulta de estado cada 50 ms.",
               "costo_api_usd": 0 if salud["mode"] == "local" else None,
               "resultados": salidas}
    if destino:
        archivo = Path(destino)
        archivo.parent.mkdir(parents=True, exist_ok=True)
        archivo.write_text(json.dumps(resumen, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(resumen, ensure_ascii=False, indent=2))
    if any(r["status"] != "DONE" for r in salidas):
        raise SystemExit("Hay trabajos sin terminar. Revisá los estados antes de usar la métrica.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--salida", help="Ruta opcional para guardar el JSON")
    args = parser.parse_args()
    asyncio.run(carga(args.url, args.salida))
