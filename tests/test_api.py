"""Integración con una instancia de Redis 8 dedicada a pruebas, en la base 0.

AsyncRedisSaver usa RediSearch, que solo crea índices en la base 0.
Las pruebas no borran datos: cada tarea usa un ID nuevo.
"""
import os
import sqlite3
import time
from uuid import uuid4
import httpx
import openai
import pytest
from fastapi.testclient import TestClient
from langchain_core.runnables import RunnableLambda
from redis.exceptions import ConnectionError as CorteDeRedis
from app import main, worker
from app.main import app
from tools import research

pytestmark = pytest.mark.skipif(not os.getenv("TEST_REDIS_URL"),
                                reason="Definí TEST_REDIS_URL para la integración")


@pytest.fixture(autouse=True)
def configurar(monkeypatch):
    monkeypatch.setenv("REDIS_URL", os.environ["TEST_REDIS_URL"])
    monkeypatch.setenv("PHOENIX_ENABLED", "false")
    monkeypatch.setenv("LLM_PROVIDER", "local")
    monkeypatch.setenv("REVIEW_KEY", "clave-local-test")
    monkeypatch.setenv("UMBRAL_REVISION", "100000")


def enviar(c, query):
    r = c.post("/tasks", json={"query": query})
    assert r.status_code == 202 and r.json()["status"] == "PENDING"
    return "/tasks/" + r.json()["job_id"]


def esperar(c, ruta):
    for _ in range(150):
        r = c.get(ruta).json()
        if r["status"] not in ("PENDING", "RUNNING"):
            return r
        time.sleep(.05)
    pytest.fail("La tarea no terminó")


def test_consulta():
    with TestClient(app) as c:
        assert c.get("/health").json()["redis"]
        job = esperar(c, enviar(c, "Ana López"))
        assert job["status"] == "DONE" and "14.500" in job["result"]
        assert c.post("/tasks", json={"query": "  "}).status_code == 422
        assert c.get("/tasks/" + str(uuid4())).status_code == 404


@pytest.mark.parametrize("decision,estado", [(True, "DONE"), (False, "REJECTED")])
def test_pausa_y_reinicio(decision, estado):
    with TestClient(app) as c:
        path = enviar(c, "Carlos García")
        job = esperar(c, path)
        assert job["status"] == "WAITING_APPROVAL" and job["result"] is None
        assert c.post(path + "/approve", json={"approved": True}).status_code == 403
    with TestClient(app) as c:
        assert esperar(c, path)["status"] == "WAITING_APPROVAL"
        kwargs = dict(json={"approved": decision}, headers={"X-Review-Key": "clave-local-test"})
        assert c.post(path + "/approve", **kwargs).status_code == 202
        assert c.post(path + "/approve", **kwargs).status_code == 409
        job = esperar(c, path)
        assert job["status"] == estado, job
        assert ("140.000" in job["result"]) == decision


def test_rechaza_una_base_distinta_de_cero(monkeypatch):
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:6379/3")
    with pytest.raises(RuntimeError, match="base 0"):
        with TestClient(app):
            pass


def test_fallo_controlado(monkeypatch):
    with TestClient(app) as c:
        def fallar(_):
            raise RuntimeError("Prueba intencional")
        monkeypatch.setattr(worker, "entrada", fallar)
        job = esperar(c, enviar(c, "Ana López"))
        assert job["status"] == "FAILED" and "error inesperado" in job["error"]
        assert job["result"] is None


def test_corte_de_redis_no_pierde_el_trabajo(monkeypatch):
    # Redis falla dos veces cuando el consumidor ya tomó el trabajo. Al volver, tiene que terminarlo.
    guardar = worker.guardar
    cortes = [1, 2]

    async def guardar_con_cortes(redis, job):
        if cortes:
            cortes.pop()
            raise CorteDeRedis("Corte intencional")
        await guardar(redis, job)

    monkeypatch.setattr(worker, "guardar", guardar_con_cortes)
    with TestClient(app) as c:
        job = esperar(c, enviar(c, "Ana López"))
        assert job["status"] == "DONE" and "14.500" in job["result"]
    assert cortes == []


