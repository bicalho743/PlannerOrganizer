"""
Onboarding do site antes da conta: "Seu primeiro orçamento em 3 minutos".

A visitante monta tudo sem cadastro (nome e negócio, sua hora, primeiro orçamento, cliente, marca e
WhatsApp) e só cria a conta no fim, para baixar o PDF e guardar. Nada vai para o banco antes disso,
a não ser o rascunho (tabela onboarding_rascunhos), salvo ao chegar na tela da conta: o login com o
Google sai do site e volta numa sessão nova, então o rascunho segue pelo código ?onb= (e pelo
"state" do Google). Depois do login, concluir() grava os números da Precificação, o perfil (nome,
negócio, WhatsApp, cor), a cliente e a proposta "Em aberto", e a tela final oferece o PDF.

Entradas: "Comece grátis" da landing (?cadastro=1), "Criar conta grátis" no login e ?comecar=1.
Quem já tem conta entra pelo link "Já tenho conta" e não passa por aqui.
"""
import json
import math
import secrets
import urllib.parse
from datetime import datetime

import streamlit as st
from sqlalchemy import text

from utils import precificacao as pr

from utils.onboarding_conta import (AMB_ORGANIZACAO, CLIENTE_EXEMPLO, COMODOS_MUDANCA, CORES, TIPOS,  # noqa: F401
                                    descricao, horas_do_orcamento, orcamento, parametros)  # noqa: F401
from utils import onboarding_conta as conta, plano_gratis

CHAVE = "_ob"
PASSOS = ["inicio", "voce", "hora", "orcamento", "cliente", "marca", "conta"]   # 1-6 numerados; "inicio" sem número

CARTAO = """<style>.main .block-container, [data-testid="stMainBlockContainer"] { max-width: 520px !important; }</style>"""
CSS = """<style>
.ob-topo { display:flex; justify-content:space-between; align-items:center; margin-bottom:4px; }
.ob-logo { font-family:'Cormorant Garamond',Georgia,serif; font-size:1.25rem; font-weight:600; color:#0D1B2A; }
.ob-logo b { color:#80631A; font-weight:600; }
.ob-n { font-size:.78rem; color:#6B7C94; }
.ob-barra { height:5px; background:#ECE7DC; border-radius:3px; margin:6px 0 14px; }
.ob-barra i { display:block; height:100%; background:#C9A84C; border-radius:3px; }
.ob-ey { font-size:.72rem; letter-spacing:.14em; font-weight:700; color:#80631A; text-transform:uppercase; }
.ob-t { font-family:'Cormorant Garamond',Georgia,serif; font-size:1.9rem; line-height:1.1; color:#0D1B2A;
        font-weight:600; margin:4px 0 6px; }
.ob-t em { color:#80631A; }
.ob-p { color:#5F6B7A; font-size:.93rem; margin:0 0 6px; }
.ob-dica { background:#FFFCF3; border:1px solid #EADFBF; border-radius:10px; padding:9px 12px; font-size:.86rem;
           color:#6B5208; margin:4px 0; }
.ob-res { background:#0D1B2A; border-radius:16px; padding:16px 18px; color:#fff; margin:8px 0 4px; }
.ob-res .l { font-size:.8rem; color:#C7CED8; }
.ob-res .v { font-family:'Cormorant Garamond',Georgia,serif; font-size:2.6rem; color:#C9A84C; font-weight:600;
             line-height:1.05; }
.ob-res .ln { display:flex; justify-content:space-between; font-size:.85rem; border-top:1px solid rgba(255,255,255,.12);
              padding:6px 0 0; margin-top:6px; color:#E7EBF0; }
.ob-res .ln b { color:#C9A84C; }
.ob-lista { margin:8px 0; } .ob-lista div { padding:7px 0; border-bottom:1px solid #EEE9DF; font-size:.93rem; }
.ob-lista b { color:#2F6B4F; margin-right:6px; }
.ob-pdf { border:1px solid #E6E1D6; border-radius:12px; overflow:hidden; margin:8px 0; font-size:.86rem; }
.ob-pdf .c { color:#fff; padding:10px 14px; font-family:'Cormorant Garamond',Georgia,serif; font-size:1.15rem; }
.ob-pdf .b { padding:10px 14px; color:#5F6B7A; }
.ob-pdf .tot { display:flex; justify-content:space-between; border-radius:8px; padding:8px 10px; margin-top:8px;
               font-weight:700; }
.stButton > button[kind="primary"], .stButton > button[data-testid="stBaseButton-primary"],
.stButton > button[kind="primary"] *, .stButton > button[data-testid="stBaseButton-primary"] * {
  background:#0D1B2A !important; color:#FFFFFF !important; border:none !important; font-weight:600 !important; }
.st-key-ob_comecar .stButton > button, .st-key-ob_comecar .stButton > button * { background:#C9A84C !important;
  color:#0D1B2A !important; }
.stButton > button[kind="primary"] { min-height:46px !important; border-radius:12px !important; }
.ob-pequeno { text-align:center; font-size:.78rem; color:#6B7C94; margin-top:4px; }
</style>"""


# ---------------------------------------------------------------- estado

def _novo():
    return conta.novo()


def estado():
    if CHAVE not in st.session_state:
        st.session_state[CHAVE] = _novo()
    return st.session_state[CHAVE]


