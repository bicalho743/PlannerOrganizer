"""
Botão de PDF no topo do detalhe da proposta: antes de concluir baixa a proposta; depois, o relatório da cliente.
Caso de 04/12/2026: a nº 021, já finalizada, baixava a "Proposta de Serviço".

Bate no PostgreSQL de DATABASE_URL; usa um usuario_id único e apaga tudo no fim.
"""
import os
import uuid

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="DATABASE_URL não definido")


def _tela():
    import streamlit as st
    from pages import propostas_unificado as pu
    df = st.session_state.db.get_propostas()
    p = df[df["id"] == st.session_state["pid"]].iloc[0].to_dict()
    pu._det_acoes(p["id"], p, pu._status_de(p), {"telefone": ""}, {})
    pu._aba_relatorios(p["id"], p, pu._status_de(p))


@pytest.mark.parametrize("status,rotulo,titulo,nao", [
    ("em_aberto", "Baixar PDF", "Proposta de Serviço", "Fechamento do Serviço"),
    ("em_execucao", "Baixar PDF", "Proposta de Serviço", "Fechamento do Serviço"),
    ("finalizada", "Relatório da cliente", "Fechamento do Serviço", "Proposta de Serviço"),
])
def test_pdf_do_topo(status, rotulo, titulo, nao, monkeypatch):
    from PyPDF2 import PdfReader
    from streamlit.testing.v1 import AppTest
    from utils import ui
    from utils.database import Database, engine
    uid = f"test-topo-{uuid.uuid4().hex[:12]}"
    db = Database(usuario_id=uid)
    pid = int(db.add_proposta(cliente_id=db.add_cliente(nome="Daniela Garcia"), descricao="Closet", valor=1000.0,
                              status=status, gerar_transacoes_automaticas=False))
    baixados = []
    publicar = ui.publicar_pdf
    monkeypatch.setattr(ui, "publicar_pdf", lambda arq, nome: baixados.append(
        " ".join(p.extract_text() or "" for p in PdfReader(arq).pages)) or publicar(arq, nome))
    try:
        at = AppTest.from_function(_tela, default_timeout=60)
        at.session_state["usuario_id"] = uid
        at.session_state["authenticated"] = True
        at.session_state["db"] = Database(usuario_id=uid)
        at.session_state["pid"] = pid
        at.run()
        assert not at.exception
        topo = [b for b in at.button if str(b.key).startswith(f"gen_proposta_det_{pid}_")]
        assert [b.label for b in topo] == [rotulo]
        topo[0].click().run()
        assert not at.exception and len(baixados) == 1
        assert titulo in baixados[0] and nao not in baixados[0]
        # a proposta continua disponível em Relatórios PDF depois de concluir
        prop = [b for b in at.button if b.key == f"gen_rel_prop_{pid}"]
        assert len(prop) == (0 if status == "em_execucao" else 1)
        if status == "finalizada":
            assert "Serviço concluído" in baixados[0]
            prop[0].click().run()
            assert not at.exception and "Proposta de Serviço" in baixados[1]
    finally:
        with engine.begin() as c:
            for t in ("financeiro", "propostas", "clientes"):
                c.execute(text(f"DELETE FROM {t} WHERE usuario_id = :u"), {"u": uid})
