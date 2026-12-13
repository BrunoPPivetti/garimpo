import os
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

STATE_PATH = Path(os.getenv("STATE_PATH") or ROOT / "data" / "state.json")


def _yaml(nome: str) -> dict:
    with open(ROOT / "config" / nome, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def carregar() -> dict:
    return {
        "fontes": _yaml("sources.yaml"),
        "palavras": _yaml("keywords.yaml"),
        "ajustes": _yaml("settings.yaml"),
    }
