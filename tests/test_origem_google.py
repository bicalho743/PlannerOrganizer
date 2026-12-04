"""Origem do anúncio na volta do login do Google e navegador interno do Instagram/Facebook (Google simulado)."""
import json
import os
import sys
import types
import uuid
from urllib.parse import parse_qs, urlparse

import pytest
import streamlit as st
from sqlalchemy import text
from streamlit.testing.v1 import AppTest

from utils import google_auth_component as gac
from utils import onboarding_novo as ob

pytestmark = pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="precisa do Postgres de teste")

UTMS = {"utm_source": "facebook", "utm_medium": "paid", "utm_campaign": "teste_google", "utm_content": "video1"}
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
INTERNOS = [IPHONE + "Mobile/22A3354 Instagram 350.0.0.0 (iPhone14,5)", IPHONE + "Mobile/22A [FBAN/FBIOS;FBAV/480.0.0.0]",
            "Mozilla/5.0 (Linux; Android 14; wv) Chrome/130 Mobile Safari/537.36 [fb_iab/FB4A;fbav/480.0.0.0;]"]
COMUNS = ["Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/130.0.0.0 Mobile Safari/537.36",
          IPHONE + "Version/18.0 Mobile/15E148 Safari/604.1", None]


@pytest.fixture
def uid(monkeypatch):
    """Conta nova que o Google simulado devolve. Nada sai para a internet."""
    import api.router as router
    from utils import boas_vindas
    u = "origem_g_" + uuid.uuid4().hex[:8]

    def post(url, **k):
        if "createAuthUri" in url:
            d = {"authUri": "https://accounts.google.com/o/oauth2/auth?client_id=x&state=abc", "sessionId": "sessao"}
        elif "oauth2.googleapis.com" in url:
            d = {"id_token": "falso"}
        else:
            d = {"localId": u, "email": f"{u}@teste.com", "displayName": "Clara"}
        return types.SimpleNamespace(json=lambda: d)
    monkeypatch.setattr(gac, "requests", types.SimpleNamespace(post=post))
    monkeypatch.setattr(gac, "_get_firebase_api_key", lambda: "chave-falsa")
    monkeypatch.setattr(boas_vindas, "enviar_se_nova", lambda *a, **k: None)
    yield u
    router._apagar_dados_do_usuario(u)


def _app(**params):
    at = AppTest.from_file("../app.py", default_timeout=90)
    for k, v in params.items():
        at.query_params[k] = v
    return at


def _na_conta(at):
    """Já respondeu tudo e está na tela da conta."""
    at.run()
    at.session_state["_ob"] = {**ob._novo(), "nome": "Clara", "amb": {"Cozinha": 1}, "cliente": "Juliana", "passo": "conta"}
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def _botao(at):
    return next((m.value for m in at.markdown if "Continuar com Google" in m.value), None)


def _volta_do_google(at):
    """Sessão nova, no endereço base, só com o que o Google devolve."""
    link = _botao(at).split('href="')[1].split('"')[0].replace("&amp;", "&")
    volta = _app(code="codigo", state=parse_qs(urlparse(link).query)["state"][0]).run()
    assert not volta.exception, [e.value for e in volta.exception]
    return volta


def _gravada(u):
    from utils.database import engine
    with engine.connect() as c:
        o = c.execute(text("SELECT origem_cadastro FROM perfis WHERE usuario_id = :u"), {"u": u}).scalar()
    return json.loads(o) if o else None


