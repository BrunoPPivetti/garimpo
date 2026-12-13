"""Envio ao agente do Grok por webhook. Só devolve como 'enviado' o que recebeu 2xx."""
import json
import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

from .textutil import truncar

log = logging.getLogger("garimpo")
SP = ZoneInfo("America/Sao_Paulo")


def montar_payload(ev: dict, incluir_resumo: bool = True) -> dict:
    p = {
        "titulo": ev["titulo"],
        "fonte": ev["fonte"],
        "link": ev["link"],
        "horario": datetime.fromtimestamp(ev["publicado"], SP).isoformat(timespec="seconds"),
        "nota": int(ev["nota"]),
        "urgente": bool(ev["urgente"]),
    }
    if incluir_resumo and ev.get("resumo"):
        p["resumo"] = truncar(ev["resumo"], 280)
    return p


def _post(url: str, headers: dict, corpo) -> bool:
    for espera in (0, 2, 5):
        time.sleep(espera)
        try:
            r = httpx.post(url, json=corpo, headers=headers, timeout=20)
            if 200 <= r.status_code < 300:
                return True
            log.warning("webhook respondeu %s", r.status_code)
        except Exception as e:
            log.warning("erro no webhook: %s", type(e).__name__)  # não loga a URL (é secreta)
    return False


def enviar(eventos: list, url, modo: str, incluir_resumo: bool, auth=None, dry_run=False) -> list:
    """Retorna os ids dos eventos entregues com sucesso."""
    if not eventos:
        return []
    payloads = [montar_payload(e, incluir_resumo) for e in eventos]
    if dry_run:
        corpo = {"itens": payloads} if modo == "lote" else payloads
        print(json.dumps(corpo, ensure_ascii=False, indent=2))
        return []
    if not url:
        raise SystemExit("WEBHOOK_URL não definida (use .env localmente ou Secrets no GitHub).")
    headers = {"Content-Type": "application/json"}
    if auth:
        headers["Authorization"] = auth
    if modo == "lote":
        return [e["id"] for e in eventos] if _post(url, headers, {"itens": payloads}) else []
    enviados = []
    for e, p in zip(eventos, payloads):
        if _post(url, headers, p):
            enviados.append(e["id"])
        time.sleep(1)
    return enviados
