"""Revisión humana desde la terminal.

Sin argumentos crea una tarea crítica (Carlos García supera el umbral) y muestra su ID:
    python scripts/revision.py
Con --id y --decision aprueba o rechaza esa tarea:
    python scripts/revision.py --id ID_RECIBIDO --decision aprobar
"""
import argparse
import os
import time

import httpx
from dotenv import load_dotenv

PREGUNTA_CRITICA = "Resumen de Carlos García y última compra válida"


def crear(cliente):
    r = cliente.post("/tasks", json={"query": PREGUNTA_CRITICA})
    r.raise_for_status()
    return r.json()["job_id"]


def decidir(cliente, job_id, decision):
    aprobado = decision == "aprobar"
    r = cliente.post(f"/tasks/{job_id}/approve", json={"approved": aprobado},
                     headers={"X-Review-Key": os.environ["REVIEW_KEY"]})
    r.raise_for_status()
    return r.json()["job_id"]


def esperar(cliente, job_id):
    """Consulta el estado cada 250 ms hasta que deja de estar en PENDING o RUNNING."""
    for _ in range(800):
        job = cliente.get(f"/tasks/{job_id}").raise_for_status().json()
        if job["status"] not in ("PENDING", "RUNNING"):
            return job
        time.sleep(0.25)
    raise TimeoutError(job_id)


def main():
    load_dotenv()
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--id")
    parser.add_argument("--decision", choices=["aprobar", "rechazar"])
    args = parser.parse_args()

    # --id y --decision van juntos, o no va ninguno.
    if args.id and not args.decision:
        parser.error("Falta --decision para el trabajo indicado.")
    if args.decision and not args.id:
        parser.error("Falta --id del trabajo a revisar.")

    with httpx.Client(base_url=args.url, trust_env=False) as cliente:
        if args.id:
            job_id = decidir(cliente, args.id, args.decision)
        else:
            job_id = crear(cliente)
        print("Trabajo", job_id)
        print(esperar(cliente, job_id))


if __name__ == "__main__":
    main()
