"""Testes da entrada dos workflows de vaga (scripts/vaga_input.py)."""
import datetime as dt
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import vaga_input  # noqa: E402

NOW = dt.datetime(2026, 12, 28, 9, 5)
TEXT = "Sobre a vaga: desenvolvedor de software com experiência em APIs, bancos de dados e testes. " * 2


def test_texto_colado_e_nome_corrigido(tmp_path):
    assert vaga_input.resolve(TEXT, "", "dentsu.pdf", tmp_path, NOW) == ("dentsu", TEXT.strip())
    assert vaga_input.resolve(TEXT, "", "Programação / Sênior", tmp_path, NOW)[0] == "programacao-senior"
    assert vaga_input.resolve(TEXT, "", "", tmp_path, NOW)[0] == "vaga-2026-12-28-0905"


def test_arquivo_em_qualquer_dos_campos(tmp_path):
    (tmp_path / "2026-12-28-Empresa.md").write_text(TEXT, encoding="utf-8")
    for args in (("2026-12-28-Empresa.md", ""), ("", "2026-12-28-Empresa.md")):
        assert vaga_input.resolve(*args, "", tmp_path, NOW) == ("2026-12-28-empresa", TEXT.strip())


@pytest.mark.parametrize("value", ["", "AEM Developer", "nao-existe.md", "../sources.json",
                                   "https://exemplo.com/vaga/" + "a" * 100])
def test_entrada_que_nao_e_vaga_reprova(tmp_path, value):
    with pytest.raises(ValueError):
        vaga_input.resolve(value, "", "", tmp_path, NOW)