def abrir(email=""):
    """Abre o onboarding na tela de entrada (sem conta)."""
    st.session_state.login_page = "onboarding"
    o = estado()
    if email:
        o["email"] = email


def _ir(passo):
    estado()["passo"] = passo
    st.rerun()


# ---------------------------------------------------------------- contas

def _brl(v):
    return conta.brl(v)


def _valor(o):
    return conta.valor(o)


# ---------------------------------------------------------------- rascunho no banco

def _engine():
    from utils.database import engine
    return engine


def _tabela(c):
    c.execute(text("CREATE TABLE IF NOT EXISTS onboarding_rascunhos (token TEXT PRIMARY KEY, dados TEXT NOT NULL, "
                   "criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP, usado_em TIMESTAMP, usuario_id TEXT)"))


def salvar_rascunho(o):
    tok = o.get("token") or secrets.token_urlsafe(16)
    o["token"] = tok
    dados = json.dumps({k: v for k, v in o.items() if k != "token"}, ensure_ascii=False)
    try:
        with _engine().begin() as c:
            _tabela(c)
            c.execute(text("INSERT INTO onboarding_rascunhos (token, dados) VALUES (:t, :d) "
                           "ON CONFLICT (token) DO UPDATE SET dados = :d"), {"t": tok, "d": dados})
    except Exception as e:
        print(f"[onboarding] rascunho: {e}", flush=True)
    st.session_state["_ob_token"] = tok
    return tok


def carregar_rascunho(tok):
    try:
        with _engine().begin() as c:
            _tabela(c)
            r = c.execute(text("SELECT dados FROM onboarding_rascunhos WHERE token = :t AND usado_em IS NULL"),
                          {"t": tok}).first()
        return json.loads(r[0]) if r else None
    except Exception as e:
        print(f"[onboarding] carregar: {e}", flush=True)
        return None


def _marcar_usado(tok, uid):
    try:
        with _engine().begin() as c:
            c.execute(text("UPDATE onboarding_rascunhos SET usado_em = :a, usuario_id = :u WHERE token = :t"),
                      {"a": datetime.now(), "u": uid, "t": tok})
    except Exception as e:
        print(f"[onboarding] marcar usado: {e}", flush=True)


def token_pendente():
    """Código do rascunho que espera a conta: da sessão, do Google (state) ou do endereço."""
    try:
        url = st.query_params.get("onb") or ""
    except Exception:
        url = ""
    return st.session_state.get("_ob_token") or st.session_state.get("_ob_token_google") or url


# ---------------------------------------------------------------- telas antes da conta

def _topo(n=None):
    st.markdown(CARTAO + CSS, unsafe_allow_html=True)
    num = f'<span class="ob-n">{n} de 6</span>' if n else ""
    barra = f'<div class="ob-barra"><i style="width:{n / 6 * 100:.0f}%"></i></div>' if n else ""
    st.markdown(f'<div class="ob-topo"><span class="ob-logo">Planner <b>Organiza</b></span>{num}</div>{barra}',
                unsafe_allow_html=True)


def _voltar(anterior, chave):
    if st.button("← Voltar", key=chave, type="tertiary"):
        _ir(anterior)


BORDAO_SITE = 'A casa delas em <em>ordem</em>. O seu negócio <em>também</em>.'

# Celular animado da tela de boas-vindas: ela "toca" nos ambientes, o preço sobe e a proposta sai pronta (8 s, em loop).
# Celular das boas-vindas: telas REAIS do app (conta de exemplo), as mesmas do topo da landing, trocando a cada 4 s
CELULAR = """<style>
.bv-cel { width:180px; max-width:52vw; margin:6px auto 0; background:#0D1B2A; border-radius:34px; padding:10px;
          box-shadow:0 18px 40px rgba(13,27,42,.18); position:relative; }
.bv-tela { background:#FAF8F3; border-radius:26px; overflow:hidden; position:relative; aspect-ratio:390/880; }
.bv-notch { position:absolute; top:10px; left:50%; transform:translateX(-50%); width:70px; height:16px; background:#0D1B2A;
            border-radius:0 0 12px 12px; z-index:2; }
.bv-tela img { position:absolute; top:26px; left:0; width:100%; height:calc(100% - 26px); object-fit:cover; object-position:top;
               opacity:0; animation:bvReal 12s infinite; }
.bv-tela img.r2 { animation-delay:4s; } .bv-tela img.r3 { animation-delay:8s; }
@keyframes bvReal { 0% { opacity:0; } 4% { opacity:1; } 33% { opacity:1; } 37% { opacity:0; } 100% { opacity:0; } }
@media (prefers-reduced-motion: reduce) { .bv-tela img { animation:none; } .bv-tela img.r1 { opacity:1; } }
@media (max-width:640px) { .bv-cel { width:150px; } }
.bv-bem { text-align:center; font-size:.78rem; font-weight:700; letter-spacing:.14em; text-transform:uppercase; color:#80631A; margin:22px 0 6px; }
.bv-bordao { text-align:center; font-family:'Cormorant Garamond',Georgia,serif; font-size:2.35rem; line-height:1.12; font-weight:600;
             color:#0D1B2A; margin:0 0 10px; text-wrap:balance; }
.bv-bordao em { font-style:normal; color:#B8943D; }
.bv-prova { text-align:center; font-size:.9rem; color:#5B6B80; margin:0 0 18px; }
.bv-prova b { color:#0D1B2A; }
.st-key-bv_continuar button { min-height:54px !important; border-radius:999px !important; font-size:1.05rem !important; }
.st-key-bv_entrar, .st-key-bv_entrar [data-testid="stElementContainer"], .st-key-bv_entrar .stButton {
  display:flex !important; justify-content:center !important; width:100% !important; }
.st-key-bv_entrar button, .st-key-bv_entrar button p { color:#5B6B80 !important; font-size:.98rem !important; }
.st-key-bv_entrar button p strong, .st-key-bv_entrar button p b { color:#80631A !important; }
.st-key-bv_continuar button, .st-key-bv_continuar button[kind] { border-radius:999px !important; min-height:54px !important; }
@media (max-width: 640px) { .bv-bordao { font-size:1.95rem; } }
</style>
<div class="bv-cel" role="img" aria-label="Telas reais do app Planner Organiza: preço de um projeto, propostas e o Início">
<div class="bv-notch"></div><div class="bv-tela">
<img class="r1" src="app/static/telas/app_precificacao.webp" alt="">
<img class="r2" src="app/static/telas/app_propostas.webp" alt="">
<img class="r3" src="app/static/telas/app_inicio.webp" alt="">
</div></div>"""


