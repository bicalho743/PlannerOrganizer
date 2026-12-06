"""
Página inicial do Streamlit (static/index.html) com o nome do Planner, para o Google.

Sem isto, a busca pela marca mostra app.plannerorganiza.com.br com o título "Streamlit" e o texto "You need to enable
JavaScript to run this app": o Google guarda o HTML que o Streamlit entrega, antes do st.set_page_config rodar.

O que muda no arquivo (uma vez por processo; o servidor lê o arquivo do disco a cada visita):
- título "Planner Organiza" e descrição em português;
- noindex: quem procura a marca deve cair na página de vendas (plannerorganiza.com.br), não na tela do sistema;
- o aviso de "sem JavaScript" em português, com o link da página de vendas.
Se o arquivo não puder ser alterado (pasta só de leitura), o app segue normal.
"""
import logging
import os
import re

MARCA = "<!-- planner-organiza-index -->"
TITULO = "Planner Organiza · Entrar"
DESCRICAO = ("Entre no Planner Organiza, o app da personal organizer: precificação, propostas em PDF, clientes, agenda "
             "e financeiro.")
NOSCRIPT = ('<noscript>Para usar o Planner Organiza, ative o JavaScript do navegador. Conheça o app em '
            '<a href="https://plannerorganiza.com.br/">plannerorganiza.com.br</a>.</noscript>')

_feito = False


def ajustar_html(html: str) -> str:
    """Devolve o index.html do Streamlit com título, descrição, noindex e aviso em português (sem repetir)."""
    if MARCA in html:
        return html
    html = re.sub(r"<title>[^<]*</title>", f"<title>{TITULO}</title>", html, count=1)
    html = re.sub(r"<noscript>.*?</noscript>", NOSCRIPT, html, count=1, flags=re.S)
    extra = (f'{MARCA}<meta name="description" content="{DESCRICAO}" />'
             '<meta name="robots" content="noindex" />')
    return html.replace("</head>", extra + "</head>", 1)


def caminho_index():
    import streamlit
    return os.path.join(os.path.dirname(streamlit.__file__), "static", "index.html")


def ajustar_index_streamlit():
    global _feito
    if _feito:
        return
    _feito = True
    try:
        caminho = caminho_index()
        with open(caminho, encoding="utf-8") as f:
            atual = f.read()
        novo = ajustar_html(atual)
        if novo != atual:
            with open(caminho, "w", encoding="utf-8") as f:
                f.write(novo)
    except Exception as e:  # pasta só de leitura ou Streamlit diferente: não atrapalha o app
        logging.getLogger(__name__).warning("index.html do Streamlit não ajustado: %s", e)
