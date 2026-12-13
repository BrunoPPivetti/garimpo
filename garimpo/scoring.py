"""Nota 0-100 por regras (sem IA): fonte + cobertura + palavras + frescor."""
import re

from .textutil import norm


def compilar(termos) -> list:
    pares = ([(norm(k), v) for k, v in termos.items()] if isinstance(termos, dict)
             else [(norm(k), 1) for k in termos])
    return [(re.compile(r"\b" + re.escape(t) + r"\b"), w) for t, w in pares]


def compilar_bloqueio(termos):
    if not termos:
        return None
    return re.compile(r"\b(?:" + "|".join(re.escape(norm(t)) for t in termos) + r")\b")


class Pontuador:
    def __init__(self, cfg: dict):
        aj, pal = cfg["ajustes"], cfg["palavras"]
        self.p = aj["pontuacao"]
        self.nota_urgente = aj["nota_urgente"]
        self.quentes = compilar(pal.get("quentes") or {})
        self.urgentes = compilar(pal.get("urgentes_fontes_oficiais") or [])

    def pontuar(self, ev: dict, agora_ts: int):
        p = self.p
        fonte = min(ev["peso"], 10) * p["por_peso_fonte"]
        cobertura = min((len(ev["dominios"]) - 1) * p["por_fonte_extra"], p["cobertura_max"])
        titulo, resumo = norm(ev["titulo"]), norm(ev.get("resumo", ""))
        palavras = 0.0
        for rx, w in self.quentes:
            if rx.search(titulo):
                palavras += w
            elif rx.search(resumo):
                palavras += w / 2
        palavras = min(palavras, p["palavras_max"])
        idade_min = (agora_ts - ev["publicado"]) / 60
        frescor = next((pts for limite, pts in p["frescor"] if idade_min <= limite), 0)
        nota = int(round(min(100, fonte + cobertura + palavras + frescor)))
        urgente = nota >= self.nota_urgente or (
            ev["urgente_fonte"] and any(rx.search(titulo) for rx, _ in self.urgentes))
        return nota, bool(urgente), {"fonte": fonte, "cobertura": cobertura,
                                     "palavras": palavras, "frescor": frescor}
