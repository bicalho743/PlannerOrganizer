"""Cartão depois da proposta: Plano Grátis (1ª proposta) até começar os 7 dias com cartão (utils/plano_gratis.py)."""
import os
import uuid
from datetime import datetime
from types import SimpleNamespace as NS

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="DATABASE_URL não definido")

RASCUNHO = {"nome": "Clara", "empresa": "Clara Organiza", "modo": "meu", "cobra": "hora", "preco": 130, "horas": 6, "assist": 1,
            "assist_hora": 30, "amb": {"Cozinha": 1}, "cliente": "Juliana", "tel_cliente": "11999998888", "whatsapp": "11987654321"}


@pytest.fixture
def app():
    """Conta nova de hoje entrando pela API, como o app faz."""
    from fastapi.testclient import TestClient
    import api.router as router
    uid = "cartao_" + uuid.uuid4().hex[:8]
    original = router.verify_firebase_token
    router.api.dependency_overrides[original] = lambda: uid
    router.verify_firebase_token = lambda request: uid   # o middleware chama direto
    router.get_db(uid).create_perfil(uid, f"{uid}@teste.com", "Clara")
    try:
        yield TestClient(router.api), uid
    finally:
        router.verify_firebase_token = original
        router.api.dependency_overrides.clear()
        router._apagar_dados_do_usuario(uid)


def _pro(uid, **campos):
    from utils.database import engine
    with engine.begin() as c:
        c.execute(text("UPDATE perfis SET " + ", ".join(f"{k} = :{k}" for k in campos) + " WHERE usuario_id = :u"), {"u": uid, **campos})


def test_app_antigo_continua_com_7_dias_sem_cartao(app):
    c, uid = app
    assert c.post("/onboarding/concluir", json=RASCUNHO).json()["gravado"]
    p = c.get("/perfil").json()
    assert p["modo_consulta"] is False and p["plano_gratis"] is False and p["dias_restantes_trial"] == 7
    assert c.post("/clientes", json={"nome": "Outra"}).status_code == 200


def test_conta_do_cartao_tem_so_a_primeira_proposta(app):
    c, uid = app
    r = c.post("/onboarding/concluir", json={**RASCUNHO, "cartao": True}).json()
    assert r["gravado"] and r["plano_gratis"] is True
    p = c.get("/perfil").json()
    assert p["modo_consulta"] is True and p["plano_gratis"] is True and p["dias_restantes_trial"] == 0
    # grátis: PDF da 1ª proposta, marcar como enviada, ver tudo e a Precificação
    pid = r["proposta_id"]
    pdf = c.get(f"/pdf/proposta/{pid}/comercial")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    assert c.post(f"/propostas/{pid}/enviada").status_code == 200
    assert c.get("/clientes").status_code == 200
    # Pro: o resto, com o convite para os 7 dias
    for resp in (c.post("/clientes", json={"nome": "Outra"}), c.get(f"/pdf/proposta/{pid}/interno"),
                 c.get(f"/pdf/proposta/{pid + 1}/comercial"), c.post(f"/propostas/{pid}/duplicar")):
        assert resp.status_code == 402 and "7 dias grátis" in resp.json()["detail"]


def test_app_nao_consegue_tirar_a_marca(app):
    c, uid = app
    c.post("/onboarding/concluir", json={**RASCUNHO, "cartao": True})
    c.put("/onboarding", json={"cartao": False, "passos": "fechado"})
    assert c.get("/perfil").json()["plano_gratis"] is True


def test_com_cartao_libera_tudo_e_teste_nao_repete(app):
    from utils import plano_gratis
    from utils.database import engine
    c, uid = app
    c.post("/onboarding/concluir", json={**RASCUNHO, "cartao": True})
    _pro(uid, plano="pro", assinatura_origem="google")
    p = c.get("/perfil").json()
    assert p["modo_consulta"] is False and p["plano_gratis"] is False
    assert c.post("/clientes", json={"nome": "Outra"}).status_code == 200
    assert plano_gratis.em_teste_com_cartao(engine, uid)
    _pro(uid, plano="cancelado")   # cancelou no teste: volta a só ver, sem novo teste
    p = c.get("/perfil").json()
    assert p["modo_consulta"] is True and p["plano_gratis"] is False
    r = c.post("/clientes", json={"nome": "Mais uma"})
    assert r.status_code == 402 and "terminou" in r.json()["detail"]


