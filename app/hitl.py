"""Pausa antes de exponer un informe que supere el umbral de la demostración."""
import os
from langgraph.types import interrupt


def aprobar_informe(estado):
    limite = int(os.getenv("UMBRAL_REVISION", "100000"))
    total = estado["analisis"]["total"]
    if total < limite:
        return {"aprobado": True, "motivo": "Dentro del umbral automático."}
    # El nodo vuelve a ejecutarse al reanudar. Evitamos efectos antes de interrupt.
    decision = interrupt({"pregunta": "¿Autorizás mostrar el informe comercial?",
                          "motivo": f"El total alcanzó el umbral de ${limite}."})
    return {"aprobado": decision is True, "motivo": "Decisión del revisor recibida."}
