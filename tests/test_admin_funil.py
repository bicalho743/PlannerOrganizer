"""GET /admin/funil: só totais, chave no cabeçalho, sem dado pessoal na resposta."""
import json
import os
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

pytestmark = pytest.mark.skipif("DATABASE_URL" not in os.environ, reason="precisa do banco de teste")
CHAVE = "chave-de-teste_" + "x" * 40
CONTAS = [  # (uid, email, utm, plano, origem_assinatura, canal, horas até o PDF)
    ("funil_a", "ana.funil@exemplo.com", {"utm_source": "facebook", "utm_medium": "paid", "utm_campaign": "nov"}, "gratuito", None, "app", 2),
    ("funil_b", "bia.funil@exemplo.com", {"utm_source": "facebook", "utm_medium": "paid", "utm_campaign": "nov"}, "pro", "stripe", "site", 10),
    ("funil_c", "cris.funil@exemplo.com", None, "gratuito", None, "site", None),
    ("funil_x", "dono.funil@exemplo.com", None, "pro", "apple", "app", None),   # excluída pela lista
]


@pytest.fixture
def cli(monkeypatch):
    import api.router as r
    from utils.database import engine
    from utils import funil
    from utils.visual import agora
    funil.criar_tabela(engine)
    hoje_utc = datetime.utcnow()
    with engine.begin() as c:
        for uid, email, utm, plano, orig, canal, horas in CONTAS:
            c.execute(text("DELETE FROM perfis WHERE usuario_id = :u"), {"u": uid})
            c.execute(text("DELETE FROM eventos_funil WHERE usuario_id = :u"), {"u": uid})
            c.execute(text("INSERT INTO perfis (usuario_id, email, nome, telefone, plano, assinatura_origem, data_cadastro, "
                           "origem_cadastro, ativo, role) VALUES (:u, :e, 'Nome Secreto', '11999990000', :p, :o, :d, :oc, TRUE, 'user')"),
                      {"u": uid, "e": email, "p": plano, "o": orig, "d": hoje_utc.date(), "oc": json.dumps(utm) if utm else None})
            criada = hoje_utc - timedelta(hours=12)
            c.execute(text("INSERT INTO eventos_funil (usuario_id, nome, canal, criado_em) VALUES (:u, 'conta_criada', :c, :t)"),
                      {"u": uid, "c": canal, "t": criada})
            if horas:
                c.execute(text("INSERT INTO eventos_funil (usuario_id, nome, canal, criado_em) VALUES (:u, 'primeiro_pdf', :c, :t)"),
                          {"u": uid, "c": canal, "t": criada + timedelta(hours=horas)})
    monkeypatch.setenv("PLANNER_FUNIL_CHAVE", CHAVE)
    monkeypatch.setenv("PLANNER_FUNIL_EXCLUIR", "dono.funil@exemplo.com")
    r._FUNIL_CACHE.clear(); r._FUNIL_CHAMADAS.clear()
    yield TestClient(r.api)
    with engine.begin() as c:
        for uid, *_ in CONTAS:
            c.execute(text("DELETE FROM perfis WHERE usuario_id = :u"), {"u": uid})
            c.execute(text("DELETE FROM eventos_funil WHERE usuario_id = :u"), {"u": uid})


def test_sem_chave_e_chave_errada(cli):
    assert cli.get("/admin/funil").status_code == 401
    assert cli.get("/admin/funil", headers={"X-Funil-Chave": "errada"}).status_code == 401


def test_sem_variavel_503(cli, monkeypatch):
    monkeypatch.delenv("PLANNER_FUNIL_CHAVE")
    assert cli.get("/admin/funil", headers={"X-Funil-Chave": CHAVE}).status_code == 503


def test_dias_fora_da_faixa(cli):
    for d in (0, 91):
        assert cli.get(f"/admin/funil?dias={d}", headers={"X-Funil-Chave": CHAVE}).status_code == 422


def test_totais_sem_dado_pessoal(cli):
    r = cli.get("/admin/funil?dias=3", headers={"X-Funil-Chave": CHAVE})
    assert r.status_code == 200
    corpo = r.text
    for proibido in ("funil_a", "funil_b", "@exemplo.com", "Nome Secreto", "11999990000", CHAVE, "dono.funil"):
        assert proibido not in corpo
    j = r.json()
    t = j["total"]
    # as 3 contas do teste (a do dono fica de fora); outras contas do banco de teste podem somar
    assert t["cadastros"] >= 3
    assert t["teste_e_pagamento"]["assinaram_por_origem"]["stripe"] >= 1
    assert t["teste_e_pagamento"]["assinaram_por_plano"] is None and "assinou_por_plano" in j["nao_medido"]
    assert t["mediana_horas"]["ate_1o_pdf_proposta"]["contas_com_dado"] >= 2
    fb = [o for o in j["por_origem"] if o.get("utm_source") == "facebook" and o.get("utm_campaign") == "nov"]
    assert fb and fb[0]["cadastros"] == 2 and fb[0]["assinaram"] == 1
    assert len(j["por_dia"]) == 3 and j["versao"] and j["gerado_em"]


def test_limite_por_hora(cli):
    import api.router as r
    h = {"X-Funil-Chave": CHAVE}
    for _ in range(30):
        assert cli.get("/admin/funil?dias=2", headers=h).status_code == 200
    assert cli.get("/admin/funil?dias=2", headers=h).status_code == 429
