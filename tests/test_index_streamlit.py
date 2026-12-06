from utils import index_streamlit as ix

ORIGINAL = ('<!doctype html><html><head><title>Streamlit</title><script src="./static/js/index.abc12345.js"></script>'
            '</head><body><noscript>You need to enable JavaScript to run this app.</noscript><div id="root"></div></body></html>')


def test_ajusta_titulo_descricao_noindex_e_aviso():
    html = ix.ajustar_html(ORIGINAL)
    assert "<title>Planner Organiza · Entrar</title>" in html
    assert '<meta name="robots" content="noindex" />' in html
    assert 'name="description"' in html
    assert "You need to enable JavaScript" not in html
    assert "plannerorganiza.com.br" in html
    # a landing pré-carrega os arquivos do app procurando src="./static/js/...": isso não muda
    assert 'src="./static/js/index.abc12345.js"' in html


def test_nao_repete():
    uma = ix.ajustar_html(ORIGINAL)
    assert ix.ajustar_html(uma) == uma
    assert uma.count('name="robots"') == 1


def test_arquivo_de_verdade(tmp_path, monkeypatch):
    arq = tmp_path / "index.html"
    arq.write_text(ORIGINAL, encoding="utf-8")
    monkeypatch.setattr(ix, "caminho_index", lambda: str(arq))
    monkeypatch.setattr(ix, "_feito", False)
    ix.ajustar_index_streamlit()
    assert "<title>Planner Organiza · Entrar</title>" in arq.read_text(encoding="utf-8")


def test_falha_nao_derruba_o_app(monkeypatch):
    monkeypatch.setattr(ix, "caminho_index", lambda: "/nao/existe/index.html")
    monkeypatch.setattr(ix, "_feito", False)
    ix.ajustar_index_streamlit()  # só registra o aviso
