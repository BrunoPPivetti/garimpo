"""Envio ao agente do Grok por webhook: UMA chamada por disparo, com várias notícias.
Cada chamada ativa o agente (e gasta crédito), então NÃO há repetição automática."""
import json
import logging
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


def enviar(eventos: list, url, incluir_resumo: bool, auth=None,
           auth_header: str = "Authorization", dry_run=False):
    """Faz UM POST com {"itens": [...]}. Retorna (entregue, status de recusa de configuração|None)."""
    corpo = {"itens": [montar_payload(e, incluir_resumo) for e in eventos]}
    if dry_run:
        print(json.dumps(corpo, ensure_ascii=False, indent=2))
        return False, None
    if not url:
        raise SystemExit("WEBHOOK_URL não definida (use .env localmente ou Secrets no GitHub).")
    headers = {"Content-Type": "application/json"}
    if auth:
        headers[auth_header or "Authorization"] = auth
    try:
        r = httpx.post(url, json=corpo, headers=headers, timeout=30)
    except (httpx.ConnectError, httpx.ConnectTimeout):
        log.warning("não conectou ao webhook; tentará de novo na próxima rodada")
        return False, None  # nada chegou ao agente: seguro tentar depois
    except httpx.TimeoutException:
        # O pedido saiu, mas a resposta não voltou: o agente provavelmente foi acionado.
        # Reenviar duplicaria a ativação (e o custo), então consideramos entregue.
        log.warning("webhook sem resposta em 30s; assumindo entregue para não duplicar")
        return True, None
    except Exception as e:
        log.warning("erro no webhook: %s", type(e).__name__)  # não loga a URL (é secreta)
        return False, None
    if 200 <= r.status_code < 300:
        return True, None
    log.warning("webhook respondeu %s: %s", r.status_code, r.text[:200].replace("\n", " "))
    return False, (r.status_code if r.status_code in (401, 403, 404, 410) else None)
