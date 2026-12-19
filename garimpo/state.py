"""Estado em JSON. É o ÚNICO arquivo que sabe onde/como o estado é guardado:
para trocar por um banco externo, só esta classe muda."""
import json
from pathlib import Path


class Estado:
    def __init__(self, dados: dict, caminho):
        self.d = {"versao": 1, "vistos": {}, "eventos": {}, "proximo_lote": 0,
                  "enviados": {}, "ultimo_envio": 0, "contagem": {"dia": "", "n": 0}, **dados}
        self.caminho = Path(caminho)

    @classmethod
    def carregar(cls, caminho):
        try:
            dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            dados = {}
        return cls(dados, caminho)

    @property
    def vistos(self):
        return self.d["vistos"]

    @property
    def eventos(self):
        return self.d["eventos"]

    def podar(self, agora_ts: int, retencao_s: int, memoria_s: int = 48 * 3600):
        self.d["enviados"] = {k: v for k, v in self.d["enviados"].items()
                              if v["t"] >= agora_ts - memoria_s}
        lim = agora_ts - retencao_s
        self.d["vistos"] = {k: v for k, v in self.vistos.items() if v >= lim}
        self.d["eventos"] = {k: v for k, v in self.eventos.items() if v["visto"] >= lim}

    def salvar(self):
        self.caminho.parent.mkdir(parents=True, exist_ok=True)
        self.caminho.write_text(
            json.dumps(self.d, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
            encoding="utf-8")