def test_volta_do_google_guarda_a_campanha(uid, monkeypatch):
    from utils import rastreamento
    from utils.database import Database, engine
    from utils.funil_admin import carregar, montar
    from datetime import date, timedelta
    eventos = []
    original = rastreamento.evento
    monkeypatch.setattr(rastreamento, "evento", lambda ga, meta, params=None, **k: (eventos.append((meta, dict(params or {}))),
                                                                                    original(ga, meta, params, **k)))
    _volta_do_google(_na_conta(_app(comecar="1", **UTMS)))
    assert _gravada(uid) == UTMS
    assert ("CompleteRegistration", UTMS) in eventos               # a origem já estava na sessão antes do cadastro
    assert len(Database(uid).get_propostas()) == 1
    hoje = date.today()
    linhas = [x for x in carregar(engine, hoje - timedelta(days=1), hoje) if x.get("email") == f"{uid}@teste.com"]
    por = montar(linhas, 2, hoje)["por_origem"]
    assert len(por) == 1 and por[0]["utm_campaign"] == "teste_google" and por[0]["cadastros"] == 1


def test_ref_da_afiliada_volta_do_google(uid, monkeypatch):
    from utils import convites
    ligados = []
    monkeypatch.setattr(convites, "resgatar", lambda e, u, ref: ligados.append((u, ref)))
    at = _na_conta(_app(comecar="1", ref="TAMARA", **UTMS))
    _volta_do_google(at)
    assert ligados == [(uid, "TAMARA")] and _gravada(uid) == {**UTMS, "ref": "TAMARA"}


def test_conta_com_origem_nao_muda(uid):
    from utils.database import Database
    db = Database(uid)
    db.create_perfil(uid, f"{uid}@teste.com", "Clara")
    db.salvar_origem_cadastro({"utm_campaign": "primeira"})
    _volta_do_google(_na_conta(_app(comecar="1", **UTMS)))
    assert _gravada(uid) == {"utm_campaign": "primeira"}


def test_rascunho_antigo_sem_origem_conclui(uid):
    from utils.database import Database, engine
    at = _na_conta(_app(comecar="1"))
    with engine.begin() as c:                                      # como os gravados antes da mudança
        c.execute(text("UPDATE onboarding_rascunhos SET origem = NULL WHERE token = :t"), {"t": at.session_state["_ob"]["token"]})
    _volta_do_google(at)
    assert _gravada(uid) is None and len(Database(uid).get_propostas()) == 1


def test_tabela_antiga_ganha_a_coluna():
    from utils.database import engine
    with engine.begin() as c:
        ob._tabela(c)
        c.execute(text("ALTER TABLE onboarding_rascunhos DROP COLUMN origem"))
    st.session_state["_origem_visita"] = dict(UTMS)
    tok = ob.salvar_rascunho(ob._novo())
    st.session_state.pop("_origem_visita")
    ob.recuperar_origem(tok)
    assert st.session_state["_origem_visita"] == UTMS
    st.session_state.clear()


def test_salvar_de_novo_e_origem_da_sessao():
    st.session_state.clear()
    st.session_state["_origem_visita"] = {**UTMS, "utm_content": "x" * 90, "outro": "nao entra"}
    st.session_state["_ref_afiliada"] = "TAMARA"
    o = ob._novo()
    tok = ob.salvar_rascunho(o)
    esperada = {**UTMS, "utm_content": "x" * 60, "ref": "TAMARA"}
    st.session_state.clear()
    ob.salvar_rascunho(o)                                          # sessão sem origem não apaga a gravada
    ob.recuperar_origem(tok)
    assert st.session_state["_origem_visita"] == esperada
    st.session_state["_origem_visita"] = {"utm_campaign": "da_sessao"}
    ob.recuperar_origem(tok)
    assert st.session_state["_origem_visita"] == {"utm_campaign": "da_sessao"}
    assert "origem" not in ob.carregar_rascunho(tok) and "utm_source" not in json.dumps(ob.carregar_rascunho(tok))
    st.session_state.clear()
    ob.recuperar_origem("nao-existe")
    assert "_origem_visita" not in st.session_state


