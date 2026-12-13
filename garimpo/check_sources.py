"""Testa cada fonte e cada busca: python -m garimpo.check_sources"""
import asyncio

from .collectors import coletar_detalhado, extrair
from .config import carregar


async def main():
    cfg = carregar()
    resultados = await coletar_detalhado(cfg)
    for tarefa, feed in resultados:
        if feed is None:
            print(f"FALHOU  {tarefa['nome']}")
            continue
        itens = extrair(tarefa, feed, cfg)
        if not itens:
            print(f"VAZIO   {tarefa['nome']}  (feed lido, 0 itens - URL certa?)")
        else:
            ult = max(i.publicado for i in itens).strftime("%d/%m %H:%MZ")
            print(f"OK {len(itens):>3}  {tarefa['nome']}  (mais recente: {ult})")


if __name__ == "__main__":
    asyncio.run(main())
