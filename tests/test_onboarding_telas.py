"""Boas-vindas do site: uma informação por tela, do começo até a conta criada (com e sem o cartão depois da proposta)."""
import os
import uuid

import pytest
from sqlalchemy import text
from streamlit.testing.v1 import AppTest

from utils import onboarding_novo as ob

pytestmark = pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="precisa do Postgres de teste")


def _toca(at, texto):
    b = next(b for b in at.button if texto in b.label and not b.disabled)
    b.click().run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def _escreve(at, texto, botao="Continuar"):
    at.text_input[0].input(texto)
    return _toca(at, botao)


def _passo(at):
    return at.session_state["_ob"]["passo"]


def _telas():
    from utils import onboarding_novo
    onboarding_novo.mostrar()


def _ate_a_festa(at, meu=False):
    _toca(at, "Continuar")                                   # boas-vindas
    _toca(at, "Continuar")                                   # nome vazio não passa
    assert _passo(at) == "nome" and at.error
    _escreve(at, "Clara")
    _toca(at, "Pular")
    if meu:
        _toca(at, "Já tenho o meu preço")
        _toca(at, "Por hora")
        _toca(at, "R$ 100")
        assert at.session_state["_ob"]["preco"] == 100
        _toca(at, "Continuar")
    else:
        _toca(at, "Quero calcular")
        _toca(at, "R$ 6.000")
        at.number_input[0].increment().run()
        assert at.session_state["_ob"]["renda"] == 6500
        _toca(at, "Continuar")
        _toca(at, "Continuar")                               # dias
    _toca(at, "Continuar")                                   # horas
    _toca(at, "MEI")
    if not meu:
        assert _passo(at) == "suahora"
        _toca(at, "Continuar")
    _toca(at, "Organização")
    assert next(b for b in at.button if b.label == "Continuar").disabled   # sem ambiente não continua
    _toca(at, "Cozinha")
    _toca(at, "Closet")
    _toca(at, "Continuar")
    at.number_input[0].increment().run()                     # cozinha: 6 -> 7 h
    _toca(at, "Continuar")
    at.number_input[0].increment().run()                     # uma assistente
    _toca(at, "Continuar")
    assert _passo(at) == "assisthora"
    _toca(at, "Continuar")
    o = at.session_state["_ob"]
    assert _passo(at) == "valor" and o["valor"] is None and o["amb_horas"] == {"Cozinha": 7.0} and o["assist"] == 1
    sugerido = int(round(ob.orcamento(o)["sugerido"]))
    assert at.number_input[0].value == sugerido
    if meu:
        assert sugerido == 12 * 100 + 6 * 30
    at.number_input[0].increment().run()
    assert at.session_state["_ob"]["valor"] == sugerido + 50
    _toca(at, "Continuar")
    at.number_input[0].increment().run()                     # sinal 25%, sem mexer no valor
    o = at.session_state["_ob"]
    assert o["sinal_pct"] == 25 and o["valor"] == sugerido + 50
    _toca(at, "Continuar")
    _escreve(at, "Juliana Ferraz")
    _escreve(at, "119", "Ver minha proposta")
    assert _passo(at) == "telcliente" and at.error
    _escreve(at, "+55 11 99999-0000", "Ver minha proposta")
    assert at.session_state["_ob"]["tel_cliente"] == "(11) 99999-0000"
    _toca(at, "Continuar")                                   # cor
    _escreve(at, "11987654321")
    assert _passo(at) == "festa" and at.session_state["_ob"]["token"]
    return sugerido + 50


@pytest.mark.parametrize("meu", [False, True])
def test_percurso_ate_a_proposta_pronta(meu):
    at = AppTest.from_function(_telas, default_timeout=60).run()
    _ate_a_festa(at, meu)
    _toca(at, "Entre para baixar o Planner")
    assert _passo(at) == "conta"
    for _ in range(40):                                      # voltar passa por todas as telas até as boas-vindas
        if _passo(at) == "inicio":
            break
        voltar = next(b for b in at.button if (b.key or "").startswith("ob_v_")) if _passo(at) != "festa" else None
        if voltar is None:
            at.session_state["_ob"]["passo"] = "whatsapp"
            at.run()
        else:
            voltar.click().run()
        assert not at.exception, [e.value for e in at.exception]
    assert _passo(at) == "inicio"


