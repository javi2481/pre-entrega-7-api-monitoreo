"""Pausa antes de exponer un informe que supere el umbral de la demostración."""
import os
from langgraph.types import interrupt


async def aprobar_informe(estado):
    limite = int(os.getenv("UMBRAL_REVISION", "100000"))
    total = estado["analisis"]["total"]
    if total < limite:
        return {"aprobado": True, "motivo": "Dentro del umbral automático."}

    # Al reanudar, LangGraph vuelve a ejecutar este nodo desde el principio.
    # Por eso no hay efectos antes de interrupt: la segunda vez, interrupt devuelve la decisión.
    decision = interrupt({"pregunta": "¿Autorizás mostrar el informe comercial?",
                          "motivo": f"El total alcanzó el umbral de ${limite}."})
    if decision is True:
        return {"aprobado": True, "motivo": "El revisor aprobó el informe."}
    return {"aprobado": False, "motivo": "El revisor rechazó el informe."}
