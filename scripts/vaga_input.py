"""Entrada do workflow de vaga (ats-vaga.yml).

O campo da vaga aceita o texto colado ou o nome de um arquivo .md em private/vagas/.
O nome curto é opcional e corrigido aqui ("Dentsu.pdf" vira "dentsu"); vazio, usa o nome do
arquivo ou a data e hora.

Uso: VAGA=... ARQUIVO=... NOME=... python scripts/vaga_input.py <pasta de saída>
Grava <pasta>/<nome>.txt e, no GitHub Actions, a saída `nome` do passo.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILE = re.compile(r"[A-Za-z0-9._-]+\.md")
MIN_TEXT = 80  # menos que isso é título, link ou nome de arquivo errado, não uma descrição


def slug(text: str) -> str:
    text = re.sub(r"\.(pdf|md|txt|docx?)$", "", text.strip(), flags=re.I)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:60].strip("-")


def resolve(vaga: str, arquivo: str, nome: str, folder: Path, now: dt.datetime) -> tuple[str, str]:
    """Devolve (nome, texto da vaga). ValueError com a explicação quando a entrada não serve."""
    value = arquivo.strip() or vaga.strip()
    if not value:
        raise ValueError("Cole a descrição da vaga ou informe um arquivo de private/vagas/.")
    default = f"vaga-{now:%Y-%m-%d-%H%M}"
    if FILE.fullmatch(value):
        path = folder / value
        if not path.is_file():
            raise ValueError(f"O arquivo private/vagas/{value} não existe. Cole o texto da vaga no lugar.")
        text, default = path.read_text(encoding="utf-8").strip(), slug(value) or default
    else:
        text = value
    if len(text) < MIN_TEXT or not re.search(r"\s", text):
        raise ValueError("Isso não parece uma descrição de vaga. Cole o texto completo, não o link nem o título.")
    return slug(nome) or default, text


def main(argv: list[str]) -> int:
    env = os.environ
    try:
        nome, text = resolve(env.get("VAGA", ""), env.get("ARQUIVO", ""), env.get("NOME", ""),
                             ROOT / "private/vagas", dt.datetime.now())
    except ValueError as exc:
        print(f"::error::{exc}")
        return 1
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{nome}.txt"
    path.write_text(text + "\n", encoding="utf-8")
    if env.get("GITHUB_OUTPUT"):
        with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            fh.write(f"nome={nome}\n")
    print(f"Vaga: {nome} ({len(text)} caracteres).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