def test_convite_continua_dando_os_dias_sem_cartao(app):
    from utils.convites import novo_convite, resgatar
    from utils.database import engine
    c, uid = app
    c.post("/onboarding/concluir", json={**RASCUNHO, "cartao": True})
    resgatar(engine, uid, novo_convite(engine, dias=30))
    p = c.get("/perfil").json()
    assert p["modo_consulta"] is False and p["dias_restantes_trial"] == 30


def test_fatura_zero_do_teste_nao_conta_como_assinatura(app, monkeypatch):
    import stripe
    import api.router as router
    from utils import funil, plano_gratis
    from utils.database import engine
    c, uid = app
    c.post("/onboarding/concluir", json={**RASCUNHO, "cartao": True})
    eventos = []
    monkeypatch.setattr(router, "STRIPE_WEBHOOK_SECRET", "whsec_teste")
    monkeypatch.setattr(router, "STRIPE_SECRET_KEY", "")
    monkeypatch.setattr(stripe.Webhook, "construct_event", lambda *a: stripe.Event.construct_from(eventos.pop(0), "sk_test"))

    def enviar(tipo, obj):
        eventos.append({"id": "evt", "object": "event", "type": tipo, "data": {"object": obj}})
        assert c.post("/webhook/stripe", content=b"{}", headers={"stripe-signature": "x"}).status_code == 200
    cus = "cus_" + uid
    enviar("checkout.session.completed", {"object": "checkout.session", "client_reference_id": uid, "customer": cus, "amount_total": 0})
    enviar("invoice.paid", {"object": "invoice", "id": "in_0", "customer": cus, "amount_paid": 0})
    assert c.get("/perfil").json()["modo_consulta"] is False and plano_gratis.em_teste_com_cartao(engine, uid)
    enviar("invoice.paid", {"object": "invoice", "id": "in_1", "customer": cus, "amount_paid": 5990})
    assert not plano_gratis.em_teste_com_cartao(engine, uid)
    assert funil.registrar(engine, uid, "assinou", "x") is False   # já estava registrado
    assert funil.registrar(engine, uid, "teste_cartao", "x") is False


def test_meta_recebe_teste_e_compra_com_o_valor_certo(app, monkeypatch):
    from utils import afiliados, funil, rastreamento as r
    from utils.database import engine
    c, uid = app
    pro, enviados, sessao = {"plano": "pro"}, [], {}
    monkeypatch.setattr(r, "st", NS(session_state=sessao))
    monkeypatch.setattr(r, "evento", lambda ga, meta, params=None, uma_vez=None: enviados.append((meta, params.get("value"))))

    def abre(perfil=pro, nova=True):
        sessao.clear() if nova else None
        r.assinatura_do_site(perfil, uid)
        feitos = enviados[:]
        enviados.clear()
        return feitos

    def zera():
        with engine.begin() as con:
            con.execute(text("DELETE FROM eventos_funil WHERE usuario_id = :u"), {"u": uid})
    funil.criar_tabela(engine)
    assert abre() == []                                        # Pro de cortesia: nenhum pagamento
    funil.registrar(engine, uid, "teste_cartao", "site")
    assert abre({"plano": "gratuito"}) == []
    assert abre() == [("StartTrial", 0)] and abre() == []      # uma vez por conta, mesmo em outro aparelho
    funil.registrar(engine, uid, "assinou", "stripe:trimestral")
    assert abre() == [("Purchase", 149.9)] and abre() == []
    for canal, indicada, valor in (("stripe:mensal", False, 59.9), ("stripe:anual", False, 479.9), ("stripe:anual", True, 429.9),
                                   ("stripe:outro", False, None)):
        zera()
        monkeypatch.setattr(afiliados, "tem_desconto_indicada", lambda *a, i=indicada: i)
        funil.registrar(engine, uid, "assinou", canal)
        assert abre() == [("Purchase", valor)]
    for canal, extra in (("google:mensal", None), ("stripe:mensal", "estornou")):   # o celular avisa por lá; estorno não é venda
        zera()
        funil.registrar(engine, uid, "assinou", canal)
        funil.registrar(engine, uid, extra, "stripe")
        assert abre() == []