def _tela_inicio(o):
    """Boas-vindas (como a do app): celular mostrando o Planner, bordão, Continuar e "Já tem conta? Entrar"."""
    st.markdown(CARTAO + CSS, unsafe_allow_html=True)
    st.markdown(CELULAR, unsafe_allow_html=True)
    st.markdown(f'<div class="bv-bem">Bem-vinda ao Planner Organiza</div><div class="bv-bordao">{BORDAO_SITE}</div>'
                '<div class="bv-prova">Preço, proposta e clientes num lugar só · <b>'
                + ("comece grátis" if plano_gratis.ligado_no_site() else "7 dias grátis, sem cartão") + '</b></div>',
                unsafe_allow_html=True)
    with st.container(key="bv_continuar"):
        if st.button("Continuar", key="ob_comecar", type="primary", use_container_width=True):
            _evento("onboarding_inicio")
            _ir("voce")
    with st.container(key="bv_entrar"):
        if st.button("Já tem conta? **Entrar**", key="ob_ja_tenho", type="tertiary"):
            st.session_state.login_page = "login"
            st.rerun()


def _tela_voce(o):
    _topo(1)
    st.markdown('<div class="ob-ey">Prazer!</div><div class="ob-t">Como quer ser <em>chamada?</em></div>',
                unsafe_allow_html=True)
    o["nome"] = st.text_input("Seu nome", value=o["nome"], placeholder="Ana", key="ob_nome")
    o["empresa"] = st.text_input("Nome do seu negócio", value=o["empresa"], placeholder="Ana Ribeiro Organização",
                                 key="ob_empresa")
    st.markdown('<div class="ob-dica">💡 O nome do negócio já sai no topo da sua proposta.</div>',
                unsafe_allow_html=True)
    if st.button("Continuar", key="ob_voce_ok", type="primary", use_container_width=True):
        if not (o["nome"] or "").strip():
            st.error("Conta pra gente como quer ser chamada.")
        else:
            _ir("hora")
    _voltar("inicio", "ob_voce_v")


