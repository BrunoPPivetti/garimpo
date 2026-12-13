"""Agrupa notícias repetidas em um único evento (comparação de títulos)."""
from rapidfuzz import fuzz


def similares(a: str, b: str, limiar: int) -> bool:
    if fuzz.token_sort_ratio(a, b) >= limiar:
        return True
    # um título contido no outro só conta se ambos forem longos o bastante
    if min(len(a.split()), len(b.split())) >= 5 and fuzz.token_set_ratio(a, b) >= 90:
        return True
    return False


def achar_evento(eventos: dict, chave: str, limiar: int):
    for eid, ev in eventos.items():
        if similares(chave, ev["chave"], limiar):
            return eid
    return None
