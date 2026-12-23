"""Coleta: RSS direto + Google Notícias (busca por site ou por palavra-chave)."""
import asyncio
import calendar
import logging
import os
from datetime import datetime, timezone
from urllib.parse import quote_plus, urlparse

import feedparser
import httpx

from .models import Item
from .textutil import strip_html

log = logging.getLogger("garimpo")

GNEWS = "https://news.google.com/rss/search?q={q}&hl={hl}&gl={gl}&ceid={ceid}"
LANGS = {"pt": ("pt-BR", "BR", "BR:pt-419"), "en": ("en-US", "US", "US:en")}


def gnews_url(q: str, idioma: str = "pt", janela: str = "3h") -> str:
    hl, gl, ceid = LANGS.get(idioma, LANGS["pt"])
    return GNEWS.format(q=quote_plus(f"{q} when:{janela}"), hl=hl, gl=gl, ceid=ceid)


def dominio_de(url: str) -> str:
    host = urlparse(url or "").netloc.lower()
    return host[4:] if host.startswith("www.") else host


def montar_tarefas(cfg: dict) -> list[dict]:
    aj, fontes = cfg["ajustes"], cfg["fontes"]
    janela = aj.get("janela_gnews", "3h")
    tarefas = []
    tematicas = set(aj.get("fontes_tematicas") or [])
    for f in fontes.get("fontes", []):
        if f.get("ativa", True) is False:
            continue
        if f["tipo"] == "rss":
            url, gnews = f["url"], False
        elif f["tipo"] == "gnews_site":
            url = gnews_url(f"site:{f['dominio']}", f.get("idioma", "pt"), f.get("janela", janela))
            gnews = True
        else:
            log.warning("tipo desconhecido em %s: %s", f.get("id"), f["tipo"])
            continue
        tarefas.append({
            "id": f["id"], "tematica": f["id"] in tematicas,
            "nome": f["nome"], "url": url, "gnews": gnews, "busca": False,
            "dominio": f["dominio"], "peso": f.get("peso", 5), "urgente": f.get("urgente", False),
        })
    for idioma in ("pt", "en"):
        for q in (cfg["palavras"].get("buscas_google_news") or {}).get(idioma) or []:
            if not q or not str(q).strip():
                continue
            tarefas.append({
                "nome": f"Google Notícias: {q}", "url": gnews_url(q, idioma, janela),
                "gnews": True, "busca": True, "dominio": None, "peso": None, "urgente": False,
                "tematica": False,
            })
    return tarefas


async def _baixar(client, sem, tarefa):
    async with sem:
        try:
            r = await client.get(tarefa["url"])
            r.raise_for_status()
            return tarefa, feedparser.parse(r.content)
        except Exception as e:  # uma fonte fora do ar não derruba o resto
            log.warning("falha em %s: %s", tarefa["nome"], e)
            return tarefa, None


async def coletar_detalhado(cfg: dict):
    aj = cfg["ajustes"]
    tarefas = montar_tarefas(cfg)
    sem = asyncio.Semaphore(aj.get("concorrencia", 10))
    headers = {"User-Agent": os.getenv("USER_AGENT") or "Mozilla/5.0 (compatible; garimpo-bot/1.0)"}
    async with httpx.AsyncClient(headers=headers, timeout=aj.get("timeout_s", 20),
                                 follow_redirects=True) as client:
        return await asyncio.gather(*[_baixar(client, sem, t) for t in tarefas])


def _peso_publicador(dominio: str, pesos: dict, padrao: int) -> int:
    for d in sorted(pesos, key=len, reverse=True):
        if dominio == d or dominio.endswith("." + d):
            return pesos[d]
    return padrao


def extrair(tarefa: dict, feed, cfg: dict) -> list[Item]:
    pesos = cfg["fontes"].get("peso_publicadores", {})
    padrao = cfg["ajustes"].get("peso_padrao_publicador", 4)
    itens = []
    for e in feed.entries:
        titulo = strip_html(e.get("title", ""))
        link = e.get("link", "")
        if not titulo or not link:
            continue
        src = e.get("source") or {}
        pub_nome, pub_href = src.get("title"), src.get("href")
        if pub_nome and titulo.endswith(f" - {pub_nome}"):  # Google põe " - Veículo" no título
            titulo = titulo[: -len(pub_nome) - 3].rstrip()

        if tarefa["busca"]:  # busca por palavra: o veículo vem do próprio item
            dominio = dominio_de(pub_href) or dominio_de(link)
            fonte = pub_nome or dominio or "Google Notícias"
            peso, urgente = _peso_publicador(dominio, pesos, padrao), False
        else:
            dominio, fonte = tarefa["dominio"], tarefa["nome"]
            peso, urgente = tarefa["peso"], tarefa["urgente"]

        t = e.get("published_parsed") or e.get("updated_parsed")
        publicado = (datetime.fromtimestamp(calendar.timegm(t), timezone.utc)
                     if t else datetime.now(timezone.utc))
        resumo = "" if tarefa["gnews"] else strip_html(e.get("summary", ""))
        itens.append(Item(titulo, link, fonte, dominio, publicado, resumo, peso, urgente,
                          tarefa.get("tematica", False)))
    return itens


async def coletar(cfg: dict):
    resultados = await coletar_detalhado(cfg)
    itens, falhas = [], []
    for tarefa, feed in resultados:
        if feed is None:
            falhas.append(tarefa["nome"])
        else:
            itens.extend(extrair(tarefa, feed, cfg))
    return itens, falhas