def test_fallo_de_la_base_dentro_del_grafo(monkeypatch):
    def sin_base():
        raise sqlite3.OperationalError("unable to open database file")

    monkeypatch.setattr(research, "conectar", sin_base)
    with TestClient(app) as c:
        job = esperar(c, enviar(c, "Ana López"))
    assert job["status"] == "FAILED" and job["result"] is None
    assert "no pude leer la base de datos" in job["error"]
    assert "unable to open" not in job["error"]  # el detalle técnico no llega al usuario


class ModeloCaido:
    """Imita al LLM cuando el proveedor no responde. No llama a ninguna API."""
    def with_structured_output(self, esquema):
        def fallar(_):
            raise openai.APIConnectionError(request=httpx.Request("POST", "http://prueba"))
        return RunnableLambda(fallar)

    def bind_tools(self, herramientas):
        return self.with_structured_output(None)


def test_fallo_del_modelo_dentro_del_grafo(monkeypatch):
    monkeypatch.setattr(main, "modelo_configurado", lambda modo: ModeloCaido())
    with TestClient(app) as c:
        job = esperar(c, enviar(c, "Ana López"))
    assert job["status"] == "FAILED" and job["result"] is None
    assert "el modelo de lenguaje no respondió" in job["error"]


def test_health_sin_redis_responde_503(monkeypatch):
    async def sin_redis():
        raise CorteDeRedis("Corte intencional")

    with TestClient(app, raise_server_exceptions=False) as c:
        monkeypatch.setattr(app.state.redis, "ping", sin_redis)
        assert c.get("/health").status_code == 503


@pytest.mark.parametrize("metodo,ruta,cuerpo", [
    ("POST", "/tasks", {"query": "Ana López"}),
    ("GET", f"/tasks/{uuid4()}", None),
    ("POST", f"/tasks/{uuid4()}/approve", {"approved": True}),
])
def test_tareas_sin_redis_responden_503(monkeypatch, metodo, ruta, cuerpo):
    async def get_sin_redis(key):
        raise CorteDeRedis("Corte intencional")

    def pipeline_sin_redis():
        raise CorteDeRedis("Corte intencional")

    with TestClient(app, raise_server_exceptions=False) as c:
        monkeypatch.setattr(app.state.redis, "get", get_sin_redis)
        monkeypatch.setattr(app.state.redis, "pipeline", pipeline_sin_redis)
        r = c.request(metodo, ruta, json=cuerpo, headers={"X-Review-Key": "clave-local-test"})
        monkeypatch.undo()  # el cierre de la API vuelve a usar Redis
    assert r.status_code == 503
    assert r.json() == {"detail": "Redis no responde"}


class ModeloSinClave(ModeloCaido):
    """Imita al proveedor cuando rechaza la API key (401)."""
    def with_structured_output(self, esquema):
        def fallar(_):
            respuesta = httpx.Response(401, request=httpx.Request("POST", "http://prueba"))
            raise openai.AuthenticationError("Incorrect API key", response=respuesta, body=None)
        return RunnableLambda(fallar)


def test_clave_del_modelo_rechazada(monkeypatch):
    monkeypatch.setattr(main, "modelo_configurado", lambda modo: ModeloSinClave())
    with TestClient(app) as c:
        job = esperar(c, enviar(c, "Ana López"))
    assert job["status"] == "FAILED" and job["result"] is None
    assert "rechazó la clave" in job["error"]
    assert "minutos" not in job["error"]  # esperar no lo arregla
    assert "Incorrect API key" not in job["error"]


def test_tiempo_maximo_agotado(monkeypatch):
    monkeypatch.setattr(worker, "TIEMPO_MAXIMO", 0)
    with TestClient(app) as c:
        job = esperar(c, enviar(c, "Ana López"))
    assert job["status"] == "FAILED" and "tardó más de lo permitido" in job["error"]
