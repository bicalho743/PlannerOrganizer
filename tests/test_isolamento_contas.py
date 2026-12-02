"""
Isolamento entre contas: uma conta nunca lê, altera ou apaga dados de outra.

A conta B recebe os ids da conta A (como faria alguém mexendo na API do app de celular)
e tenta usá-los pelos métodos do banco e pelas rotas da API. Os dados de A têm de
continuar intactos. Usa o Postgres de dev (DATABASE_URL); tudo é criado com ids de teste
únicos e apagado no fim.
"""
import os
import uuid

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="precisa de DATABASE_URL")

TABELAS = ["post_organization_actions", "post_organizations", "acrescimos_proposta", "produtos_organizadores",
           "itens_venda", "vendas", "financeiro", "andamento_propostas", "propostas", "clientes", "produtos"]


@pytest.fixture
def contas():
    from utils.database import Database, engine
    a, b = f"iso-a-{uuid.uuid4().hex[:8]}", f"iso-b-{uuid.uuid4().hex[:8]}"
    db_a = Database(usuario_id=a)
    cliente = db_a.add_cliente(nome="Cliente da conta A", telefone="31999990000")
    proposta = db_a.add_proposta(cliente_id=cliente, descricao="Proposta da conta A", valor=1000.0, status="em_aberto")
    db_a.add_transacao(tipo="receita", descricao="Receita da conta A", valor=500.0, categoria="Serviços")
    produto = db_a.add_produto_organizador(proposta_id=proposta, nome="Caixa", descricao="", valor=10.0, quantidade=2, comodo="Closet")
    db_a.add_acrescimo_proposta(proposta_id=proposta, tipo="fornecedor", valor=50.0, descricao="Acréscimo da conta A")
    with engine.begin() as c:
        transacao = c.execute(text("SELECT id FROM financeiro WHERE usuario_id = :a"), {"a": a}).scalar()
        acrescimo = c.execute(text("SELECT id FROM acrescimos_proposta WHERE proposta_id = :p"), {"p": proposta}).scalar()
    ids = {"cliente": cliente, "proposta": proposta, "transacao": transacao, "produto": produto, "acrescimo": acrescimo}
    yield a, b, ids
    with engine.begin() as c:
        c.execute(text("DELETE FROM produtos_organizadores WHERE proposta_id = :p"), {"p": proposta})
        c.execute(text("DELETE FROM acrescimos_proposta WHERE proposta_id = :p"), {"p": proposta})
        for t in TABELAS:
            c.execute(text(f"DELETE FROM {t} WHERE usuario_id IN (:a, :b)"), {"a": a, "b": b})
        c.execute(text("DELETE FROM propostas WHERE id = :p"), {"p": proposta})
        c.execute(text("DELETE FROM clientes WHERE id = :c"), {"c": cliente})


def _dados_de_a_intactos(ids):
    from utils.database import engine
    with engine.begin() as c:
        q = lambda sql, **p: c.execute(text(sql), p).scalar()
        assert q("SELECT nome FROM clientes WHERE id = :i", i=ids["cliente"]) == "Cliente da conta A"
        assert q("SELECT descricao FROM propostas WHERE id = :i", i=ids["proposta"]) == "Proposta da conta A"
        assert q("SELECT valor FROM financeiro WHERE id = :i", i=ids["transacao"]) == 500.0
        assert q("SELECT quantidade FROM produtos_organizadores WHERE id = :i", i=ids["produto"]) == 2
        assert q("SELECT valor FROM acrescimos_proposta WHERE id = :i", i=ids["acrescimo"]) == 50.0


def test_conta_b_nao_ve_dados_de_a(contas):
    from utils.database import Database
    _, b, ids = contas
    db_b = Database(usuario_id=b)
    assert db_b.get_clientes().empty
    assert db_b.get_propostas().empty
    assert db_b.get_cliente_by_id(ids["cliente"]).empty
    assert db_b.get_produtos_organizadores(ids["proposta"]).empty
    assert db_b.get_acrescimos_proposta(ids["proposta"]).empty
    fin = db_b.get_financeiro()
    assert fin.empty or ids["transacao"] not in set(fin["id"])


def test_conta_b_nao_altera_nem_apaga_dados_de_a(contas):
    from utils.database import Database
    _, b, ids = contas
    db_b = Database(usuario_id=b)
    db_b.update_cliente(cliente_id=ids["cliente"], nome="Alterado por B")
    db_b.delete_cliente(ids["cliente"])
    db_b.update_proposta(ids["proposta"], descricao="Alterada por B")
    db_b.excluir_proposta(ids["proposta"])
    db_b.delete_transacao(ids["transacao"])
    db_b.update_produto_organizador(ids["produto"], quantidade=99)
    db_b.remove_produto_organizador(ids["produto"])
    db_b.update_acrescimo_proposta(ids["acrescimo"], valor=1.0)
    db_b.remove_acrescimo_proposta(ids["acrescimo"])
    db_b.add_produto_organizador(proposta_id=ids["proposta"], nome="Intruso", descricao="", valor=1, quantidade=1, comodo="")
    _dados_de_a_intactos(ids)


