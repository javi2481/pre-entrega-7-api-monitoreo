"""Prueba de carga: cinco tareas simultáneas de bajo importe (no activan la revisión humana).

Mide el tiempo que ve el cliente. El costo por ejecución y el p95 de cada traza se leen en Phoenix.

    python scripts/carga.py --salida screenshots/carga.json
"""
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
TIEMPO_MAXIMO = 200  # segundos que se espera cada tarea


def milisegundos(desde, hasta):
    return round((hasta - desde) * 1000, 2)


def percentil_95(tiempos):
    """Método del rango más próximo: con cinco datos, el p95 es el mayor."""
    ordenados = sorted(tiempos)
    posicion = math.ceil(0.95 * len(ordenados))  # posición contando desde 1
    return ordenados[posicion - 1]


async def lanzar(cliente, pregunta):
    """Crea la tarea y consulta su estado cada 50 ms hasta que termina."""
    inicio = time.perf_counter()
    r = await cliente.post("/tasks", json={"query": pregunta})
    r.raise_for_status()
    aceptada = time.perf_counter()
    identificador = r.json()["job_id"]

    while time.perf_counter() - inicio < TIEMPO_MAXIMO:
        r = await cliente.get(f"/tasks/{identificador}")
        r.raise_for_status()
        job = r.json()
        if job["status"] not in ("PENDING", "RUNNING"):
            job["query"] = pregunta
            job["aceptacion_ms"] = milisegundos(inicio, aceptada)
            job["total_ms"] = milisegundos(inicio, time.perf_counter())
            return job
        await asyncio.sleep(0.05)
    raise TimeoutError(identificador)


async def carga(url, destino):
    async with httpx.AsyncClient(base_url=url, timeout=30, trust_env=False) as cliente:
        salud = (await cliente.get("/health")).raise_for_status().json()
        # gather lanza las cinco tareas a la vez y espera a que terminen todas.
        salidas = await asyncio.gather(*(lanzar(cliente, p) for p in PREGUNTAS))

    tiempos = []
    for salida in salidas:
        tiempos.append(salida["total_ms"])

    # En modo local no hay llamadas facturables. Con un proveedor, el costo se lee en Phoenix.
    if salud["mode"] == "local":
        costo = 0
    else:
        costo = None

    resumen = {"modo": salud["mode"], "peticiones": len(salidas),
               "p95_cliente_ms": percentil_95(tiempos),
               "metodo": "Rango más próximo. Incluye cola y consulta de estado cada 50 ms.",
               "costo_api_usd": costo,
               "resultados": salidas}
    if destino:
        archivo = Path(destino)
        archivo.parent.mkdir(parents=True, exist_ok=True)
        archivo.write_text(json.dumps(resumen, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(resumen, ensure_ascii=False, indent=2))

    for salida in salidas:
        if salida["status"] != "DONE":
            raise SystemExit("Hay trabajos sin terminar. Revisá los estados antes de usar la métrica.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--salida", help="Ruta opcional para guardar el JSON")
    args = parser.parse_args()
    asyncio.run(carga(args.url, args.salida))
