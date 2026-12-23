"""Garimpo: coleta -> descarta lixo -> agrupa repetidas -> dá nota -> envia ao Grok."""
import argparse
import asyncio
import hashlib
import logging
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .collectors import coletar
from .config import STATE_PATH, carregar
from .dedupe import achar_evento, filtrar_repetidas
from .scoring import Pontuador, compilar_alternacao, lista_bloqueio
from .sender import enviar
from .state import Estado
from .textutil import chave_titulo, norm

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger("garimpo")
SP = ZoneInfo("America/Sao_Paulo")


def _sha(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:12]


def processar(itens, estado: Estado, cfg: dict, agora_ts: int) -> dict:
    """Descarta antigas/repetidas/lixo e agrupa o resto em eventos (dentro do estado)."""
    aj = cfg["ajustes"]
    bloqueio = compilar_alternacao(lista_bloqueio(cfg))
    gate = compilar_alternacao(cfg["palavras"].get("tema_mercado"))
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
        tema = gate is None or bool(gate.search(norm(f"{it.titulo} {it.resumo}")))
        eid = achar_evento(estado.eventos, chave, aj["similaridade"])
        if eid is None:
            eid = _sha(chave)
            estado.eventos[eid] = {
                "id": eid, "chave": chave, "titulo": it.titulo, "link": it.link, "fonte": it.fonte,
                "resumo": it.resumo, "publicado": pub, "visto": agora_ts, "dominios": [it.dominio],
                "peso": it.peso, "urgente_fonte": it.urgente_fonte,
                "nota": 0, "urgente": False, "enviado": False,
                "tema": tema, "tematica": it.tematica,
            }
            continue
        ev = estado.eventos[eid]
        if it.dominio not in ev["dominios"]:
            ev["dominios"].append(it.dominio)
        if it.peso > ev["peso"]:  # a melhor fonte vira a "cara" do evento
            ev.update(titulo=it.titulo, link=it.link, fonte=it.fonte, resumo=it.resumo, peso=it.peso)
        ev["urgente_fonte"] = ev["urgente_fonte"] or it.urgente_fonte
        ev["tema"] = bool(ev.get("tema")) or tema
        ev["tematica"] = bool(ev.get("tematica")) or it.tematica
        ev["publicado"] = min(ev["publicado"], pub)
    return st


def proximo_slot(agora: datetime, minutos: int) -> int:
    base = agora.replace(second=0, microsecond=0)
    return int((base + timedelta(minutes=minutos - base.minute % minutos)).timestamp())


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

    if not estado.d["proximo_lote"]:
        estado.d["proximo_lote"] = proximo_slot(agora, aj["intervalo_lote_min"])
    lote_devido = ts >= estado.d["proximo_lote"] or forcar_lote
    cooldown_ok = ts - estado.d["ultimo_envio"] >= aj["cooldown_urgente_min"] * 60

    pend = [e for e in estado.eventos.values() if not e["enviado"]]
    relevantes = [e for e in pend if e["nota"] >= aj["nota_minima_lote"]]
    fora_tema = sum(1 for e in pend if pont.gate is not None
                    and not (e.get("tema") or e.get("tematica")))
    vivos = [e for e in relevantes + [e for e in pend if e["urgente"] and e not in relevantes]
             if ts - e["publicado"] <= aj["expiracao_pendentes_horas"] * 3600]

    # Quem entra na (única) chamada: no horário do lote, tudo; fora dele, só urgentes (com cooldown).
    if lote_devido:
        fila = vivos
    elif cooldown_ok:
        fila = [e for e in vivos if e["urgente"]]
    else:
        fila = []
    fila.sort(key=lambda e: (not e["urgente"], -e["nota"], -e["publicado"]))

    # Sem repetição: corta o que é parecido com algo enviado nas últimas horas ou já na fila.
    recentes = [v["c"] for v in estado.d["enviados"].values()]
    fila, repetidas = filtrar_repetidas(fila, recentes, aj["similaridade_envio"])
    if not dry_run:
        for e in repetidas:
            e["enviado"] = True  # não volta mais
    selecionados = fila[: aj["max_itens_lote"]]

    hoje = datetime.now(SP).strftime("%Y-%m-%d")
    if estado.d["contagem"].get("dia") != hoje:
        estado.d["contagem"] = {"dia": hoje, "n": 0}
    cont = estado.d["contagem"]

    entregue, erro_webhook = False, None
    if selecionados and cont["n"] >= aj["max_chamadas_dia"]:
        log.warning("limite diário de %d chamadas ao agente atingido; nada enviado.",
                    aj["max_chamadas_dia"])
    elif selecionados:
        entregue, erro_webhook = enviar(
            selecionados, (os.getenv("WEBHOOK_URL") or "").strip(), aj["incluir_resumo"],
            (os.getenv("WEBHOOK_AUTH") or "").strip() or None,
            (os.getenv("WEBHOOK_AUTH_HEADER") or "").strip() or "Authorization", dry_run)
        if entregue and not dry_run:
            for e in selecionados:
                e["enviado"] = True
                estado.d["enviados"][e["id"]] = {"c": e["chave"], "t": ts}
            estado.d["ultimo_envio"] = ts
            cont["n"] += 1
            estado.salvar()  # checkpoint: não reenviar se algo falhar depois

    # o horário do lote só avança se não ficou nada para tentar de novo
    if lote_devido and not dry_run and (entregue or not selecionados) \
            and ts >= estado.d["proximo_lote"]:
        estado.d["proximo_lote"] = proximo_slot(agora, aj["intervalo_lote_min"])

    if os.getenv("DEBUG") == "1":
        for e in sorted(estado.eventos.values(), key=lambda e: -e["nota"])[:25]:
            print(f"{e['nota']:>3} {'URG' if e['urgente'] else '   '} {detalhes.get(e['id'], '')} "
                  f"[{len(e['dominios'])} fontes] {e['fonte']}: {e['titulo'][:80]}")

    estado.podar(ts, aj["retencao_horas"] * 3600, aj["memoria_enviados_horas"] * 3600)
    if not dry_run:
        estado.salvar()
    chamada = f"SIM, 1 chamada com {len(selecionados)} notícias" if entregue else "não"
    print(f"[garimpo] {st['novas']} novas | {st['bloqueadas']} descartadas (bloqueio) | "
          f"{st['antigas']} antigas | {len(relevantes)} relevantes em {len(pend)} eventos "
          f"({fora_tema} fora do tema) | "
          f"repetidas barradas: {len(repetidas)} | ativou o agente: {chamada} | "
          f"chamadas hoje: {cont['n']}/{aj['max_chamadas_dia']} | fontes com falha: {len(falhas)}")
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