def test_cliente_de_exemplo_pula_o_telefone_dela():
    o = ob._novo()
    assert "telcliente" not in ob.ordem_de({**o, "cliente": ob.CLIENTE_EXEMPLO})
    assert "telcliente" in ob.ordem_de({**o, "cliente": "Juliana"})
    assert "assisthora" not in ob.ordem_de(o) and "assisthora" in ob.ordem_de({**o, "assist": 2})


def test_nome_do_pdf_com_acento(tmp_path, monkeypatch):
    from utils import ui
    monkeypatch.setattr(ui, "_PASTA_PDF", str(tmp_path))
    url, nome = ui.publicar_pdf(b"%PDF", "Proposta_João_1.pdf")
    assert nome == "Proposta_João_1.pdf" and url.endswith("/Proposta_Joao_1.pdf")


def test_telefone():
    assert ob._fone("11987654321") == "(11) 98765-4321" and ob._fone("(11) 3333-4444") == "(11) 3333-4444"
    assert ob._fone("+55 11 98765-4321") == "(11) 98765-4321" and ob._fone("98765") is None


@pytest.mark.parametrize("cartao", ["", "1"])
def test_conta_criada_com_e_sem_cartao(monkeypatch, cartao):
    """No site inteiro (app.py): cria a conta no fim, grava a proposta e mostra o que vem depois."""
    import sys
    import types
    import streamlit as st
    from utils import checkout_teste, plano_gratis
    from utils.database import Database, engine
    import api.router as router
    uid = "onb_tela_" + uuid.uuid4().hex[:8]
    email = f"{uid}@teste.com"
    monkeypatch.setenv("CARTAO_APOS_PROPOSTA", cartao)
    monkeypatch.setattr(checkout_teste, "disponivel", lambda: True)

    def registrar(e, senha, nome):
        Database(uid).create_perfil(uid, e, nome)
        st.session_state.usuario_id, st.session_state.usuario = uid, {"id": uid, "email": e, "nome": nome}
        return {"success": True}
    falso = types.ModuleType("utils.firebase_auth")          # o login de verdade (Firebase) fica fora do teste
    falso.firebase_auth = types.SimpleNamespace(register=registrar)
    monkeypatch.setitem(sys.modules, "utils.firebase_auth", falso)
    try:
        at = AppTest.from_file("../app.py", default_timeout=90)
        at.query_params["comecar"] = "1"
        at.run()
        valor = _ate_a_festa(at)
        _toca(at, "Entre para baixar o Planner")
        at.text_input[0].input(email)
        at.text_input[1].input("segredo123")
        at.checkbox[0].check()
        _toca(at, "Criar conta e baixar o PDF")
        props = Database(uid).get_propostas()
        assert len(props) == 1 and float(props.iloc[0]["valor"]) == valor
        texto = " ".join(m.value for m in at.markdown)
        assert "Agora é só enviar" in texto
        assert plano_gratis.conta_cartao(engine, uid) is (cartao == "1")
        if cartao:
            assert "sem cartão" not in texto and "Você está no Plano Grátis" not in texto
            resumo = at.session_state["_ob_resumo"]
            # os menus abrem e só mostram: sem aviso nenhum até tentar gravar
            for menu, pagina in (("clientes", "Clientes"), ("agenda", "Agenda"), ("financeiro", "Financeiro")):
                at.button(key=f"main_menu_{menu}").click().run()
                texto = " ".join(m.value for m in at.markdown)
                assert at.session_state["current_page"] == pagina and "Agora é só enviar" not in texto
                assert not at.toast and "_bloqueio_tentado" not in at.session_state and "Você está no Plano Grátis" in texto
            with engine.connect() as c:                      # o funil registra a conta mesmo no Plano Grátis
                assert c.execute(text("SELECT count(*) FROM eventos_funil WHERE usuario_id = :u AND nome = 'conta_criada'"), {"u": uid}).scalar() == 1
            at.session_state["_ob_resumo"] = resumo
            at.run()
            _toca(at, "Continuar")
            assert at.session_state["current_page"] == "Plano"
            assert not at.toast and "_bloqueio_tentado" not in at.session_state   # "Começar 7 dias grátis" abre sem aviso
            texto = " ".join(m.value for m in at.markdown)
            assert "7 dias grátis para usar tudo" in texto and "R$ 0,00" in texto
        else:
            _toca(at, "Ir para o meu Início")
            assert at.session_state["current_page"] == "Dashboard"
    finally:
        router._apagar_dados_do_usuario(uid)