def _tela_hora(o):
    _topo(2)
    st.markdown('<div class="ob-ey">Quanto vale o seu trabalho</div>'
                '<div class="ob-t">Você já tem o <em>seu preço?</em></div>', unsafe_allow_html=True)
    modos = {"calcular": "Quero calcular (o app mostra quanto cobrar)", "meu": "Já tenho o meu preço"}
    o.setdefault("modo", "calcular")
    o.setdefault("cobra", "hora")
    o.setdefault("preco", 0)
    modo = st.radio("Seu preço", list(modos), format_func=modos.get, index=list(modos).index(o["modo"]),
                    key="ob_modo", label_visibility="collapsed")
    if modo != o["modo"]:
        o["modo"], o["valor"] = modo, None
    if o["modo"] == "meu":
        c1, c2 = st.columns(2)
        cobra = c1.radio("Como você cobra?", list(conta.COBRA), format_func=conta.COBRA.get,
                         index=list(conta.COBRA).index(o["cobra"]), horizontal=True, key="ob_cobra")
        lo, hi, passo = conta.PRECO_LIMITES[cobra]
        if cobra != o["cobra"] or not o["preco"]:
            o["cobra"], o["preco"], o["valor"] = cobra, conta.PRECOS_RAPIDOS[cobra][2], None
        o["horas"] = c2.number_input("Horas de trabalho por dia", 1.0, 14.0, float(o["horas"]), 0.5, key="ob_horas_meu", format="%.1f")
        rapido = st.pills("Valores comuns", conta.PRECOS_RAPIDOS[cobra], format_func=_brl,
                          key=f"ob_rapido_{cobra}", label_visibility="collapsed")
        if rapido and rapido != st.session_state.get("_ob_rapido_ult"):
            st.session_state["_ob_rapido_ult"] = rapido
            o["preco"] = float(rapido)
            st.session_state[f"ob_preco_{cobra}"] = float(rapido)
        chave = f"ob_preco_{cobra}"
        if chave not in st.session_state:
            st.session_state[chave] = float(min(max(o["preco"], lo), hi))
        o["preco"] = st.number_input("Quanto você cobra por hora (R$)" if cobra == "hora" else
                                     "Quanto você cobra por diária (R$)", float(lo), float(hi), step=float(passo),
                                     key=chave, format="%.0f")
    else:
        o["renda"] = st.number_input("Por mês, livre para você (R$)", 500.0, 100000.0, float(o["renda"]), 500.0,
                                     key="ob_renda", format="%.0f")
        c1, c2 = st.columns(2)
        o["dias"] = c1.number_input("Dias de atendimento no mês", 1, 31, int(o["dias"]), key="ob_dias")
        o["horas"] = c2.number_input("Horas por dia", 1.0, 14.0, float(o["horas"]), 0.5, key="ob_horas")
    formais = {"mei": "MEI", "simples": "Simples Nacional", "nao": "Ainda não sou formalizada"}
    o["formal"] = st.radio("Como o seu negócio é formalizado?", list(formais), format_func=formais.get,
                           index=list(formais).index(o["formal"]), horizontal=True, key="ob_formal")
    p = parametros(o)
    hora = pr.hora_sugerida(p)
    if o["modo"] == "meu":
        if o["cobra"] == "diaria":
            topo = (f'<div class="v">{_brl(o["preco"])} por diária</div><div class="ln"><span>Por hora '
                    f'({p["horas_dia"]:g} h por dia)</span><b>{_brl(round(hora))}</b></div>')
        else:
            topo = (f'<div class="v">{_brl(o["preco"])} por hora</div><div class="ln"><span>Diária ({p["horas_dia"]:g} h)'
                    f'</span><b>{_brl(round(hora * p["horas_dia"]))}</b></div>')
        st.markdown(f'<div class="ob-res"><div class="l">Seu preço</div>{topo}'
                    '<div class="ln"><span>O app usa esse valor nas suas propostas</span></div></div>'
                    '<p class="ob-p" style="font-size:.8rem">Depois você ajusta custos e margem em Precificação.</p>',
                    unsafe_allow_html=True)
    else:
        st.markdown(f'<div class="ob-res"><div class="l">Sua hora vale</div><div class="v">{_brl(round(hora))}</div>'
                    f'<div class="ln"><span>Diária ({p["horas_dia"]:g} h)</span><b>{_brl(round(hora * p["horas_dia"]))}</b></div>'
                    f'<div class="ln"><span>Abaixo de {_brl(round(pr.hora_minima(p)))} por hora a conta do mês não fecha</span></div></div>'
                    '<p class="ob-p" style="font-size:.8rem">Já contamos transporte, ferramentas e impostos com valores '
                    'comuns. Depois você ajusta tudo em Precificação.</p>', unsafe_allow_html=True)
    if st.button("Continuar", key="ob_hora_ok", type="primary", use_container_width=True):
        _ir("orcamento")
    _voltar("voce", "ob_hora_v")


def _horas_txt(o, r):
    h = lambda x: f"{round(x, 1):g}".replace(".", ",") + " h"
    return f"{h(r['horas_trabalho'])} de trabalho ≈ {max(1, math.ceil(r['dias_no_local'] - 1e-9))} dia(s) de {h(float(o['horas']))}"


def _linha_equipe(o, r):
    if not o["assist"]:
        return ""
    quem = "Assistente" if o["assist"] == 1 else f'{o["assist"]} assistentes'
    horas = f'{round(r["horas_assistentes"], 1):g}'.replace(".", ",")
    return (f'<div class="ln"><span>{quem} à parte: {horas} h × {_brl(o.get("assist_hora"))}</span>'
            f'<span>{_brl(r["equipe_preco"])}</span></div>')


