"""PUT /financeiro/{id} do app: trocar só a situação não apaga descrição/valor; editar muda valor e data."""
import os
import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.skipif("DATABASE_URL" not in os.environ, reason="precisa do banco de teste")


@pytest.fixture
def cli():
    import api.router as r
    from utils.database import Database
    uid = "teste_fin_app"
    r.api.dependency_overrides[r.verify_firebase_token] = lambda: uid
    db = Database(usuario_id=uid)
    db.add_transacao(tipo="receita", descricao="Saldo Ana", valor=300.0, categoria="Serviços de Organização")
    df = db.get_financeiro()
    tid = int(df[df["descricao"] == "Saldo Ana"].iloc[-1]["id"])
    yield TestClient(r.api), db, tid
    db.delete_transacao(tid)
    r.api.dependency_overrides.clear()


def _linha(db, tid):
    db.invalidar_cache()
    df = db.get_financeiro()
    return df[df["id"] == tid].iloc[0]


def test_so_status_nao_apaga(cli):
    c, db, tid = cli
    assert c.put(f"/financeiro/{tid}", json={"status": "Recebido"}).status_code == 200
    l = _linha(db, tid)
    assert l["descricao"] == "Saldo Ana" and float(l["valor"]) == 300.0 and l["status"] == "Recebido"


def test_editar_valor_e_data(cli):
    c, db, tid = cli
    assert c.put(f"/financeiro/{tid}", json={"valor": 350.5, "data": "2026-12-05", "descricao": "Saldo da Ana"}).status_code == 200
    l = _linha(db, tid)
    assert float(l["valor"]) == 350.5 and str(l["data"])[:10] == "2026-12-05" and l["descricao"] == "Saldo da Ana"