def test_proposta_igual_com_e_sem_origem():
    import api.router as router
    from utils.database import Database
    linhas, contas = [], ["origem_p1_" + uuid.uuid4().hex[:6], "origem_p2_" + uuid.uuid4().hex[:6]]
    try:
        for u, origem in zip(contas, (UTMS, None)):
            st.session_state.clear()
            if origem:
                st.session_state["_origem_visita"] = dict(origem)
            db = Database(u)
            db.create_perfil(u, f"{u}@teste.com", "Clara")
            ob.salvar_rascunho({**ob._novo(), "nome": "Clara", "amb": {"Cozinha": 1}, "cliente": "Juliana"})
            st.session_state.pop("_ob", None)
            assert ob.concluir(db)
            p = db.get_propostas()
            assert len(p) == 1
            linhas.append(p.iloc[0].drop([c for c in p.columns if c == "id" or c.endswith("_id") or "criad" in c or "atualiz" in c]).astype(str).to_dict())
            assert "facebook" not in json.dumps(db.get_onboarding(), default=str)
        assert linhas[0] == linhas[1]
    finally:
        st.session_state.clear()
        for u in contas:
            router._apagar_dados_do_usuario(u)


def test_volta_pelo_endereco_recupera_a_origem(uid):
    at = _na_conta(_app(comecar="1", **UTMS))
    novo = _app(onb=at.session_state["_ob"]["token"]).run()
    assert not novo.exception and novo.session_state["_origem_visita"] == UTMS


def _email(monkeypatch, u):
    from utils.database import Database

    def registrar(e, senha, nome):
        Database(u).create_perfil(u, e, nome)
        st.session_state.usuario_id, st.session_state.usuario = u, {"id": u, "email": e, "nome": nome}
        return {"success": True}
    falso = types.ModuleType("utils.firebase_auth")
    falso.firebase_auth = types.SimpleNamespace(register=registrar)
    monkeypatch.setitem(sys.modules, "utils.firebase_auth", falso)


def _navegador(monkeypatch, ua):
    monkeypatch.setattr(type(st.context), "headers", property(lambda s: {"User-Agent": ua} if ua else {}))


@pytest.mark.parametrize("ua", [INTERNOS[0], COMUNS[0]])
def test_cadastro_por_email_grava_a_origem(uid, monkeypatch, ua):
    _email(monkeypatch, uid)
    _navegador(monkeypatch, ua)
    at = _na_conta(_app(comecar="1", **UTMS))
    at.text_input[0].input(f"{uid}@teste.com")
    at.text_input[1].input("segredo123")
    at.checkbox[0].check()
    next(b for b in at.button if "Criar conta e baixar" in b.label).click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert _gravada(uid) == UTMS


def _telas(monkeypatch, ua):
    _email(monkeypatch, "nao-usada")
    _navegador(monkeypatch, ua)
    conta = _na_conta(_app(comecar="1"))
    entrar = _app(entrar="1").run()
    cadastro = _app(entrar="1")
    cadastro.session_state["login_page"] = "registrar"
    cadastro.run()
    for at in (conta, entrar, cadastro):
        assert not at.exception, [e.value for e in at.exception]
    return conta, entrar, cadastro


@pytest.mark.parametrize("ua", INTERNOS)
def test_dentro_do_instagram_e_facebook_so_email(uid, monkeypatch, ua):
    conta, entrar, cadastro = _telas(monkeypatch, ua)
    for at in (conta, entrar, cadastro):
        assert _botao(at) is None
        assert any("navegador do celular" in m.value for m in at.markdown)
        assert any(t.label.lower().startswith(("e-mail", "email")) for t in at.text_input)
    assert not any(b.label == "Entrar com e-mail" for b in entrar.button)
    assert any(b.label == "Esqueci a senha" for b in entrar.button)


@pytest.mark.parametrize("ua", COMUNS)
def test_navegador_comum_tem_os_dois_caminhos(uid, monkeypatch, ua):
    conta, entrar, cadastro = _telas(monkeypatch, ua)
    for at in (conta, entrar, cadastro):
        assert _botao(at)
        assert not any("navegador do celular" in m.value for m in at.markdown)
    assert conta.text_input and cadastro.text_input
    assert any(b.label == "Entrar com e-mail" for b in entrar.button)