def test_checkout_usa_o_preco_do_link_e_pede_cartao(monkeypatch):
    import stripe
    from utils import checkout_teste as ck
    feito = {}
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_x")
    monkeypatch.setattr(ck, "_precos", {})
    monkeypatch.setattr(stripe.PaymentLink, "list", lambda **k: NS(auto_paging_iter=lambda: iter([NS(id="plink_1", url="https://buy/x")])))
    monkeypatch.setattr(stripe.PaymentLink, "list_line_items", lambda i, **k: NS(data=[NS(price=NS(id="price_1"))]))
    monkeypatch.setattr(stripe.checkout.Session, "create", lambda **k: feito.update(k) or NS(url="https://checkout/1"))
    assert ck.criar("https://buy/x", "uid1", "a@b.c", 7, "https://app") == "https://checkout/1"
    assert feito["line_items"] == [{"price": "price_1", "quantity": 1}] and feito["client_reference_id"] == "uid1"
    assert feito["payment_method_collection"] == "always" and feito["subscription_data"]["trial_period_days"] == 7
    with pytest.raises(RuntimeError):
        ck.criar("https://buy/desconhecido", "uid1", "", 7, "https://app")


def test_site_desligado_por_padrao(monkeypatch):
    from utils import plano_gratis
    monkeypatch.delenv("CARTAO_APOS_PROPOSTA", raising=False)
    assert plano_gratis.ligado_no_site() is False
    monkeypatch.setenv("CARTAO_APOS_PROPOSTA", "1")
    assert plano_gratis.ligado_no_site() is True


def _tela_plano():
    import streamlit as st
    from utils import auth_guard
    auth_guard.require_auth = lambda *a, **k: None
    from pages import plano
    plano.show()


def test_tela_dos_7_dias_mostra_data_e_valor(app, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from utils import checkout_teste
    from utils.database import Database
    c, uid = app
    c.post("/onboarding/concluir", json={**RASCUNHO, "cartao": True})
    chamado = {}
    monkeypatch.setattr(checkout_teste, "criar", lambda *a: chamado.update(a=a) or "https://checkout.stripe.com/c/teste")
    at = AppTest.from_function(_tela_plano, default_timeout=30)
    at.session_state["usuario_id"] = uid
    at.session_state["authenticated"] = True
    at.session_state["usuario"] = {"email": f"{uid}@teste.com"}
    at.session_state["db"] = Database(uid)
    at.run()
    assert not at.exception
    tela = " ".join(m.value for m in at.markdown)
    assert "7 dias grátis" in tela and "R$ 0,00" in tela and "R$ 479,90" in tela
    at.radio(key="pl_teste_plano").set_value("mensal").run()
    assert "R$ 59,90" in " ".join(m.value for m in at.markdown)
    at.button(key="pl_teste").click().run()
    assert not at.exception and chamado["a"][1] == uid and chamado["a"][3] == 7
    assert "https://checkout.stripe.com/c/teste" in " ".join(m.value for m in at.markdown)


def test_gerenciar_assinatura_abre_o_stripe_com_um_clique(app, monkeypatch):
    from sqlalchemy import text
    from streamlit.testing.v1 import AppTest
    from pages import plano
    from utils.database import Database, engine
    c, uid = app
    c.post("/onboarding/concluir", json=RASCUNHO)
    with engine.begin() as con:
        con.execute(text("UPDATE perfis SET plano = 'pro', assinatura_origem = 'stripe' WHERE usuario_id = :u"), {"u": uid})
    monkeypatch.setattr(plano, "_criar_portal_session", lambda e: ("https://billing.stripe.com/p/teste", None))
    at = AppTest.from_function(_tela_plano, default_timeout=30)
    at.session_state["usuario_id"] = uid
    at.session_state["authenticated"] = True
    at.session_state["usuario"] = {"email": f"{uid}@teste.com"}
    at.session_state["db"] = Database(uid)
    at.run()
    at.button(key="pl_portal").click().run()
    assert not at.exception
    assert 'http-equiv="refresh" content="0; url=https://billing.stripe.com/p/teste"' in " ".join(m.value for m in at.markdown)