def _tela_orcamento(o):
    _topo(3)
    st.markdown('<div class="ob-ey">Vamos precificar</div><div class="ob-t">Qual serviço você quer <em>orçar?</em></div>',
                unsafe_allow_html=True)
    tipo = st.radio("Serviço", list(TIPOS), format_func=TIPOS.get, index=list(TIPOS).index(o["tipo"]),
                    horizontal=True, key="ob_tipo", label_visibility="collapsed")
    if tipo != o["tipo"]:
        o["tipo"], o["amb"], o["valor"], o["amb_horas"] = tipo, {}, None, {}
    lista = AMB_ORGANIZACAO if conta.por_ambientes(o["tipo"]) else COMODOS_MUDANCA
    st.markdown('<p class="ob-p" style="margin-top:6px">' + ("Quais ambientes? Marque a quantidade."
                if conta.por_ambientes(o["tipo"]) else "Quais cômodos entram na mudança?") + "</p>",
                unsafe_allow_html=True)
    cols = st.columns(2)
    for i, a in enumerate(lista):
        rot = a.replace("Closet / guarda-roupa", "Closet").replace("Sala / estante", "Sala")
        o["amb"][a] = cols[i % 2].number_input(f"{rot} · cerca de {conta.horas_de(o, a):g} h", 0, 9,
                                               int(o["amb"].get(a, 0)), key=f"ob_amb_{o['tipo']}_{i}")
    marcados = [a for a in lista if o["amb"].get(a)]
    if marcados:
        with st.expander("Ajustar as horas de cada ambiente"):
            st.caption("Se o seu trabalho leva mais ou menos tempo, ajuste de 1 em 1 hora.")
            o.setdefault("amb_horas", {})
            c2 = st.columns(2)
            for j, a in enumerate(marcados):
                rot = a.replace("Closet / guarda-roupa", "Closet").replace("Sala / estante", "Sala")
                h = c2[j % 2].number_input(f"{rot} (horas{' cada' if o['amb'][a] > 1 else ''})", 1, 16,
                                           int(conta.horas_de(o, a)), 1, key=f"ob_h_{o['tipo']}_{a}")
                if h == conta.horas_padrao(o["tipo"], a):
                    o["amb_horas"].pop(a, None)
                else:
                    o["amb_horas"][a] = float(h)
    o["assist"] = int(st.number_input("Quantas assistentes vão com você? (0 se for sozinha)", 0, 10, int(o["assist"]),
                                      key="ob_assist"))
    if o["assist"]:
        o["assist_hora"] = float(st.number_input("Quanto cada assistente recebe por hora? (R$) É à parte: o seu preço não diminui",
                                                 5, 500, int(o.get("assist_hora") or conta.ASSIST_HORA), 5, key="ob_assist_hora"))
    r = orcamento(o)
    if r and o.get("modo") == "meu":
        o["valor"] = None
        if o["cobra"] == "diaria":
            linha = f'Você: {r["dias_cobrados"]} dia(s) × {_brl(o["preco"])}', _brl(r["dias_cobrados"] * o["preco"])
        else:
            linha = f'Você: {r["horas_trabalho"]:g} h × '.replace(".", ",") + _brl(o["preco"]), _brl(r["horas_trabalho"] * o["preco"])
        extra = _linha_equipe(o, r)
        st.markdown(f'<div class="ob-res"><div class="l">Pelo seu preço</div><div class="v">{_brl(r["sugerido"])}</div>'
                    f'<div class="ln"><span>{_horas_txt(o, r)}</span></div>'
                    f'<div class="ln"><span>{linha[0]}</span><b>{linha[1]}</b></div>{extra}</div>', unsafe_allow_html=True)
    elif r:
        o["valor"] = None
        st.markdown(f'<div class="ob-res"><div class="l">Preço sugerido</div><div class="v">{_brl(r["sugerido"])}</div>'
                    f'<div class="ln"><span>{_horas_txt(o, r)}</span></div>'
                    f'<div class="ln"><span>{max(1, math.ceil(r["dias_no_local"]))} dia(s) · {r["pessoas"]} pessoa(s)'
                    f'</span><span>fica para você <b>{_brl(r["lucro"])}</b></span></div>{_linha_equipe(o, r)}'
                    f'<div class="ln"><span>Preço mínimo</span><span>{_brl(r["preco_minimo"])}</span></div></div>',
                    unsafe_allow_html=True)
    else:
        st.markdown('<div class="ob-dica">Marque pelo menos um ambiente para ver o preço.</div>', unsafe_allow_html=True)
    if st.button("Continuar", key="ob_orc_ok", type="primary", use_container_width=True, disabled=not r):
        _ir("cliente")
    _voltar("hora", "ob_orc_v")


def _tela_cliente(o):
    _topo(4)
    st.markdown('<div class="ob-ey">Quase lá</div><div class="ob-t">Para quem é <em>essa proposta?</em></div>',
                unsafe_allow_html=True)
    o["cliente"] = st.text_input("Nome da cliente", value="" if o["cliente"] == CLIENTE_EXEMPLO else o["cliente"],
                                 placeholder="Juliana Ferraz", key="ob_cli")
    o["tel_cliente"] = st.text_input("Telefone da cliente (opcional)", value=o["tel_cliente"],
                                     placeholder="(11) 99999-9999", key="ob_cli_tel")
    r = orcamento(o) or {}
    c1, c2 = st.columns(2)
    valor = c1.number_input("Valor da proposta (R$)", 0.0, 500000.0, float(_valor(o)), 10.0, key="ob_valor",
                            format="%.0f", help=f"Sugerido: {_brl(r.get('sugerido'))}")
    o["valor"] = valor if abs(valor - float(r.get("sugerido") or 0)) > 0.5 else None
    o["sinal_pct"] = c2.number_input("Sinal na aprovação (%)", 0, 100, int(o["sinal_pct"]), 5, key="ob_sinal")
    if st.button("Ver minha proposta", key="ob_cli_ok", type="primary", use_container_width=True):
        if not (o["cliente"] or "").strip():
            o["cliente"] = CLIENTE_EXEMPLO
        _ir("marca")
    if st.button("Ainda não tenho cliente · usar um exemplo", key="ob_cli_ex", use_container_width=True):
        o["cliente"] = CLIENTE_EXEMPLO
        _ir("marca")
    _voltar("orcamento", "ob_cli_v")


def _previa(o):
    cor = CORES.get(o["cor"], "#2F7D57")
    empresa = (o["empresa"] or o["nome"] or "Seu negócio").strip()
    zap = f'<div style="margin-top:6px">📱 {o["whatsapp"]}</div>' if o["whatsapp"] else ""
    sinal = _valor(o) * o["sinal_pct"] / 100
    st.markdown(f'<div class="ob-pdf"><div class="c" style="background:{cor}">{empresa}</div><div class="b">'
                f'Proposta de Serviço para <b style="color:#0D1B2A">{o["cliente"]}</b><br>{descricao(o)}'
                f'<div class="tot" style="background:{cor}14;color:{cor}"><span>Investimento</span>'
                f'<span>{_brl(_valor(o))}</span></div><div style="margin-top:6px">Sinal de {o["sinal_pct"]}% '
                f'({_brl(sinal)}) na aprovação</div>{zap}</div></div>', unsafe_allow_html=True)


