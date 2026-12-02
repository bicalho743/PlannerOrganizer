"""Vendas numeradas 1, 2, 3... por conta; o id do banco não aparece para a personal (utils/numero_venda.py)."""
import io
import os
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="DATABASE_URL não definido")


@pytest.fixture
def conta():
    """Função que cria contas com uma cliente; apaga tudo no fim."""
    from utils.database import Database, engine
    uids = []

    def nova():
        uid = f"test-nv-{uuid.uuid4().hex[:12]}"
        uids.append(uid)
        db = Database(usuario_id=uid)
        return db, uid, db.add_cliente(nome="Cliente Venda")
    yield nova
    with engine.begin() as c:
        for uid in uids:
            c.execute(text("DELETE FROM itens_venda WHERE venda_id IN (SELECT id FROM vendas WHERE usuario_id = :u)"), {"u": uid})
            for t in ("financeiro", "vendas", "propostas", "clientes"):
                c.execute(text(f"DELETE FROM {t} WHERE usuario_id = :u"), {"u": uid})


def _vender(db, cliente, valor=10.0, dia=date(2026, 12, 1)):
    return db.add_venda(cliente_id=cliente, itens=[{"produto_id": None, "quantidade": 1, "preco_unitario": valor, "descricao": "Caixa"}],
                        forma_pagamento="PIX", data_venda=dia)


def _numeros(uid):
    from utils.database import engine
    with engine.connect() as c:
        return [r[0] for r in c.execute(text("SELECT numero FROM vendas WHERE usuario_id = :u ORDER BY id"), {"u": uid})]


def test_cada_conta_comeca_em_1_e_apagar_nao_muda_as_outras(conta):
    (db_a, a, cli_a), (db_b, b, cli_b) = conta(), conta()
    from utils.database import Database, engine
    Database(usuario_id=a); ids = [_vender(db_a, cli_a) for _ in range(3)]
    Database(usuario_id=b); _vender(db_b, cli_b)
    assert _numeros(a) == [1, 2, 3] and _numeros(b) == [1]
    from sqlalchemy.orm import Session
    from utils.models import Venda
    with Session(engine) as s:   # quem grava já enxerga o número (as descrições do Financeiro usam)
        v = Venda(cliente_id=cli_b, valor_total=1, data_venda=date(2026, 12, 1), usuario_id=b)
        s.add(v); s.flush()
        assert v.numero == 2
        s.commit()
    with engine.begin() as c:
        c.execute(text("DELETE FROM itens_venda WHERE venda_id = :v"), {"v": ids[1]})
        c.execute(text("DELETE FROM vendas WHERE id = :v"), {"v": ids[1]})
    db_a = Database(usuario_id=a); _vender(db_a, cli_a)
    assert _numeros(a) == [1, 3, 4]
    assert sorted(int(n) for n in db_a.get_vendas()["numero"]) == [1, 3, 4]


def test_vendas_antigas_ganham_numero_pela_data_uma_vez_so(conta):
    from utils import numero_venda
    from utils.database import engine
    _, uid, cli = conta()
    with engine.begin() as c:
        for d in ("2026-03-05", "2026-01-10", "2026-02-20"):
            c.execute(text("INSERT INTO vendas (cliente_id, data_venda, valor_total, status, usuario_id) VALUES (:c, :d, 5, 'Concluída', :u)"),
                      {"c": cli, "d": d, "u": uid})
    assert _numeros(uid) == [1, 2, 3]   # SQL direto também ganha número
    with engine.begin() as c:   # como estavam antes da migração
        c.execute(text("UPDATE vendas SET numero = NULL WHERE usuario_id = :u"), {"u": uid})
    numero_venda.preparar(engine)
    assert _numeros(uid) == [3, 1, 2]
    numero_venda.preparar(engine)
    assert _numeros(uid) == [3, 1, 2]


def test_duas_vendas_ao_mesmo_tempo_nao_repetem_numero(conta):
    from utils.database import engine
    from utils.models import Venda
    from sqlalchemy.orm import Session
    _, uid, cli = conta()

    def grava(_):
        with Session(engine) as s:
            s.add(Venda(cliente_id=cli, valor_total=1, data_venda=date(2026, 12, 1), usuario_id=uid))
            s.commit()
    with ThreadPoolExecutor(6) as ex:
        list(ex.map(grava, range(12)))
    assert sorted(_numeros(uid)) == list(range(1, 13))


def test_pdf_da_venda_avulsa_mostra_o_numero_dela(conta, monkeypatch):
    from fastapi.testclient import TestClient
    from PyPDF2 import PdfReader
    from utils.database import Database
    import api.router as router
    db, uid, cli = conta()
    _vender(db, cli)
    vid = _vender(db, cli)
    router.api.dependency_overrides[router.verify_firebase_token] = lambda: uid
    monkeypatch.setattr(router, "get_db", lambda u: Database(usuario_id=u))
    monkeypatch.setattr(router, "get_perfil_dados", lambda u: {})
    try:
        c = TestClient(router.api)
        assert sorted(v["numero"] for v in c.get("/vendas").json()["vendas"]) == [1, 2]
        r = c.get(f"/pdf/venda/{vid}")
    finally:
        router.api.dependency_overrides.clear()
    assert r.status_code == 200, r.text
    pdf = " ".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(r.content)).pages)
    assert re.findall(r"Nº\s*(\d+)", pdf) == ["002"] and "Venda" in pdf
    assert "Venda_2_" in r.headers["content-disposition"]
