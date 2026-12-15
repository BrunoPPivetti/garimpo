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


class WebhookRecusado(Exception):
    """401/403/404/410: configuração errada (URL ou autenticação). Repetir não adianta."""

    def __init__(self, status: int):
        super().__init__(status)
        self.status = status


def _post(url: str, headers: dict, corpo) -> bool:
    for espera in (0, 2, 5):
        time.sleep(espera)
        try:
            r = httpx.post(url, json=corpo, headers=headers, timeout=20)
        except Exception as e:
            log.warning("erro no webhook: %s", type(e).__name__)  # não loga a URL (é secreta)
            continue
        if 200 <= r.status_code < 300:
            return True
        log.warning("webhook respondeu %s: %s", r.status_code, r.text[:200].replace("\n", " "))
        if r.status_code in (401, 403, 404, 410):
            raise WebhookRecusado(r.status_code)
        if 400 <= r.status_code < 500 and r.status_code not in (408, 429):
            return False  # formato recusado: repetir o mesmo corpo não muda nada
    return False


def enviar(eventos: list, url, modo: str, incluir_resumo: bool, auth=None,
           auth_header: str = "Authorization", dry_run=False):
    """Retorna (ids entregues com sucesso, código HTTP de recusa de configuração ou None)."""
    if not eventos:
        return [], None
    payloads = [montar_payload(e, incluir_resumo) for e in eventos]
    if dry_run:
        corpo = {"itens": payloads} if modo == "lote" else payloads
        print(json.dumps(corpo, ensure_ascii=False, indent=2))
        return [], None
    if not url:
        raise SystemExit("WEBHOOK_URL não definida (use .env localmente ou Secrets no GitHub).")
    headers = {"Content-Type": "application/json"}
    if auth:
        headers[auth_header or "Authorization"] = auth
    enviados = []
    try:
        if modo == "lote":
            if _post(url, headers, {"itens": payloads}):
                enviados = [e["id"] for e in eventos]
        else:
            for e, p in zip(eventos, payloads):
                if _post(url, headers, p):
                    enviados.append(e["id"])
                time.sleep(1)
    except WebhookRecusado as r:
        return enviados, r.status
    return enviados, None