def _previa_png(o):
    """A proposta de verdade em imagem (gerada de novo só quando algo muda)."""
    chave = json.dumps([o.get(k) for k in ("cor", "whatsapp", "cliente", "empresa", "nome", "tipo", "amb", "assist",
                                           "valor", "sinal_pct", "renda", "dias", "horas", "formal")], default=str)
    guardada = st.session_state.get("_ob_previa")
    if guardada and guardada[0] == chave:
        return guardada[1]
    try:
        png = conta.previa_png(o)
    except Exception as e:
        print(f"[onboarding] prévia: {e}", flush=True)
        png = None
    st.session_state["_ob_previa"] = (chave, png)
    return png


def _tela_marca(o):
    _topo(5)
    st.markdown('<div class="ob-ey">Com a sua cara</div><div class="ob-t">Escolha a <em>sua cor</em></div>',
                unsafe_allow_html=True)
    # as opções do rádio viram bolinhas na cor (o nome fica só para leitores de tela)
    bolas = "".join(
        f'.st-key-ob_cor [role="radiogroup"] > div:nth-child({i}) label > div > div:first-child {{ background:{c} !important; }}'
        for i, c in enumerate(CORES.values(), 1))
    st.markdown('<style>.st-key-ob_cor [role="radiogroup"] { gap:12px !important; flex-wrap:wrap; margin:6px 0 4px; }'
                '.st-key-ob_cor [role="radiogroup"] label > div > div:first-child { width:36px !important; '
                'height:36px !important; border:none !important; border-radius:50% !important; margin:0 !important; '
                'cursor:pointer; box-shadow:0 0 0 1px rgba(13,27,42,.12); }'
                '.st-key-ob_cor [role="radiogroup"] label > div > div:first-child > div { display:none !important; }'
                '.st-key-ob_cor [role="radiogroup"] > div[data-selected="true"] label > div > div:first-child '
                '{ box-shadow:0 0 0 3px #FFFFFF, 0 0 0 5px #C9A84C !important; }'
                '.st-key-ob_cor [data-testid="stMarkdownContainer"] { position:absolute; width:1px; height:1px; '
                'overflow:hidden; clip:rect(0 0 0 0); }' + bolas + '</style>', unsafe_allow_html=True)
    o["cor"] = st.radio("Cor da proposta", list(CORES), index=list(CORES).index(o["cor"]), horizontal=True,
                        key="ob_cor", label_visibility="collapsed")
    o["whatsapp"] = st.text_input("Seu WhatsApp · sai na proposta para a cliente responder", value=o["whatsapp"],
                                  placeholder="(11) 98765-4321", key="ob_zap")
    png = _previa_png(o)
    if png:
        st.image(png, use_container_width=True)
        st.markdown('<p class="ob-pequeno">É assim que a sua cliente vai receber. Troque a cor e veja na hora.</p>',
                    unsafe_allow_html=True)
    else:
        _previa(o)
    o["ok_whats"] = st.checkbox("Quero receber dicas e ajuda do Planner pelo WhatsApp (pode sair quando quiser)",
                                value=o["ok_whats"], key="ob_ok_zap")
    if st.button("Gostei, quero baixar", key="ob_marca_ok", type="primary", use_container_width=True):
        salvar_rascunho(o)
        st.query_params["onb"] = o["token"]
        _evento("onboarding_proposta_pronta")
        _ir("conta")
    _voltar("cliente", "ob_marca_v")


def _tela_conta(o):
    _topo(6)
    st.markdown('<div class="ob-ey">Sua proposta está pronta 🎉</div>'
                '<div class="ob-t">Crie sua conta grátis para <em>baixar e guardar</em></div>'
                '<p class="ob-p">Guardamos sua hora, a cliente, a proposta e a sua marca. Você usa no computador e no '
                'celular.</p>', unsafe_allow_html=True)
    if not o.get("token"):
        salvar_rascunho(o)
    try:
        from utils.google_auth_component import google_login_button
        google_login_button(rascunho=o["token"])
    except Exception as e:
        print(f"[onboarding] google: {e}", flush=True)
    st.markdown('<div class="ob-pequeno" style="margin:6px 0">ou com e-mail</div>', unsafe_allow_html=True)
    with st.form("ob_conta"):
        email = st.text_input("E-mail", value=o.get("email") or "")
        senha = st.text_input("Senha (mínimo 6 caracteres)", type="password")
        aceito = st.checkbox("Li e aceito os Termos de Uso e a Política de Privacidade")
        st.markdown('<div class="ob-pequeno"><a href="?show_termos=true" target="_blank">Termos de Uso</a> · '
                    '<a href="?show_politica=true" target="_blank">Política de Privacidade</a></div>',
                    unsafe_allow_html=True)
        enviar = st.form_submit_button("Criar conta e baixar o PDF", type="primary", use_container_width=True)
    if enviar:
        if not email or "@" not in email or len(senha or "") < 6:
            st.error("Confira o e-mail e use uma senha com pelo menos 6 caracteres.")
        elif not aceito:
            st.error("Para criar a conta, marque que leu e aceita os termos.")
        else:
            from utils.firebase_auth import firebase_auth
            with st.spinner("Criando sua conta..."):
                r = firebase_auth.register(email.strip(), senha, (o["nome"] or "").strip() or email.split("@")[0])
            if r.get("success"):
                st.session_state["_ob_token"] = o["token"]
                st.session_state.show_welcome = True
                st.rerun()
            else:
                st.error(f"Não foi possível criar a conta: {r.get('error')}")
    st.markdown('<div class="ob-pequeno">' + ("A conta e a sua primeira proposta são grátis" if plano_gratis.ligado_no_site()
                else "7 dias grátis com tudo liberado · sem cartão") + '</div>', unsafe_allow_html=True)
    _voltar("marca", "ob_conta_v")


