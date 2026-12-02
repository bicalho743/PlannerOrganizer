"""Onboarding do site antes da conta: contas do orçamento e gravação do rascunho na conta nova."""
import os
import uuid

import pytest
import streamlit as st

from utils import onboarding_novo as ob
from utils import precificacao as pr

pytestmark = pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="precisa do Postgres de teste")


def _rascunho(**extra):
    o = ob._novo()
    o.update({"nome": "Ana", "empresa": "Ana Ribeiro Organização", "amb": {"Cozinha": 1, "Closet / guarda-roupa": 2},
              "assist": 1, "cliente": "Juliana Ferraz", "tel_cliente": "(11) 99999-0000", "whatsapp": "(11) 98765-4321",
              "cor": "Ameixa", "ok_whats": True})
    o.update(extra)
    return o


def test_hora_e_orcamento_usam_a_precificacao():
    o = _rascunho()
    p = ob.parametros(o)
    assert pr.hora_sugerida(p) > pr.hora_minima(p) > 0
    r = ob.orcamento(o)
    assert r["sugerido"] % 10 == 0 and r["sugerido"] >= r["preco_minimo"]
    assert r["pessoas"] == 2
    assert "Cozinha" in ob.descricao(o) and "Closet / guarda-roupa (2)" in ob.descricao(o)


def test_mudanca_conta_por_comodo():
    o = _rascunho(tipo="pre", amb={"Cozinha": 1, "Sala": 1})
    assert ob.horas_do_orcamento(o) == 2 * pr.AMBIENTES_PADRAO["Mudança (por cômodo)"]
    assert ob.descricao(o).startswith("Pré-mudança")


def test_sem_ambiente_nao_tem_preco():
    assert ob.orcamento(_rascunho(amb={})) is None


def test_rascunho_vira_conta_completa():
    from utils.database import Database
    uid = "onb-" + uuid.uuid4().hex[:10]
    db = Database(usuario_id=uid)
    db.create_perfil(uid, f"{uid}@teste.com", "Ana")
    st.session_state.db = db
    o = _rascunho(valor=2000.0, sinal_pct=40)
    tok = ob.salvar_rascunho(o)
    st.session_state.pop(ob.CHAVE, None)          # como na volta do Google: só o código sobrou
    st.session_state["_ob_token"] = tok
    resumo = ob.concluir(db)
    assert resumo and resumo["proposta_id"]
    props = db.get_propostas()
    assert len(props) == 1
    linha = props.iloc[0]
    assert float(linha["valor"]) == 2000.0 and float(linha.get("sinal") or 0) == 800.0
    assert "Juliana Ferraz" in db.get_clientes()["nome"].tolist()
    perfil = db.get_perfil_usuario() or {}
    assert perfil.get("empresa") == "Ana Ribeiro Organização"
    assert perfil.get("telefone") == "(11) 98765-4321"
    assert perfil.get("cor_principal") == ob.CORES["Ameixa"]
    assert float((db.get_precificacao() or {}).get("renda_desejada") or 0) == 5000.0
    assert ob.carregar_rascunho(tok) is None       # usado uma vez só
    assert ob.concluir(db) is None


def test_conta_que_ja_tem_proposta_nao_recebe_rascunho():
    from utils.database import Database
    uid = "onb-" + uuid.uuid4().hex[:10]
    db = Database(usuario_id=uid)
    db.create_perfil(uid, f"{uid}@teste.com", "Bia")
    st.session_state.db = db
    cli = db.add_cliente(nome="Cliente antiga")
    db.add_proposta(cliente_id=cli, descricao="x", valor=100, status="em_aberto", gerar_transacoes_automaticas=False)
    st.session_state["_ob_token"] = ob.salvar_rascunho(_rascunho())
    assert ob.concluir(db) is None
    assert len(db.get_propostas()) == 1


def test_sem_nome_de_empresa_a_proposta_sai_com_o_nome_dela():
    from utils import onboarding_conta as oc
    from utils.database import Database
    import api.router as router
    for empresa, esperado in (("", "Ana Ribeiro"), ("Casa em Ordem", "Casa em Ordem")):
        uid = "onb_emp_" + uuid.uuid4().hex[:8]
        db = Database(uid)
        db.create_perfil(uid, f"{uid}@teste.com", "Ana")   # nasce com a empresa padrão "Planner Organiza"
        try:
            assert oc.gravar(db, oc.normalizar(_rascunho(nome="Ana Ribeiro", empresa=empresa)), "teste")["proposta_id"]
            assert db.get_perfil_usuario()["empresa"] == esperado
        finally:
            router._apagar_dados_do_usuario(uid)


def test_numero_de_assistentes():
    o = _rascunho(assist=3)
    assert ob.orcamento(o)["pessoas"] == 4
    assert "com 3 assistentes" in ob.descricao(o)
    assert "atendimento individual" in ob.descricao(_rascunho(assist=0))


def test_numero_da_proposta_comeca_em_1_em_cada_conta():
    from utils.database import Database
    nums = []
    for nome in ("Ana", "Bia"):
        uid = "num-" + uuid.uuid4().hex[:10]
        db = Database(usuario_id=uid)
        db.create_perfil(uid, f"{uid}@teste.com", nome)
        cli = db.add_cliente(nome="Cliente")
        for _ in range(2):
            db.add_proposta(cliente_id=cli, descricao="x", valor=100, status="em_aberto",
                            gerar_transacoes_automaticas=False)
        nums.append(sorted(int(n) for n in db.get_propostas()["numero"]))
    assert nums == [[1, 2], [1, 2]]


# ---------------------------------------------------------------- app (API /onboarding/*)

