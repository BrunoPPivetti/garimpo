from dataclasses import dataclass
from datetime import datetime


@dataclass
class Item:
    titulo: str
    link: str
    fonte: str          # nome para exibir (ex.: "Reuters")
    dominio: str        # identidade do veículo (ex.: "reuters.com"), usada p/ contar cobertura
    publicado: datetime  # UTC
    resumo: str
    peso: int
    urgente_fonte: bool
    tematica: bool = False   # fonte já 100% de economia: dispensa o filtro de tema