def _evento(nome):
    try:
        from utils.rastreamento import evento
        evento(nome, nome, meta_custom=True)
    except Exception:
        pass


def mostrar():
    """Tela do onboarding antes da conta (chamar no bloco sem login, com st.stop() depois)."""
    o = estado()
    telas = {"inicio": _tela_inicio, "voce": _tela_voce, "hora": _tela_hora, "orcamento": _tela_orcamento,
             "cliente": _tela_cliente, "marca": _tela_marca, "conta": _tela_conta}
    telas.get(o["passo"], _tela_inicio)(o)


# ---------------------------------------------------------------- depois da conta

def concluir(db):
    """Grava o rascunho na conta recém-criada. Devolve o resumo (ou None se não havia rascunho)."""
    tok = token_pendente()
    if not tok:
        return None
    o = st.session_state.get(CHAVE) if st.session_state.get(CHAVE, {}).get("token") == tok else None
    o = o or carregar_rascunho(tok)
    for k in ("_ob_token", "_ob_token_google"):
        st.session_state.pop(k, None)
    try:
        if "onb" in st.query_params:
            del st.query_params["onb"]
    except Exception:
        pass
    if not o:
        return None
    uid = getattr(db, "usuario_id", None)
    _marcar_usado(tok, uid)
    try:
        if not db.get_propostas().empty:   # conta antiga: não mistura o rascunho com os dados dela
            return None
    except Exception:
        pass
    from utils import checkout_teste
    resumo = conta.gravar(db, o, "web_onboarding_v2", cartao=plano_gratis.ligado_no_site() and checkout_teste.disponivel())
    if resumo is None:
        return None
    st.session_state.pop("_onb", None)   # o onboarding_web relê as respostas gravadas
    st.session_state["_ob_resumo"] = resumo
    st.session_state.pop(CHAVE, None)
    _evento("onboarding_concluido")
    return resumo


PARABENS_CSS = """<style>
.pb-ic { text-align:center; font-size:2.4rem; line-height:1; margin:4px 0 2px; }
.pb-ey { text-align:center; font-size:.74rem; letter-spacing:.14em; font-weight:700; color:#2F6B4F; text-transform:uppercase; }
.pb-t { text-align:center; font-family:'Cormorant Garamond',Georgia,serif; font-size:2.1rem; line-height:1.08; color:#0D1B2A;
        font-weight:600; margin:4px 0 4px; text-wrap:balance; }
.pb-t em { color:#80631A; }
.pb-sub { text-align:center; color:#5F6B7A; font-size:.95rem; margin:0 0 10px; }
.pb-sec { font-size:.74rem; letter-spacing:.12em; font-weight:700; color:#80631A; text-transform:uppercase; margin:18px 0 4px; }
.pb-passo { display:flex; gap:10px; padding:8px 0; border-bottom:1px solid #EEE9DF; font-size:.92rem; color:#33404F; }
.pb-passo i { font-style:normal; flex:0 0 26px; height:26px; border-radius:50%; background:#F3EEDF; color:#80631A;
              display:flex; align-items:center; justify-content:center; font-weight:700; font-size:.85rem; }
.pb-passo b, .ob-lista strong { color:#0D1B2A; }
.st-key-pb_zap a, .st-key-pb_zap a * { background:#25D366 !important; color:#fff !important; border:none !important;
  font-weight:700 !important; }
.st-key-pb_zap a { min-height:48px !important; border-radius:12px !important; }
</style>"""


def _miniatura(r):
    cor = r.get("cor_hex") or CORES.get(r.get("cor"), "#2F7D57")
    empresa = (r.get("empresa") or r.get("nome") or "Seu negócio").strip()
    num = f" nº {r['numero']}" if r.get("numero") else ""
    sinal = (f'<div style="margin-top:6px">Sinal de {r.get("sinal_pct")}% ({_brl(r.get("sinal"))}) na aprovação</div>'
             if r.get("sinal") else "")
    return (f'<div class="ob-pdf"><div class="c" style="background:{cor}">{esc(empresa)}</div><div class="b">'
            f'<b style="color:#0D1B2A">Proposta de Serviço{num}</b> para {esc(r.get("cliente") or "")}<br>'
            f'{esc(r.get("descricao") or "")}<div class="tot" style="background:{cor}14;color:{cor}"><span>Investimento</span>'
            f'<span>{_brl(r.get("valor"))}</span></div>{sinal}</div></div>')


def _imagem_proposta(r):
    """1ª página do PDF de verdade em PNG (gerada uma vez por sessão); None se não der."""
    if not r.get("proposta_id"):
        return None
    if "png" not in r:
        r["png"] = None
        try:
            from utils.propostas_helper import gerar_pdf_cliente_proposta
            from utils.pdf_imagem import primeira_pagina_png
            from utils.somente_leitura import liberar_pdf
            with liberar_pdf():   # é a primeira proposta dela: sempre pode ver
                ok, _msg, arq = gerar_pdf_cliente_proposta(st.session_state.db, r["proposta_id"], tipo_documento="proposta")
            if ok and arq:
                r["png"] = primeira_pagina_png(arq)
        except Exception as e:
            print(f"[onboarding] imagem da proposta: {e}", flush=True)
    return r["png"]


