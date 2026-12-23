"""Nota 0-100 por regras (sem IA): fonte + cobertura + palavras + frescor."""
import re

from .textutil import norm


def _parte(termo: str) -> str:
    """'econom*' casa economia, economico, economist...; sem '*' casa a palavra/frase exata."""
    t = norm(str(termo)).strip()
    return re.escape(t[:-1]) + r"\w*" if t.endswith("*") else re.escape(t)


def compilar(termos) -> list:
    pares = (list(termos.items()) if isinstance(termos, dict) else [(k, 1) for k in termos])
    return [(re.compile(r"\b" + _parte(k) + r"\b"), w) for k, w in pares]


def compilar_alternacao(termos):
    """Uma regex só para uma lista de termos (None se a lista estiver vazia)."""
    termos = [t for t in (termos or []) if t and str(t).strip()]
    if not termos:
        return None
    return re.compile(r"\b(?:" + "|".join(_parte(t) for t in termos) + r")\b")


def lista_bloqueio(cfg: dict) -> list:
    pal = cfg["palavras"]
    return list(pal.get("bloqueio") or []) + list(pal.get("bloqueio_extra") or [])


compilar_bloqueio = compilar_alternacao  # nome antigo


class Pontuador:
    def __init__(self, cfg: dict):
        aj, pal = cfg["ajustes"], cfg["palavras"]
        self.p = aj["pontuacao"]
        self.nota_urgente = aj["nota_urgente"]
        self.quentes = compilar(pal.get("quentes") or {})
        self.urgentes = compilar(pal.get("urgentes_fontes_oficiais") or [])
        self.gate = compilar_alternacao(pal.get("tema_mercado"))   # None = filtro desligado
        self.nota_fora_tema = aj.get("nota_fora_tema", 20)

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
        tema_ok = bool(ev.get("tema") or ev.get("tematica"))
        if self.gate is not None and not tema_ok:   # assunto fora de mercado/economia/política
            nota, urgente = min(nota, self.nota_fora_tema), False
        return nota, bool(urgente), {"fonte": fonte, "cobertura": cobertura, "palavras": palavras,
                                     "frescor": frescor, "tema": tema_ok}