def test_app_calcula_igual_ao_site():
    from utils import onboarding_conta as oc
    o = _rascunho()
    c = oc.calcular(oc.normalizar(o))
    assert c["orcamento"]["sugerido"] == ob.orcamento(o)["sugerido"]
    assert c["hora"] == round(pr.hora_sugerida(ob.parametros(o)))
    assert c["orcamento"]["sinal"] == round(c["orcamento"]["valor"] * 0.2, 2)


def test_app_normaliza_entrada_ruim():
    from utils import onboarding_conta as oc
    o = oc.normalizar({"renda": "abc", "dias": 99, "tipo": "x", "amb": {"Cozinha": 50, "Inventado": 2},
                       "cor": "Roxo", "sinal_pct": -5, "valor": "nada"})
    assert o["dias"] == 31 and o["tipo"] == "organizacao" and o["amb"] == {"Cozinha": 9}
    assert o["cor"] == "Verde" and o["sinal_pct"] == 0 and o["valor"] is None


def test_api_onboarding_calcular_e_concluir(monkeypatch):
    from fastapi.testclient import TestClient
    import api.router as router
    uid = "onb_app_" + uuid.uuid4().hex[:8]
    router.api.dependency_overrides[router.verify_firebase_token] = lambda: uid
    monkeypatch.setattr(router, "_em_modo_consulta", lambda u: False)
    try:
        c = TestClient(router.api)
        assert c.get("/onboarding/opcoes").json()["cores"]["Ameixa"] == "#5B4B8A"
        calc = c.post("/onboarding/calcular", json=_rascunho()).json()
        prev = c.post("/onboarding/previa", json=_rascunho())
        assert prev.status_code == 200 and prev.content[:4] == b"\x89PNG"
        assert c.post("/onboarding/previa", json=_rascunho(amb={})).status_code == 422
        assert calc["orcamento"]["sugerido"] > 0
        db = router.get_db(uid)
        db.create_perfil(uid, f"{uid}@teste.com", "Ana")
        r = c.post("/onboarding/concluir", json=_rascunho()).json()
        assert r["gravado"] and r["proposta_id"] and r["cor_hex"] == "#5B4B8A" and r["cliente"] == "Juliana Ferraz"
        assert r["valor"] == calc["orcamento"]["sugerido"]
        img = c.get(f"/propostas/{r['proposta_id']}/imagem")
        assert img.status_code == 200 and img.content[:8] == b"\x89PNG\r\n\x1a\n"
        # de novo: a conta já tem proposta, nada muda
        assert c.post("/onboarding/concluir", json=_rascunho()).json()["gravado"] is False
    finally:
        router.api.dependency_overrides.clear()


def test_ja_tenho_meu_preco():
    from utils import onboarding_conta as oc
    o = oc.normalizar({"modo": "meu", "cobra": "hora", "preco": 80, "amb": {"Cozinha": 1}})
    c = oc.calcular(o)
    assert c["hora"] == 80 and c["orcamento"]["sugerido"] == 80 * pr.AMBIENTES_PADRAO["Cozinha"]
    d = oc.normalizar({"modo": "meu", "cobra": "diaria", "preco": 600, "horas": 6, "amb": {"Cozinha": 1}})
    assert oc.calcular(d)["diaria"] == 600
    dd = oc.normalizar({"modo": "meu", "cobra": "diaria", "preco": 600, "horas": 6,
                        "amb": {"Cozinha": 1, "Closet / guarda-roupa": 1}})
    od = oc.calcular(dd)["orcamento"]
    assert od["sugerido"] == 600 * od["dias_cobrados"]
    # sem valor ou fora do limite: nunca dá erro, usa um valor válido
    assert oc.normalizar({"modo": "meu", "cobra": "hora", "preco": "x"})["preco"] == 80
    assert oc.normalizar({"modo": "meu", "cobra": "hora", "preco": 3})["preco"] == 20


def test_ajustar_horas_do_ambiente():
    from utils import onboarding_conta as oc
    base = oc.calcular(oc.normalizar({"amb": {"Cozinha": 1}}))
    assert base["horas_por_ambiente"]["Cozinha"] == pr.AMBIENTES_PADRAO["Cozinha"]
    o = oc.normalizar({"amb": {"Cozinha": 1}, "amb_horas": {"Cozinha": 9, "Inventado": 4, "Sala / estante": 99}})
    assert o["amb_horas"] == {"Cozinha": 9.0, "Sala / estante": 16.0}
    c = oc.calcular(o)
    assert c["orcamento"]["horas_total"] == 9 and c["orcamento"]["sugerido"] > base["orcamento"]["sugerido"]


def test_pos_mudanca_pelos_ambientes():
    """Pós-mudança já é organização: calculada pelos ambientes, como a organização (decisão de 30/11/2026)."""
    p = dict(pr.PADROES)
    pos = pr.orcamento_completo(p, "pos", horas_ambientes=6, caixas=99)
    org = pr.orcamento_completo(p, "organizacao", horas_ambientes=6)
    assert pos["total"] == org["total"]
    pre = pr.orcamento_completo(p, "pre", caixas=30)
    assert pre["total"] > 0


def test_pos_mudanca_app_antigo_por_caixas():
    """Quem ainda está na 1.0.23 manda a pós-mudança por caixas: continua calculando."""
    from utils import orcamento_app as oa
    p = dict(pr.PADROES)
    velho = oa.calcular({"tipo": "pos", "modo": "comodo", "comodos": {"Cozinha": 12, "Sala": 8}}, p)
    assert velho["total_calculado"] > 0 and velho["caixas"] == 20
    novo = oa.calcular({"tipo": "pos", "amb": {"Cozinha": 1}}, p)
    assert novo["total_calculado"] > 0 and novo["caixas"] == 0 and "Cozinha" in novo["descricao"]
