"""Crea una tarea crítica, o aprueba/rechaza una existente por ID."""
import argparse
import os
import time
from dotenv import load_dotenv
import httpx

if __name__ == "__main__":
    load_dotenv()
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--id")
    parser.add_argument("--decision", choices=["aprobar", "rechazar"])
    args = parser.parse_args()
    if bool(args.id) != bool(args.decision):
        parser.error("Usá --id y --decision juntos, o ninguno para crear una tarea.")
    with httpx.Client(base_url=args.url, trust_env=False) as c:
        if args.id:
            r = c.post(f"/tasks/{args.id}/approve", json={"approved": args.decision == "aprobar"},
                       headers={"X-Review-Key": os.environ["REVIEW_KEY"]})
        else:
            r = c.post("/tasks", json={"query": "Resumen de Carlos García y última compra válida"})
        r.raise_for_status()
        job_id = r.json()["job_id"]
        print("Trabajo", job_id)
        for _ in range(800):
            job = c.get(f"/tasks/{job_id}").raise_for_status().json()
            if job["status"] not in ("PENDING", "RUNNING"):
                print(job)
                break
            time.sleep(.25)
        else:
            raise TimeoutError(job_id)
