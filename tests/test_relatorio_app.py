"""Relatório do app: resumo com período livre e Excel (iguais ao site)."""
import os
import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.skipif("DATABASE_URL" not in os.environ, reason="precisa do banco de teste")


@pytest.fixture
def c():
    import api.router as r
    r.api.dependency_overrides[r.verify_firebase_token] = lambda: "teste_rel_app"
    yield TestClient(r.api)
    r.api.dependency_overrides.clear()


def test_resumo_personalizado(c):
    r = c.get("/relatorio/resumo", params={"periodo": "Personalizado", "ini": "2026-01-01", "fim": "2026-03-31"})
    assert r.status_code == 200
    j = r.json()
    assert j["periodo"] and j["resumo"] and j["resumo"][0]["rotulo"] == "Lucro"


def test_resumo_sem_datas_da_erro(c):
    assert c.get("/relatorio/resumo", params={"periodo": "Personalizado"}).status_code == 400


def test_excel(c):
    r = c.get("/relatorio/excel", params={"periodo": "Este mês"})
    assert r.status_code == 200 and r.content[:2] == b"PK"