def test_api_do_app_respeita_a_conta(contas):
    from fastapi.testclient import TestClient
    import api.router as router
    _, b, ids = contas
    router.api.dependency_overrides[router.verify_firebase_token] = lambda: b
    try:
        cli = TestClient(router.api)
        p, c = ids["proposta"], ids["cliente"]
        assert cli.get("/clientes").json() == []
        cli.put(f"/clientes/{c}", json={"nome": "Alterado pela API"})
        cli.delete(f"/clientes/{c}")
        cli.put(f"/propostas/{p}", json={"descricao": "Alterada pela API"})
        cli.delete(f"/financeiro/{ids['transacao']}")
        cli.put(f"/propostas/{p}/produtos/{ids['produto']}", json={"quantidade": 99})
        cli.delete(f"/propostas/{p}/produtos/{ids['produto']}")
        cli.put(f"/propostas/{p}/acrescimos/{ids['acrescimo']}", json={"valor": 1.0})
        cli.delete(f"/propostas/{p}/acrescimos/{ids['acrescimo']}")
        assert cli.get(f"/propostas/{p}/produtos").json() == []
        assert cli.get(f"/propostas/{p}/acrescimos").json() == []
    finally:
        router.api.dependency_overrides.clear()
    _dados_de_a_intactos(ids)


def _foto_da_conta(a, ids):
    """Tudo o que a conta A tem ligado à proposta, linha por linha (para comparar antes e depois)."""
    from utils.database import engine
    with engine.begin() as c:
        foto = {"proposta": dict(c.execute(text("SELECT * FROM propostas WHERE id = :p"), {"p": ids["proposta"]}).mappings().one())}
        for t in ("financeiro", "produtos_organizadores", "acrescimos_proposta", "andamento_propostas"):
            foto[t] = sorted(str(dict(r)) for r in c.execute(text(f"SELECT * FROM {t} WHERE proposta_id = :p"), {"p": ids["proposta"]}).mappings())
        foto["fin_conta"] = c.execute(text("SELECT count(*) FROM financeiro WHERE usuario_id = :a"), {"a": a}).scalar()
        foto["pos_org"] = c.execute(text("SELECT count(*) FROM post_organizations WHERE usuario_id = :a"), {"a": a}).scalar()
    return foto


@pytest.mark.parametrize("status", ["aprovada", "em_execucao", "finalizada", "recusada"])
def test_conta_b_nao_muda_a_situacao_da_proposta_de_a(contas, status):
    from fastapi.testclient import TestClient
    import api.router as router
    a, b, ids = contas
    antes = _foto_da_conta(a, ids)
    router.api.dependency_overrides[router.verify_firebase_token] = lambda: b
    try:
        r = TestClient(router.api).put(f"/propostas/{ids['proposta']}", json={"status": status})
    finally:
        router.api.dependency_overrides.clear()
    assert r.status_code == 404
    assert _foto_da_conta(a, ids) == antes


def test_conta_b_tenta_todas_as_rotas_da_proposta_de_a(contas):
    """Cada rota da API com proposta no endereço, chamada pela conta B: nada muda e nada vaza."""
    import re
    from fastapi.testclient import TestClient
    import api.router as router
    a, b, ids = contas
    corpo = {"status": "aprovada", "descricao": "Invasão", "valor": 1.0, "sinal": 1.0, "data_inicio": "2026-12-10", "dias": 2,
             "nome": "Invasão", "quantidade": 9, "tipo": "OUTROS", "fornecedor": "x", "comodo": "x"}
    antes = _foto_da_conta(a, ids)
    router.api.dependency_overrides[router.verify_firebase_token] = lambda: b
    testadas = []
    try:
        cli = TestClient(router.api, raise_server_exceptions=False)
        for rota in router.api.routes:
            if "{proposta_id}" not in getattr(rota, "path", ""):
                continue
            url = re.sub(r"\{(\w+?)(?:_id)?\}", lambda m: str(ids[m.group(1)]), rota.path)
            for metodo in rota.methods - {"HEAD", "OPTIONS"}:
                r = cli.request(metodo, url, json=corpo if metodo in ("POST", "PUT") else None)
                testadas.append((metodo, rota.path, r.status_code))
                assert b"da conta A" not in r.content, (metodo, rota.path)
                assert r.content[:4] not in (b"%PDF", b"\x89PNG"), (metodo, rota.path)
                assert _foto_da_conta(a, ids) == antes, (metodo, rota.path, r.status_code)
    finally:
        router.api.dependency_overrides.clear()
    assert len(testadas) >= 18


def test_a_dona_continua_mudando_a_situacao(contas):
    from fastapi.testclient import TestClient
    import api.router as router
    from utils.database import engine
    a, _, ids = contas
    router.api.dependency_overrides[router.verify_firebase_token] = lambda: a
    try:
        cli = TestClient(router.api)
        for status in ("aprovada", "em_execucao", "finalizada"):
            assert cli.put(f"/propostas/{ids['proposta']}", json={"status": status}).status_code == 200
            with engine.begin() as c:
                assert c.execute(text("SELECT status FROM propostas WHERE id = :p"), {"p": ids["proposta"]}).scalar() == status
        assert cli.post(f"/propostas/{ids['proposta']}/enviada").status_code == 200
        # editar a finalizada não reabre
        assert cli.put(f"/propostas/{ids['proposta']}", json={"descricao": "Corrigida", "valor": 900.0}).status_code == 200
        with engine.begin() as c:
            assert tuple(c.execute(text("SELECT status, status_execucao, valor FROM propostas WHERE id = :p"),
                                   {"p": ids["proposta"]}).one()) == ("finalizada", "Finalizada", 900.0)
    finally:
        router.api.dependency_overrides.clear()
