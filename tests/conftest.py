import pytest


@pytest.fixture(autouse=True)
def sem_ambiente_do_actions(monkeypatch):
    """No GitHub Actions estas variáveis existem; sem isto, os testes falariam com a API de verdade."""
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
