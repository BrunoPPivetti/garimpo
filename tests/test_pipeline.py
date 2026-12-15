import asyncio
import json
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

import feedparser

from garimpo import main as M
from garimpo.collectors import extrair, gnews_url
from garimpo.config import carregar
from garimpo.models import Item
from garimpo.scoring import Pontuador
from garimpo.state import Estado

AGORA = datetime.now(timezone.utc)


def item(titulo, dominio="infomoney.com.br", peso=6, urgente=False, min_atras=5, fonte=None):
    return Item(titulo, f"https://x/{abs(hash(titulo + dominio))}", fonte or dominio, dominio,
                AGORA - timedelta(minutes=min_atras), "", peso, urgente)


def test_pipeline_agrupa_bloqueia_pontua(tmp_path):
    cfg = carregar()
    est = Estado({}, tmp_path / "s.json")
    ts = int(AGORA.timestamp())
    itens = [
        item("Copom mantém Selic em 15% e sinaliza cautela", "infomoney.com.br", 6),
        item("Copom mantem Selic em 15% e sinaliza cautela com juros", "valor.globo.com", 8),
        item("Copom mantém a Selic em 15%, sinalizando cautela", "reuters.com", 10),
        item("Flamengo vence clássico no Maracanã", "exame.com", 6),
        item("Fed decide manter juros; veja o statement", "federalreserve.gov", 10, True),
        item("Notícia velha", "exame.com", 6, min_atras=60 * 20),
    ]
    st = M.processar(itens + itens, est, cfg, ts)   # repetido: não pode contar 2x
    assert st["bloqueadas"] == 1 and st["antigas"] == 2   # (a velha aparece 2x na lista)
    assert st["novas"] == 5
    selic = [e for e in est.eventos.values() if "selic" in e["chave"]]
    assert len(selic) == 1 and len(selic[0]["dominios"]) == 3   # 3 veículos = 1 evento
    assert selic[0]["fonte"] == "reuters.com"                    # melhor fonte vira a "cara"
    p = Pontuador(cfg)
    notas = {e["id"]: p.pontuar(e, ts) for e in est.eventos.values()}
    fed = [e for e in est.eventos.values() if "fed" in e["chave"]][0]
    assert notas[fed["id"]][1] is True                           # fonte oficial + palavra urgente
    assert notas[selic[0]["id"]][0] > 70


def test_rss_e_gnews():
    xml = """<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
    <item><title>Ibovespa sobe 2% - Valor Econômico</title><link>https://n.google/1</link>
    <pubDate>Mon, 01 Jan 2024 12:00:00 GMT</pubDate>
    <source url="https://valor.globo.com">Valor Econômico</source>
    <description>&lt;a href="x"&gt;lixo&lt;/a&gt;</description></item></channel></rss>"""
    cfg = carregar()
    tarefa = {"nome": "busca", "gnews": True, "busca": True, "dominio": None, "peso": None, "urgente": False}
    [it] = extrair(tarefa, feedparser.parse(xml), cfg)
    assert it.titulo == "Ibovespa sobe 2%" and it.dominio == "valor.globo.com"
    assert it.peso == 8 and it.resumo == ""
    assert "when%3A3h" in gnews_url("Ormuz")


def test_envio_webhook(tmp_path, monkeypatch):
    recebidos = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            recebidos.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200); self.end_headers()
        def log_message(self, *a): pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("WEBHOOK_URL", f"http://127.0.0.1:{srv.server_port}/hook")
    monkeypatch.setattr("garimpo.sender.time.sleep", lambda s: None)
    monkeypatch.setattr(M, "STATE_PATH", tmp_path / "s.json")

    async def falso(cfg):
        return [item("Copom corta Selic em 0,5 ponto", "bcb.gov.br", 10, True, fonte="Banco Central"),
                item("Dólar fecha em alta com payroll forte nos EUA", "valor.globo.com", 8),
                item("Brent sobe com tensão em Ormuz", "reuters.com", 10)], []
    monkeypatch.setattr(M, "coletar", falso)

    asyncio.run(M.principal(False, True))
    assert recebidos, "nada enviado"
    for r in recebidos:
        assert {"titulo", "fonte", "link", "horario", "nota", "urgente"} <= set(r)
    assert any(r["urgente"] for r in recebidos)
    n1 = len(recebidos)
    asyncio.run(M.principal(False, True))      # 2ª rodada: nada pode ser reenviado
    assert len(recebidos) == n1
    estado = json.loads((tmp_path / "s.json").read_text())
    assert all(e["enviado"] for e in estado["eventos"].values())
    print(json.dumps(recebidos[0], ensure_ascii=False, indent=1))


def test_webhook_401_para_na_hora_e_falha(tmp_path, monkeypatch):
    import pytest
    chamadas = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            chamadas.append(1)
            self.send_response(401); self.end_headers()
        def log_message(self, *a): pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("WEBHOOK_URL", f"  http://127.0.0.1:{srv.server_port}/hook \n")
    monkeypatch.setattr("garimpo.sender.time.sleep", lambda s: None)
    monkeypatch.setattr(M, "STATE_PATH", tmp_path / "s.json")

    async def falso(cfg):
        return [item(f"Selic e juros nos EUA, notícia {i}", "reuters.com", 10) for i in range(6)], []
    monkeypatch.setattr(M, "coletar", falso)

    with pytest.raises(SystemExit) as e:
        asyncio.run(M.principal(False, True))
    assert "401" in str(e.value)
    assert len(chamadas) <= 2, f"insistiu {len(chamadas)}x em vez de parar"
    estado = json.loads((tmp_path / "s.json").read_text())
    assert not any(ev["enviado"] for ev in estado["eventos"].values())  # nada se perde