def esc(t):
    from utils.visual import esc as _e
    return _e(str(t or ""))


def mostrar_pronto():
    """Tela final, já com a conta: parabéns, a proposta na cor dela, enviar (WhatsApp e PDF), o que ficou salvo e o
    que vem agora. True se mostrou."""
    r = st.session_state.get("_ob_resumo")
    if not r:
        return False
    from datetime import timedelta
    from utils.visual import hoje
    st.markdown(CARTAO + CSS + PARABENS_CSS, unsafe_allow_html=True)
    nome = (r.get("nome") or "").split(" ")[0] or "organizer"
    st.markdown(f'<div class="pb-ic" style="text-align:center">🎉</div><div class="pb-ey">Parabéns, {esc(nome)}!</div>'
                '<div class="pb-t">Sua primeira proposta <em>foi criada</em></div>'
                '<p class="pb-sub">Em poucos minutos você calculou o seu preço e montou uma proposta profissional.</p>',
                unsafe_allow_html=True)
    png = _imagem_proposta(r)
    if png:
        st.image(png, use_container_width=True)
    else:
        st.markdown(_miniatura(r), unsafe_allow_html=True)

    exemplo = (r.get("cliente") or "") == CLIENTE_EXEMPLO
    tel = "".join(ch for ch in (r.get("tel_cliente") or "") if ch.isdigit())
    if r.get("proposta_id"):
        from utils.ui import baixar_pdf
        from utils.propostas_helper import gerar_pdf_cliente_proposta
        import os

        def _gerar():
            try:
                ok, msg, arq = gerar_pdf_cliente_proposta(st.session_state.db, r["proposta_id"], tipo_documento="proposta")
            except Exception as e:
                return None, None, str(e)
            return (arq, os.path.basename(arq), None) if ok and arq else (None, None, msg)
        if tel and not exemplo:
            if not tel.startswith("55"):
                tel = "55" + tel
            from utils.nova_proposta import mensagem_whatsapp
            msg = urllib.parse.quote(mensagem_whatsapp(r.get("cliente"), r.get("tipo") or "organização", r.get("valor")))
            primeiro = str(r.get("cliente") or "").split(" ")[0]
            st.markdown(f'<div class="pb-sec">Envie para a {esc(primeiro)}</div>', unsafe_allow_html=True)
            with st.container(key="pb_zap"):
                st.link_button("1. Mandar mensagem no WhatsApp", f"https://wa.me/{tel}?text={msg}", type="primary",
                               use_container_width=True)
            baixar_pdf("2. Baixar o PDF e anexar na conversa", f"ob_pdf_{r['proposta_id']}", _gerar, livre=True)
        else:
            baixar_pdf("Baixar a proposta em PDF", f"ob_pdf_{r['proposta_id']}", _gerar, livre=True)

    feito = []
    if r.get("hora"):
        feito.append(f"Sua hora: <strong>{_brl(r['hora'])}</strong>, guardada em Precificação")
    feito.append(f"<strong>{esc(r.get('cliente'))}</strong> em Clientes")
    if r.get("proposta_id"):
        feito.append(f"Proposta de <strong>{_brl(r.get('valor'))}</strong> em Propostas, em aberto")
    feito.append(f"Sua marca na cor <strong>{esc(str(r.get('cor') or '').lower())}</strong>"
                 + (" e o seu WhatsApp na proposta" if r.get("whatsapp") else ""))
    st.markdown('<div class="pb-sec">Já ficou pronto</div><div class="ob-lista">'
                + "".join(f"<div><b>✓</b>{x}</div>" for x in feito) + "</div>", unsafe_allow_html=True)

    ate = (hoje() + timedelta(days=7)).strftime("%d/%m")
    passos = [
        "Quando a cliente aprovar, toque em <b>Aprovada</b>: " + (f"o sinal de <b>{_brl(r.get('sinal'))}</b>"
                                                                  if r.get("sinal") else "o sinal")
        + " entra sozinho no Financeiro.",
        "Marque a visita ou o dia do serviço na <b>Agenda</b>.",
        "Coloque o seu <b>logo</b> em Perfil: ele sai em todas as propostas.",
    ]
    st.markdown('<div class="pb-sec">Próximos passos</div>'
                + "".join(f'<div class="pb-passo"><i>{i}</i><span>{t}</span></div>' for i, t in enumerate(passos, 1))
                + ('<p class="ob-pequeno" style="margin-top:10px">Esta proposta é sua, de graça. Para usar todo o Planner, '
                   'comece os <b>7 dias grátis</b> na próxima tela.</p>' if r.get("plano_gratis") else
                   f'<p class="ob-pequeno" style="margin-top:10px">Seu teste grátis vai até <b>{ate}</b>, com tudo '
                   'liberado e sem cartão.</p>'), unsafe_allow_html=True)
    if st.button("Continuar" if r.get("plano_gratis") else "Ir para o meu Início", key="ob_fim", type="primary",
                 use_container_width=True):
        st.session_state.pop("_ob_resumo", None)
        st.session_state.current_page = "Plano" if r.get("plano_gratis") else "Dashboard"
        st.rerun()
    return True
