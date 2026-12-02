"""
PDFs da proposta: a Proposta Comercial do app sai como "Proposta de Serviço" (igual à web), o fechamento
como "Fechamento do Serviço", e todos mostram o número da proposta (não o id interno) e o status legível.

Bate no PostgreSQL de DATABASE_URL; usa um usuario_id único e apaga tudo no fim.
"""
import io
import os
import uuid

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="DATABASE_URL não definido")


def _texto(conteudo):
    from PyPDF2 import PdfReader
    return " ".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(conteudo)).pages)


def _limpar(engine, uid):
    with engine.connect() as c:
        for sql in ["DELETE FROM financeiro WHERE usuario_id = :u OR proposta_id IN (SELECT id FROM propostas WHERE usuario_id = :u)",
                    "DELETE FROM propostas WHERE usuario_id = :u",
                    "DELETE FROM clientes WHERE usuario_id = :u"]:
            c.execute(text(sql), {"u": uid})
        c.commit()


def test_titulo_numero_e_status(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from utils.database import Database, engine
    from utils.proposta_status import STATUS_EM_ABERTO
    import api.router as router

    uid = f"test-pdf-{uuid.uuid4().hex[:12]}"
    db = Database(usuario_id=uid)
    _limpar(engine, uid)
    cliente = db.add_cliente(nome="Daniela Garcia")
    pid = db.add_proposta(cliente_id=cliente, descricao="Organização", valor=1000.0,
                          status=STATUS_EM_ABERTO, gerar_transacoes_automaticas=False)
    numero = 7000 + int(pid)  # número diferente do id interno, como no caso #344 x #345
    with engine.begin() as c:
        c.execute(text("UPDATE propostas SET numero = :n WHERE id = :i"), {"n": numero, "i": pid})

    router.api.dependency_overrides[router.verify_firebase_token] = lambda: uid
    monkeypatch.setattr(router, "get_db", lambda u: Database(usuario_id=u))
    monkeypatch.setattr(router, "get_perfil_dados", lambda u: {})
    try:
        cli = TestClient(router.api)

        r = cli.get(f"/pdf/proposta/{pid}/comercial")
        assert r.status_code == 200, r.text
        comercial = _texto(r.content)
        assert "Proposta de Serviço" in comercial and "Fechamento" not in comercial
        assert f"Nº {numero}" in comercial and f"Nº {pid}\n" not in comercial

        r = cli.get(f"/pdf/proposta/{pid}/cliente")
        assert r.status_code == 200, r.text
        fechamento = _texto(r.content)
        assert "Fechamento do Serviço" in fechamento and f"Nº {numero}" in fechamento and "Em Aberto" in fechamento

        # web: mesmo título e mesmo número no cabeçalho
        from utils.propostas_helper import gerar_pdf_cliente_proposta
        monkeypatch.chdir(tmp_path)
        ok, msg, arquivo = gerar_pdf_cliente_proposta(Database(usuario_id=uid), pid, tipo_documento="proposta")
        assert ok, msg
        web = _texto(open(arquivo, "rb").read())
        # modelo novo da proposta (pdf_proposta): "Nº <número da conta>", nunca o id interno
        assert "Proposta de Serviço" in web and f"Nº {numero}" in web and f"Nº {pid}" not in web
    finally:
        router.api.dependency_overrides.clear()
        _limpar(engine, uid)


def test_todos_os_relatorios_do_app_mostram_o_numero_da_proposta(monkeypatch):
    """Caso de 02/12/2026: cliente, fornecedores e interno saíam com o nº 2 e o de vendas com o id interno (394)."""
    import re
    from fastapi.testclient import TestClient
    from utils.database import Database, engine
    from utils.visual import hoje
    import api.router as router

    uid = f"test-num-{uuid.uuid4().hex[:12]}"
    db = Database(usuario_id=uid)
    pid = db.add_proposta(cliente_id=db.add_cliente(nome="Daniela Garcia"), descricao="Organização", valor=1000.0,
                          status="finalizada", gerar_transacoes_automaticas=False)
    numero = 7000 + int(pid)
    with engine.begin() as c:
        c.execute(text("UPDATE propostas SET numero = :n WHERE id = :i"), {"n": numero, "i": pid})
    db.add_produto_organizador(proposta_id=pid, nome="Caixa", descricao="", valor=10.0, quantidade=2, comodo="Closet")
    router.api.dependency_overrides[router.verify_firebase_token] = lambda: uid
    monkeypatch.setattr(router, "get_db", lambda u: Database(usuario_id=u))
    monkeypatch.setattr(router, "get_perfil_dados", lambda u: {})
    try:
        cli = TestClient(router.api)
        for rel in ("cliente", "produtos", "fornecedores", "interno", "comercial"):
            r = cli.get(f"/pdf/proposta/{pid}/{rel}")
            assert r.status_code == 200, (rel, r.text)
            pdf = _texto(r.content)
            assert set(re.findall(r"Nº\s*(\d+)", pdf)) == {str(numero)}, (rel, pdf[:300])
            assert str(numero) in r.headers["content-disposition"], rel
            if rel == "produtos":
                assert hoje().strftime("%d/%m/%Y") in pdf and "R$ 20" in pdf
        # venda ligada à proposta: o mesmo número no PDF da venda, como no site
        with engine.begin() as c:
            vid = c.execute(text("INSERT INTO vendas (cliente_id, proposta_id, data_venda, valor_total, status, usuario_id) "
                                 "SELECT cliente_id, id, CURRENT_DATE, 20, 'Concluída', usuario_id FROM propostas WHERE id = :p "
                                 "RETURNING id"), {"p": pid}).scalar()
        r = cli.get(f"/pdf/venda/{vid}")
        assert r.status_code == 200, r.text
        assert set(re.findall(r"Nº\s*(\d+)", _texto(r.content))) == {str(numero)}
    finally:
        router.api.dependency_overrides.clear()
        with engine.begin() as c:
            c.execute(text("DELETE FROM vendas WHERE usuario_id = :u"), {"u": uid})
            c.execute(text("DELETE FROM produtos_organizadores WHERE proposta_id = :p"), {"p": pid})
        _limpar(engine, uid)
