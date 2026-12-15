"""Garimpo: coleta -> descarta lixo -> agrupa repetidas -> dá nota -> envia ao Grok."""
import argparse
import asyncio
import hashlib
import logging
import os
from datetime import datetime, timedelta, timezone

from .collectors import coletar
from .config import STATE_PATH, carregar
from .dedupe import achar_evento
from .scoring import Pontuador, compilar_bloqueio
from .sender import enviar
from .state import Estado
from .textutil import chave_titulo, norm

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger("garimpo")


def _sha(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:12]


def processar(itens, estado: Estado, cfg: dict, agora_ts: int) -> dict:
    """Descarta antigas/repetidas/lixo e agrupa o resto em eventos (dentro do estado)."""
    aj = cfg["ajustes"]
    bloqueio = compilar_bloqueio(cfg["palavras"].get("bloqueio"))
    st = {"novas": 0, "antigas": 0, "bloqueadas": 0}
    for it in itens:
        pub = int(it.publicado.timestamp())
        if agora_ts - pub > aj["idade_maxima_horas"] * 3600:
            st["antigas"] += 1
            continue
        chave = chave_titulo(it.titulo)
        k = _sha(f"{it.dominio}|{chave}")
        if k in estado.vistos:
            continue
        estado.vistos[k] = agora_ts
        st["novas"] += 1
        if bloqueio and bloqueio.search(norm(it.titulo)):
            st["bloqueadas"] += 1
            continue
        eid = achar_evento(estado.eventos, chave, aj["similaridade"])
        if eid is None:
            eid = _sha(chave)
            estado.eventos[eid] = {
                "id": eid, "chave": chave, "titulo": it.titulo, "link": it.link, "fonte": it.fonte,
                "resumo": it.resumo, "publicado": pub, "visto": agora_ts, "dominios": [it.dominio],
                "peso": it.peso, "urgente_fonte": it.urgente_fonte,
                "nota": 0, "urgente": False, "enviado": False,
            }
            continue
        ev = estado.eventos[eid]
        if it.dominio not in ev["dominios"]:
            ev["dominios"].append(it.dominio)
        if it.peso > ev["peso"]:  # a melhor fonte vira a "cara" do evento
            ev.update(titulo=it.titulo, link=it.link, fonte=it.fonte, resumo=it.resumo, peso=it.peso)
        ev["urgente_fonte"] = ev["urgente_fonte"] or it.urgente_fonte
        ev["publicado"] = min(ev["publicado"], pub)
    return st


def proximo_slot(agora: datetime, minutos: int) -> int:
    base = agora.replace(second=0, microsecond=0)
    return int((base + timedelta(minutes=minutos - base.minute % minutos)).timestamp())


def despachar(estado, eventos, aj, dry_run):
    ok, erro = enviar(
        eventos, (os.getenv("WEBHOOK_URL") or "").strip(), aj["modo_webhook"], aj["incluir_resumo"],
        (os.getenv("WEBHOOK_AUTH") or "").strip() or None,
        (os.getenv("WEBHOOK_AUTH_HEADER") or "").strip() or "Authorization", dry_run)
    for eid in ok:
        estado.eventos[eid]["enviado"] = True
    if ok and not dry_run:
        estado.salvar()  # checkpoint: não reenviar se algo falhar depois
    return len(ok), len(eventos) - len(ok), erro


async def principal(dry_run: bool, forcar_lote: bool):
    cfg = carregar()
    aj = cfg["ajustes"]
    estado = Estado.carregar(STATE_PATH)
    agora = datetime.now(timezone.utc)
    ts = int(agora.timestamp())

    itens, falhas = await coletar(cfg)
    if not itens and falhas:
        log.error("nenhuma fonte respondeu (%d falhas); mantendo estado.", len(falhas))
        return
    st = processar(itens, estado, cfg, ts)

    pont = Pontuador(cfg)
    detalhes = {}
    for ev in estado.eventos.values():
        if not ev["enviado"]:
            ev["nota"], ev["urgente"], detalhes[ev["id"]] = pont.pontuar(ev, ts)

    pend = [e for e in estado.eventos.values() if not e["enviado"]]
    relevantes = [e for e in pend if e["nota"] >= aj["nota_minima_lote"]]

    # 1) urgentes: saem na hora
    urgentes = sorted((e for e in pend if e["urgente"]), key=lambda e: -e["nota"])
    n_urg, f_urg, erro_webhook = despachar(
        estado, urgentes[: aj["max_urgentes_por_rodada"]], aj, dry_run)

    # 2) lote a cada 30 min (nos horários :00 e :30)
    n_lote = f_lote = 0
    if not estado.d["proximo_lote"]:
        estado.d["proximo_lote"] = proximo_slot(agora, aj["intervalo_lote_min"])
    if (ts >= estado.d["proximo_lote"] or forcar_lote) and not erro_webhook:
        validos = [e for e in estado.eventos.values()
                   if not e["enviado"] and e["nota"] >= aj["nota_minima_lote"]
                   and ts - e["publicado"] <= aj["expiracao_pendentes_horas"] * 3600]
        validos.sort(key=lambda e: (-e["nota"], -e["publicado"]))
        n_lote, f_lote, erro_webhook = despachar(
            estado, validos[: aj["max_itens_lote"]], aj, dry_run)
        if f_lote == 0 and not dry_run:  # se falhou, tenta de novo na próxima rodada
            estado.d["proximo_lote"] = proximo_slot(agora, aj["intervalo_lote_min"])

    if os.getenv("DEBUG") == "1":
        for e in sorted(estado.eventos.values(), key=lambda e: -e["nota"])[:25]:
            print(f"{e['nota']:>3} {'URG' if e['urgente'] else '   '} {detalhes.get(e['id'], '')} "
                  f"[{len(e['dominios'])} fontes] {e['fonte']}: {e['titulo'][:80]}")

    estado.podar(ts, aj["retencao_horas"] * 3600)
    if not dry_run:
        estado.salvar()
    print(f"[garimpo] {st['novas']} novas | {st['bloqueadas']} descartadas (bloqueio) | "
          f"{st['antigas']} antigas | {len(relevantes)} relevantes em {len(pend)} eventos | "
          f"urgentes enviados: {n_urg} (falhas {f_urg}) | lote: {n_lote} (falhas {f_lote}) | "
          f"fontes com falha: {len(falhas)}")
    if erro_webhook:  # config errada: deixa a execução VERMELHA para você ver
        raise SystemExit(f"ERRO: o webhook recusou (HTTP {erro_webhook}). Confira os secrets "
                         "WEBHOOK_URL / WEBHOOK_AUTH / WEBHOOK_AUTH_HEADER.")


def cli():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="não envia nem salva estado")
    ap.add_argument("--forcar-lote", action="store_true", help="monta o lote agora (bom p/ teste)")
    a = ap.parse_args()
    dry = a.dry_run or os.getenv("DRY_RUN", "").lower() in ("1", "true")
    asyncio.run(principal(dry, a.forcar_lote))


if __name__ == "__main__":
    cli()
