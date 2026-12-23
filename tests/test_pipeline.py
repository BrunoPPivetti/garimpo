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


def item(titulo, dominio="infomoney.com.br", peso=6, urgente=False, min_atras=5, fonte=None,
         tematica=False):
    return Item(titulo, f"https://x/{abs(hash(titulo + dominio))}", fonte or dominio, dominio,
                AGORA - timedelta(minutes=min_atras), "", peso, urgente, tematica)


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


class Webhook:
    """Servidor local que guarda cada chamada recebida."""
    def __init__(self, status=200):
        self.chamadas = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                outer.chamadas.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(status); self.end_headers()
            def log_message(self, *a): pass

        self.srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}/hook"


def preparar(monkeypatch, tmp_path, webhook, ajustes=None):
    monkeypatch.setenv("WEBHOOK_URL", "  " + webhook.url + " \n")
    monkeypatch.setattr(M, "STATE_PATH", tmp_path / "s.json")
    base = carregar()
    base["ajustes"].update(ajustes or {})
    monkeypatch.setattr(M, "carregar", lambda: base)


def coletor(monkeypatch, itens):
    async def falso(cfg):
        return itens, []
    monkeypatch.setattr(M, "coletar", falso)


def rodar(forcar=True):
    asyncio.run(M.principal(False, forcar))


def test_uma_chamada_so_com_varias_noticias(tmp_path, monkeypatch):
    w = Webhook(); preparar(monkeypatch, tmp_path, w)
    coletor(monkeypatch, [
        item("Copom corta Selic em 0,5 ponto", "bcb.gov.br", 10, True, fonte="Banco Central"),
        item("Dólar fecha em alta com payroll forte nos EUA", "valor.globo.com", 8),
        item("Brent sobe com tensão em Ormuz", "reuters.com", 10),
        item("Ibovespa recua com juros futuros em alta", "infomoney.com.br", 6),
    ])
    rodar()
    assert len(w.chamadas) == 1, "deveria ser UMA chamada (uma ativação do agente)"
    itens = w.chamadas[0]["itens"]
    assert len(itens) >= 3
    for r in itens:
        assert {"titulo", "fonte", "link", "horario", "nota", "urgente"} <= set(r)
    assert itens[0]["urgente"] is True          # urgentes vêm primeiro
    rodar()                                      # nada novo: não pode chamar de novo
    assert len(w.chamadas) == 1


def test_nao_reenvia_noticia_parecida(tmp_path, monkeypatch):
    w = Webhook(); preparar(monkeypatch, tmp_path, w)
    coletor(monkeypatch, [item("Brent sobe com tensão em Ormuz e preocupa o mercado", "reuters.com", 10)])
    rodar()
    assert len(w.chamadas) == 1
    # mesma história, redação diferente, outro veículo, horas depois (evento novo no estado)
    coletor(monkeypatch, [item("Petróleo Brent sobe com tensão em Ormuz, e mercado se preocupa",
                               "bloomberg.com", 10)])
    est = json.loads((tmp_path / "s.json").read_text())
    est["eventos"] = {}                          # simula o evento antigo já ter saído do estado
    (tmp_path / "s.json").write_text(json.dumps(est))
    rodar()
    assert len(w.chamadas) == 1, "reenviou notícia repetida"


def test_repetidas_dentro_do_mesmo_lote(tmp_path, monkeypatch):
    w = Webhook(); preparar(monkeypatch, tmp_path, w, {"similaridade": 99})  # não agrupa na coleta
    coletor(monkeypatch, [
        item("Fed mantém juros e sinaliza cautela com inflação nos EUA", "reuters.com", 10),
        item("Fed mantém os juros e sinaliza cautela com a inflação nos EUA", "cnbc.com", 8),
        item("Ibovespa fecha em alta com Selic em foco", "infomoney.com.br", 6),
    ])
    rodar()
    assert len(w.chamadas) == 1
    titulos = [i["titulo"] for i in w.chamadas[0]["itens"]]
    assert sum("Fed" in t for t in titulos) == 1, titulos


def test_urgente_respeita_cooldown(tmp_path, monkeypatch):
    w = Webhook(); preparar(monkeypatch, tmp_path, w)
    coletor(monkeypatch, [item("Copom corta Selic em 0,5 ponto", "bcb.gov.br", 10, True)])
    rodar()                                      # 1ª chamada
    assert len(w.chamadas) == 1
    coletor(monkeypatch, [item("FOMC decide taxa de juros e divulga statement", "federalreserve.gov", 10, True)])
    rodar(forcar=False)                          # urgente novo, mas dentro do cooldown de 15 min
    assert len(w.chamadas) == 1, "urgente ignorou o cooldown"
    est = json.loads((tmp_path / "s.json").read_text())
    est["ultimo_envio"] = 0                      # cooldown vencido
    (tmp_path / "s.json").write_text(json.dumps(est))
    rodar(forcar=False)
    assert len(w.chamadas) == 2 and w.chamadas[1]["itens"][0]["urgente"] is True


def test_limite_diario_de_chamadas(tmp_path, monkeypatch):
    w = Webhook(); preparar(monkeypatch, tmp_path, w, {"max_chamadas_dia": 1})
    coletor(monkeypatch, [item("Copom corta Selic em 0,5 ponto", "bcb.gov.br", 10, True)])
    rodar()
    coletor(monkeypatch, [item("Dólar sobe com payroll forte nos EUA e juros altos", "reuters.com", 10)])
    rodar()
    assert len(w.chamadas) == 1, "passou do limite diário"


def test_webhook_401_uma_tentativa_e_falha(tmp_path, monkeypatch):
    import pytest
    w = Webhook(status=401); preparar(monkeypatch, tmp_path, w)
    coletor(monkeypatch, [item(f"Selic e juros nos EUA, notícia {i}", "reuters.com", 10) for i in range(6)])
    with pytest.raises(SystemExit) as e:
        rodar()
    assert "401" in str(e.value)
    assert len(w.chamadas) == 1, f"insistiu {len(w.chamadas)}x"
    estado = json.loads((tmp_path / "s.json").read_text())
    assert not any(ev["enviado"] for ev in estado["eventos"].values())   # nada se perde


def test_filtro_de_tema(tmp_path, monkeypatch):
    w = Webhook(); preparar(monkeypatch, tmp_path, w)
    coletor(monkeypatch, [
        # fontes de peso 10 (site inteiro via Google Notícias): só passam se o ASSUNTO for do tema
        item("Manchester United beat Arsenal in dramatic derby", "reuters.com", 10),
        item("Taylor Swift announces new tour dates", "bloomberg.com", 10),
        item("Oil jumps as Iran tensions grow near Hormuz", "reuters.com", 10),
        item("Brasil: desemprego cai e renda sobe", "ibge.gov.br", 9),
        # fonte 100% econômica sem nenhuma palavra do tema no título: passa por ser temática
        item("Divulgados os resultados da pesquisa mensal", "agenciadenoticias.ibge.gov.br", 9, tematica=True),
        item("Mercado da bola: clube anuncia reforço para a temporada", "infomoney.com.br", 6),
    ])
    rodar()
    assert len(w.chamadas) == 1
    titulos = " | ".join(i["titulo"] for i in w.chamadas[0]["itens"])
    assert "Oil jumps" in titulos and "desemprego" in titulos and "pesquisa mensal" in titulos
    assert "Manchester" not in titulos and "Taylor Swift" not in titulos and "bola" not in titulos
