"""
Onboarding do site antes da conta: "Seu primeiro orçamento em 3 minutos".

Uma informação por tela, sem rolar para preencher, na mesma ordem do app (ordem_de). A visitante monta tudo sem cadastro
(nome, negócio, preço, serviço, cliente, cor e WhatsApp), vê a proposta pronta e só então cria a conta. Nada vai para o banco antes disso,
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
from utils import onboarding_conta as conta, checkout_teste, plano_gratis

CHAVE = "_ob"
RENDAS = [3000, 4000, 5000, 6000, 8000, 10000]   # valores prontos da renda do mês (as do app)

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
:where([data-testid="stMain"]) .stButton > button[kind="primary"], :where([data-testid="stMain"]) .stButton > button[data-testid="stBaseButton-primary"],
:where([data-testid="stMain"]) .stButton > button[kind="primary"] *, :where([data-testid="stMain"]) .stButton > button[data-testid="stBaseButton-primary"] * {
  background:#0D1B2A !important; color:#FFFFFF !important; border:none !important; font-weight:600 !important; }
:where([data-testid="stMain"]) .st-key-ob_comecar .stButton > button, :where([data-testid="stMain"]) .st-key-ob_comecar .stButton > button * { background:#C9A84C !important;
  color:#0D1B2A !important; }
:where([data-testid="stMain"]) .stButton > button[kind="primary"] { min-height:46px !important; border-radius:12px !important; }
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
                   "criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP, usado_em TIMESTAMP, usuario_id TEXT, origem TEXT)"))
    if not c.execute(text("SELECT 1 FROM information_schema.columns WHERE table_name = 'onboarding_rascunhos' "
                          "AND column_name = 'origem' AND table_schema = current_schema()")).first():
        c.execute(text("ALTER TABLE onboarding_rascunhos ADD COLUMN IF NOT EXISTS origem TEXT"))   # tabela de antes de 04/12/2026


def _origem_para_guardar():
    """De onde a pessoa veio (UTMs, tema e código de afiliada), em JSON; None se a sessão não sabe."""
    from utils.rastreamento import CAMPOS_ORIGEM, origem_da_visita
    origem = origem_da_visita()
    origem.setdefault("ref", st.session_state.get("_ref_afiliada"))
    origem = {k: str(origem[k])[:60] for k in CAMPOS_ORIGEM if origem.get(k)}
    return json.dumps(origem, ensure_ascii=False) if origem else None


def recuperar_origem(tok):
    """Devolve à sessão a origem guardada com o rascunho (o login do Google volta numa sessão nova, sem as UTMs).
    Chamar antes do cadastro: depois de `concluir` o rascunho já está usado. Não troca a origem que a sessão tiver."""
    if not tok or st.session_state.get("_origem_visita"):
        return
    try:
        with _engine().begin() as c:
            _tabela(c)
            r = c.execute(text("SELECT origem FROM onboarding_rascunhos WHERE token = :t AND usado_em IS NULL"), {"t": tok}).first()
        if r and r[0]:
            st.session_state["_origem_visita"] = json.loads(r[0])
    except Exception as e:   # medição não pode atrapalhar o login
        print(f"[onboarding] origem: {e}", flush=True)


def salvar_rascunho(o):
    tok = o.get("token") or secrets.token_urlsafe(16)
    o["token"] = tok
    dados = json.dumps({k: v for k, v in o.items() if k != "token"}, ensure_ascii=False)
    try:
        with _engine().begin() as c:
            _tabela(c)
            # a origem fica fora de `dados` (não vai para a proposta nem para o perfil) e a primeira vale
            c.execute(text("INSERT INTO onboarding_rascunhos (token, dados, origem) VALUES (:t, :d, :o) ON CONFLICT (token) "
                           "DO UPDATE SET dados = :d, origem = COALESCE(onboarding_rascunhos.origem, :o)"),
                      {"t": tok, "d": dados, "o": _origem_para_guardar()})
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
@media (max-width:640px) and (max-height:720px) { .bv-tela { aspect-ratio:auto; height:33vh; } .bv-bem { margin-top:14px; } }
</style>
<div class="bv-cel" role="img" aria-label="Telas reais do app Planner Organiza: preço de um projeto, propostas e o Início">
<div class="bv-notch"></div><div class="bv-tela">
<img class="r1" src="app/static/telas/app_precificacao.webp" alt="">
<img class="r2" src="app/static/telas/app_propostas.webp" alt="">
<img class="r3" src="app/static/telas/app_inicio.webp" alt="">
</div></div>"""


def _tela_inicio(o):
    """Boas-vindas (como a do app): celular mostrando o Planner, bordão, Continuar e "Já tem conta? Entrar"."""
    if plano_gratis.ligado_no_site():
        checkout_teste.conferir_uma_vez()
    st.markdown(_um_estilo(CARTAO, CSS), unsafe_allow_html=True)
    st.markdown(CELULAR, unsafe_allow_html=True)
    st.markdown(f'<div class="bv-bem">Bem-vinda ao Planner Organiza</div><div class="bv-bordao">{BORDAO_SITE}</div>'
                '<div class="bv-prova">Preço, proposta e clientes num lugar só · <b>'
                + ("comece grátis" if plano_gratis.ligado_no_site() else "7 dias grátis, sem cartão") + '</b></div>',
                unsafe_allow_html=True)
    with st.container(key="bv_continuar"):
        if st.button("Continuar", key="ob_comecar", type="primary", use_container_width=True):
            _evento("onboarding_inicio")
            _ir("nome")
    with st.container(key="bv_entrar"):
        if st.button("Já tem conta? **Entrar**", key="ob_ja_tenho", type="tertiary"):
            st.session_state.login_page = "login"
            st.rerun()


# ---------------------------------------------------------------- telas, uma informação por vez

ESTILO_TELAS = """<style>
.ob-balao { background:#fff; border:1px solid #ECE6D6; border-radius:16px 16px 16px 4px; padding:12px 14px; font-size:.95rem;
            color:#0D1B2A; margin:10px 0 22px; }
.ob-t { font-size:2.1rem; margin-bottom:14px; text-wrap:balance; }
.ob-sub { text-align:center; color:#5F6B7A; font-size:.95rem; margin:0 0 20px; }
.ob-p { margin-bottom:20px; }
.ob-res { margin-bottom:18px; }
.ob-res .v, [class*="st-key-ob_sel"] input { font-variant-numeric:lining-nums; }
.ob-lin { height:6px; background:#ECE6D6; border-radius:3px; }
.ob-lin i { display:block; height:100%; background:#C9A84C; border-radius:3px; }
.st-key-ob_topo { align-items:center; margin-bottom:10px; }
.st-key-ob_topo > div:last-child { flex:1 1 auto !important; }
.st-key-ob_topo .stButton > button { width:44px; min-height:44px !important; border-radius:50% !important; border:1px solid #E6E1D6 !important;
            background:#fff !important; padding:0 !important; }
/* um valor por tela: número grande com − e + */
[class*="st-key-ob_sel"] [data-testid="stNumberInputContainer"] { min-height:68px; border-radius:16px; background:#fff; align-items:center;
            border:1.5px solid #E6E1D6; }
[class*="st-key-ob_sel"] input { text-align:center; font-family:'Cormorant Garamond',Georgia,serif !important; font-size:2.2rem !important;
            font-weight:600; color:#0D1B2A !important; background:#fff !important; padding:4px !important; }
[class*="st-key-ob_sel"] [data-testid="stNumberInputContainer"] button { width:56px; height:66px; background:#F6F0DF; color:#0D1B2A; flex:0 0 56px; }
[class*="st-key-ob_sel"] [data-testid="stNumberInputContainer"] > div:has(> button) { display:contents; }
[class*="st-key-ob_sel"] [data-testid="stNumberInputStepDown"] { order:-2; border-radius:14px 0 0 14px !important; }
[class*="st-key-ob_sel"] [data-testid="stNumberInputContainer"]::before { order:-1; }
[class*="st-key-ob_sel"] [data-testid="InputInstructions"], [class*="st-key-ob_txt"] [data-testid="InputInstructions"] { display:none; }
[class*="st-key-ob_txt"] [data-testid="stForm"] { border:none !important; padding:0 !important; }
[class*="st-key-ob_txt"] input { font-size:1.2rem !important; padding:14px 16px !important; }
[class*="st-key-ob_txt"] [data-testid="stTextInputRootElement"] { min-height:56px; height:auto; border-radius:16px; }
/* escolhas que avançam no toque */
[class*="st-key-ob_op"] .stButton > button { min-height:60px !important; border-radius:16px !important; border:1.5px solid #E6E1D6 !important;
            background:#fff !important; }
[class*="st-key-ob_op"] .stButton > button p { font-size:1.05rem !important; color:#0D1B2A !important; }
[class*="st-key-ob_op"] .stButton > button:hover { border-color:#C9A84C !important; }
[class*="st-key-ob_op_sim"] .stButton > button { background:#0D1B2A !important; border-color:#0D1B2A !important; }
[class*="st-key-ob_op_sim"] .stButton > button *, [class*="st-key-ob_op_sim"] .stButton > button p { color:#E4CB7E !important; }
/* valores prontos */
[class*="st-key-ob_rap"] { display:grid !important; grid-template-columns:repeat(3,1fr); gap:8px !important; margin-bottom:14px; }
[class*="st-key-ob_rap"] > div { width:100% !important; }
[class*="st-key-ob_rap"] .stButton > button { min-height:46px !important; border-radius:999px !important; border:1.5px solid #E6E1D6 !important;
            background:#fff !important; width:100%; }
[class*="st-key-ob_rap"] .stButton > button p { font-size:.95rem !important; color:#0D1B2A !important; }
[class*="st-key-ob_rap"] [class*="st-key-ob_rs"] .stButton > button { background:#0D1B2A !important; border-color:#0D1B2A !important; }
[class*="st-key-ob_rap"] [class*="st-key-ob_rs"] .stButton > button p { color:#E4CB7E !important; }
/* ambientes em duas colunas, também no celular */
.st-key-ob_ambs { display:grid !important; grid-template-columns:1fr 1fr; gap:8px !important; }
.st-key-ob_ambs > div { width:100% !important; min-width:0 !important; }
.st-key-ob_ambs .stButton > button { min-height:76px !important; border-radius:16px !important; border:1.5px solid #E6E1D6 !important;
            background:#fff !important; width:100%; }
[class*="st-key-ob_marc"] { background:#0D1B2A; border-radius:16px; min-height:76px; padding:8px 6px; gap:2px !important; justify-content:center; }
[class*="st-key-ob_marc"] [data-testid="stMarkdownContainer"] { margin-bottom:0 !important; }
[class*="st-key-ob_marc"] .ob-an { color:#E4CB7E; font-weight:700; font-size:.9rem; text-align:center; line-height:1.1; }
[class*="st-key-ob_marc"] .ob-aq { color:#fff; font-weight:700; font-size:1.1rem; text-align:center; min-width:22px; }
[class*="st-key-ob_marc"] .stButton > button { min-height:40px !important; width:40px; border-radius:50% !important; padding:0 !important;
            background:#F6F0DF !important; border:none !important; }
/* horas de cada ambiente: nome e − / + na mesma linha */
[class*="st-key-ob_lh"] { border-bottom:1px solid #EEE9DF; padding:3px 0; flex-wrap:nowrap !important; }
[class*="st-key-ob_lh"] > div:first-child { flex:1 1 auto !important; }
[class*="st-key-ob_lh"] .stNumberInput input { text-align:center; font-weight:700; background:#fff !important; color:#0D1B2A !important; }
[class*="st-key-ob_lh"] [data-testid="stNumberInputContainer"] { background:#fff; border:1.5px solid #E6E1D6; border-radius:12px; height:44px; }
[class*="st-key-ob_lh"] [data-testid="stNumberInputContainer"] > div:has(> button) { display:contents; }
[class*="st-key-ob_lh"] [data-testid="stNumberInputContainer"] button { width:44px; height:42px; background:#F6F0DF; color:#0D1B2A; flex:0 0 44px; }
[class*="st-key-ob_lh"] [data-testid="stNumberInputStepDown"] { order:-1; border-radius:10px 0 0 10px !important; }
[class*="st-key-ob_lh"] [data-testid="stMarkdownContainer"] { margin-bottom:0 !important; }
.ob-lh { font-size:1rem; color:#0D1B2A; }
.ob-zap { background:#fff; border:1px solid #ECE6D6; border-radius:16px; padding:14px; text-align:center; color:#5F6B7A; font-size:.9rem; margin:6px 0; }
.ob-zap b { display:block; border-radius:12px; padding:11px; margin:8px 0; font-size:.98rem; }
.ob-festa { text-align:center; } .ob-festa .i { font-size:2.4rem; line-height:1.1; }
.ob-festa .ob-ey { color:#2F6B4F; }
/* a folha da proposta inteira cabe na tela */
.st-key-ob_folha img { max-height:52vh; width:auto !important; max-width:100%; margin:0 auto; display:block; border:1px solid #E6E1D6;
            border-radius:10px; box-shadow:0 8px 22px rgba(13,27,42,.12); }
.st-key-ob_folha [data-testid="stElementContainer"], .st-key-ob_folha [data-testid="stFullScreenFrame"], .st-key-ob_folha [data-testid="stFullScreenFrame"] > div,
.st-key-ob_folha [data-testid="stImageContainer"], .st-key-ob_folha [data-testid="stImage"] { width:100% !important; text-align:center; }
.st-key-ob_folha [data-testid="stElementToolbar"] { display:none !important; }
.st-key-ob_folha { margin-bottom:10px; }
.ob-termos { margin:0 0 16px; }
@media (max-height:700px) { .st-key-ob_folha img { max-height:44vh; }
  .ob-p { font-size:.9rem; line-height:1.4; margin-bottom:10px; } .ob-termos { margin-bottom:6px; }
  .st-key-ob_ambs .stButton > button, [class*="st-key-ob_marc"] { min-height:68px !important; padding-top:4px; padding-bottom:4px; }
  [class*="st-key-ob_marc"] .stButton > button { min-height:38px !important; } }
@media (max-width:480px) { .main .block-container, [data-testid="stMainBlockContainer"] { padding-top:1rem !important; } }
.stFormSubmitButton > button, .stButton > button[kind="primary"] { min-height:52px !important; border-radius:14px !important; }
.stFormSubmitButton > button p, .stButton > button[kind="primary"] p { font-size:1rem !important; }
@media (max-width:640px) { .ob-t { font-size:1.9rem; } }
</style>"""

def _um_estilo(*blocos):
    """Um bloco só: com vários <style> seguidos o Markdown mostra parte do estilo como texto."""
    return "<style>" + "".join(x.replace("<style>", "").replace("</style>", "") for x in blocos) + "</style>"


ESTILO = _um_estilo(CARTAO, CSS, ESTILO_TELAS)


def ordem_de(o):
    """Uma informação por tela (decisão da dona, 02/12/2026), na mesma ordem do app (ordemDe em OnboardingScreen.tsx)."""
    meu = o.get("modo") == "meu"
    tem_cliente = bool((o.get("cliente") or "").strip()) and o["cliente"] != CLIENTE_EXEMPLO
    return (["inicio", "nome", "negocio", "modo"] + (["cobra", "preco"] if meu else ["renda", "dias"]) + ["horas", "formal"]
            + ([] if meu else ["suahora"]) + ["tipo", "ambientes", "tempo", "assist"] + (["assisthora"] if o.get("assist") else [])
            + ["valor", "sinal", "cliente"] + (["telcliente"] if tem_cliente else []) + ["cor", "whatsapp", "festa", "conta"])


def _seguir(o, muda=0):
    ordem = ordem_de(o)
    i = ordem.index(o["passo"]) if o["passo"] in ordem else 0
    _ir(ordem[max(0, min(len(ordem) - 1, i + (muda or 1)))])


def _topo(o):
    """Voltar e a barra de progresso (sem número: a quantidade de telas muda conforme as respostas)."""
    st.markdown(ESTILO, unsafe_allow_html=True)
    ordem = ordem_de(o)
    feito = min(1.0, ordem.index(o["passo"]) / ordem.index("whatsapp")) if o["passo"] in ordem else 0
    with st.container(key="ob_topo", horizontal=True):
        if st.button("", icon=":material/chevron_left:", key=f"ob_v_{o['passo']}", help="Voltar"):
            _seguir(o, -1)
        st.markdown(f'<div class="ob-lin"><i style="width:{feito * 100:.0f}%"></i></div>', unsafe_allow_html=True)


def _titulo(etapa, a, b):
    st.markdown(f'<div class="ob-ey">{esc(etapa)}</div><div class="ob-t">{esc(a)} <em>{esc(b)}</em></div>', unsafe_allow_html=True)


def _balao(t):
    st.markdown(f'<div class="ob-balao">{t}</div>', unsafe_allow_html=True)


def _continuar(o, texto="Continuar", desligado=False):
    if st.button(texto, key=f"ob_ok_{o['passo']}", type="primary", use_container_width=True, disabled=desligado):
        _seguir(o)


def _seletor(o, campo, lo, hi, passo, rotulo, sub="", prefixo="", rapidos=None, inteiro=True):
    """Um número grande com − / + (dá para digitar também); rapidos: valores prontos num toque. Muda o campo do rascunho."""
    chave = f"ob_sel_{campo}_{o['cobra']}" if campo == "preco" else f"ob_sel_{campo}"
    if chave not in st.session_state:
        st.session_state[chave] = int(min(max(float(o[campo] or 0), lo), hi))
    if prefixo:
        st.markdown(f'<style>.st-key-{chave} [data-testid="stNumberInputContainer"]::before {{ content:"{prefixo}"; padding-left:16px; '
                    'color:#5F6B7A; font-size:1.1rem; }</style>', unsafe_allow_html=True)

    def _rapido(x):
        st.session_state[chave] = int(x)
    v = st.number_input(rotulo, int(lo), int(hi), step=int(passo), key=chave, label_visibility="collapsed")
    if sub:
        st.markdown(f'<div class="ob-sub">{esc(sub)}</div>', unsafe_allow_html=True)
    if rapidos:
        # botões, e não st.pills: a escolha antiga da pílula voltava por cima de quem tocava rápido no +
        with st.container(key=f"ob_rap_{campo}"):
            for x in rapidos:
                st.button(_brl(x), key=f"ob_r{'s' if x == v else 'n'}_{campo}_{x}", use_container_width=True, on_click=_rapido, args=(x,))
    if float(v) != float(o[campo] or 0):
        o[campo] = int(v) if inteiro else float(v)
        o["valor"] = None   # o preço da proposta volta a ser o sugerido
    return o[campo]


def _opcoes(o, atual, itens, escolher):
    """Botões que já avançam no toque. itens: [(valor, texto, ícone)]."""
    for i, (v, t, ic) in enumerate(itens):
        with st.container(key=f"ob_op_{'sim' if v == atual else 'nao'}_{o['passo']}_{i}"):
            if st.button(t, key=f"ob_esc_{o['passo']}_{i}", icon=ic, use_container_width=True):
                escolher(v)
                _seguir(o)


def _texto(o, campo, rotulo, exemplo, botao="Continuar", valor=None):
    """Campo de texto num formulário: Enter também avança. Devolve o texto quando ela continua; senão None."""
    with st.container(key=f"ob_txt_{campo}"):
        with st.form(f"ob_f_{campo}", border=False):
            t = st.text_input(rotulo, value=o[campo] if valor is None else valor, placeholder=exemplo, label_visibility="collapsed")
            espaco = st.container()
            ok = st.form_submit_button(botao, type="primary", use_container_width=True)
    return ((t or "").strip() if ok else None), espaco


def _fone(t):
    """(11) 98765-4321, aceitando com ou sem o 55."""
    d = "".join(c for c in t if c.isdigit())
    if len(d) in (12, 13) and d.startswith("55"):
        d = d[2:]
    return f"({d[:2]}) {d[2:-4]}-{d[-4:]}" if len(d) in (10, 11) else None


def _t_nome(o):
    _titulo("Prazer!", "Como quer ser", "chamada?")
    t, esp = _texto(o, "nome", "Seu nome", "Ana")
    esp.markdown('<div class="ob-balao">Em 3 minutos a sua primeira proposta fica pronta, com o preço calculado.</div>', unsafe_allow_html=True)
    if t == "":
        esp.error("Escreva como quer ser chamada para continuar.")   # dentro do formulário, logo acima do botão
    elif t:
        o["nome"] = t[:80]
        _seguir(o)


def _t_negocio(o):
    _titulo("Seu negócio", "Qual é o nome do", "seu negócio?")
    t, esp = _texto(o, "empresa", "Nome do seu negócio", "Ana Ribeiro Organização")
    esp.markdown('<div class="ob-balao">Ele sai no topo da sua proposta. Se pular, sai o seu nome.</div>', unsafe_allow_html=True)
    if t is not None:
        o["empresa"] = t[:120]
        _seguir(o)
    if st.button("Ainda não tenho um nome · **Pular**", key="ob_pular", type="tertiary", use_container_width=True):
        o["empresa"] = ""
        _seguir(o)


def _t_modo(o):
    _titulo("Quanto vale o seu trabalho", "Você já tem o", "seu preço?")

    def escolher(v):
        if v != o["modo"]:
            o["modo"], o["valor"] = v, None
    _opcoes(o, o["modo"], [("calcular", "**Quero calcular** · o app mostra quanto cobrar", ":material/calculate:"),
                           ("meu", "**Já tenho o meu preço** · uso o valor que já cobro", ":material/sell:")], escolher)


def _t_cobra(o):
    _titulo("Seu preço", "Como você", "cobra?")

    def escolher(v):
        if v != o["cobra"] or not o["preco"]:
            o["cobra"], o["preco"], o["valor"] = v, conta.PRECOS_RAPIDOS[v][2], None
    _opcoes(o, o["cobra"], [(v, t, None) for v, t in conta.COBRA.items()], escolher)


def _t_preco(o):
    _titulo("Seu preço", "Quanto você cobra", "por hora?" if o["cobra"] == "hora" else "por diária?")
    o["preco"] = o["preco"] or conta.PRECOS_RAPIDOS[o["cobra"]][2]
    lo, hi, passo = conta.PRECO_LIMITES[o["cobra"]]
    _seletor(o, "preco", lo, hi, passo, "Seu preço", prefixo="R$", rapidos=conta.PRECOS_RAPIDOS[o["cobra"]])
    _continuar(o)


def _t_renda(o):
    _titulo("Sua hora", "Quanto você quer ganhar", "por mês?")
    _seletor(o, "renda", 500, 100000, 500, "Renda por mês", sub="livre para você", prefixo="R$", rapidos=RENDAS)
    _continuar(o)


def _t_dias(o):
    _titulo("Sua hora", "Quantos dias você atende", "por mês?")
    _seletor(o, "dias", 1, 31, 1, "Dias de atendimento no mês", sub="dias no mês")
    _continuar(o)


def _t_horas(o):
    _titulo("Seu preço" if o["modo"] == "meu" else "Sua hora", "Quantas horas você trabalha", "por dia?")
    _seletor(o, "horas", 1, 14, 1, "Horas de trabalho por dia", sub="horas por dia", inteiro=False)
    _balao("Com isso o app calcula quantos dias cada serviço leva.")
    _continuar(o)


def _t_formal(o):
    _titulo("Seu negócio", "Como ele é", "formalizado?")

    def escolher(v):
        if v != o["formal"]:
            o["formal"], o["valor"] = v, None
    _opcoes(o, o["formal"], [(v, t, None) for v, t in conta.FORMAIS.items()], escolher)
    _balao("O seu preço não muda. Usamos isso só para calcular os impostos." if o["modo"] == "meu"
           else "Usamos isso para incluir os impostos no seu preço.")


def _t_suahora(o):
    _titulo("Pronto!", "Este é o valor da", "sua hora")
    p = parametros(o)
    hora = pr.hora_sugerida(p)
    st.markdown(f'<div class="ob-res"><div class="l">Sua hora vale</div><div class="v">{_brl(round(hora))}</div>'
                f'<div class="ln"><span>Diária ({p["horas_dia"]:g} h)</span><b>{_brl(round(hora * p["horas_dia"]))}</b></div>'
                f'<div class="ln"><span>Abaixo de {_brl(round(pr.hora_minima(p)))} por hora a conta do mês não fecha</span></div></div>'
                '<p class="ob-p">Já contamos transporte, ferramentas e impostos com valores comuns. Depois você ajusta em '
                'Precificação.</p>', unsafe_allow_html=True)
    _continuar(o)


def _t_tipo(o):
    _titulo("Sua primeira proposta", "Qual serviço você quer", "orçar?")

    def escolher(v):
        if v != o["tipo"]:
            o["tipo"], o["amb"], o["amb_horas"], o["valor"] = v, {}, {}, None
    _opcoes(o, o["tipo"], [(v, t, None) for v, t in TIPOS.items()], escolher)


def _lista(o):
    return AMB_ORGANIZACAO if conta.por_ambientes(o["tipo"]) else COMODOS_MUDANCA


def _curto(a):
    return a.replace("Closet / guarda-roupa", "Closet").replace("Sala / estante", "Sala")


def _qtd(o, a, n):
    o["amb"][a] = max(0, min(9, n))
    o["valor"] = None


def _t_ambientes(o):
    org = conta.por_ambientes(o["tipo"])
    _titulo("Toque para marcar", "Quais" if org else "Quais cômodos", "ambientes?" if org else "entram?")
    with st.container(key="ob_ambs"):
        for i, a in enumerate(_lista(o)):
            n = int(o["amb"].get(a) or 0)
            if not n:
                st.button(_curto(a), key=f"ob_amb_{i}", use_container_width=True, on_click=_qtd, args=(o, a, 1))
                continue
            with st.container(key=f"ob_marc_{i}"):
                st.markdown(f'<div class="ob-an">{esc(_curto(a))}</div>', unsafe_allow_html=True)
                with st.container(horizontal=True, horizontal_alignment="center", vertical_alignment="center", gap="small"):
                    st.button("", icon=":material/remove:", key=f"ob_menos_{i}", on_click=_qtd, args=(o, a, n - 1), help=f"Menos {_curto(a)}")
                    st.markdown(f'<div class="ob-aq">{n}</div>', unsafe_allow_html=True, width="content")
                    st.button("", icon=":material/add:", key=f"ob_mais_{i}", on_click=_qtd, args=(o, a, n + 1), disabled=n >= 9,
                              help=f"Mais {_curto(a)}")
    _continuar(o, desligado=not any(o["amb"].get(a) for a in _lista(o)))


def _t_tempo(o):
    marcados = [a for a in _lista(o) if o["amb"].get(a)]
    _titulo("Já preenchido, ajuste se quiser", "Quantas horas", "em cada um?" if len(marcados) > 1 else "de trabalho?")
    o.setdefault("amb_horas", {})
    for i, a in enumerate(marcados):
        with st.container(key=f"ob_lh_{i}", horizontal=True, vertical_alignment="center"):
            q = f" ({o['amb'][a]})" if o["amb"][a] > 1 else ""
            st.markdown(f'<div class="ob-lh">{esc(_curto(a))}{q}</div>', unsafe_allow_html=True)
            h = st.number_input(f"Horas em {_curto(a)}", 1, 16, int(conta.horas_de(o, a)), 1, key=f"ob_h_{o['tipo']}_{i}",
                                label_visibility="collapsed", width=150)
        if h != int(conta.horas_de(o, a)):
            o["valor"] = None
        if h == conta.horas_padrao(o["tipo"], a):
            o["amb_horas"].pop(a, None)
        else:
            o["amb_horas"][a] = float(h)
    _continuar(o)


def _t_assist(o):
    _titulo("Sua equipe", "Alguma assistente vai", "com você?")
    n = _seletor(o, "assist", 0, 10, 1, "Quantas assistentes")
    st.markdown(f'<div class="ob-sub">{"só eu" if not n else "assistente" if n == 1 else "assistentes"}</div>', unsafe_allow_html=True)
    _balao("O valor da assistente é à parte: o seu preço não diminui.")
    _continuar(o)


def _t_assisthora(o):
    _titulo("Sua equipe", "Quanto cada assistente recebe" if o["assist"] > 1 else "Quanto a assistente recebe", "por hora?")
    o["assist_hora"] = o.get("assist_hora") or conta.ASSIST_HORA
    _seletor(o, "assist_hora", 5, 500, 5, "Valor da hora da assistente", sub="por hora", prefixo="R$", inteiro=False)
    _balao("Esse valor é somado ao seu na proposta.")
    _continuar(o)


def _horas_txt(o, r):
    h = lambda x: f"{round(x, 1):g}".replace(".", ",") + " h"
    dias = max(1, math.ceil(r['dias_no_local'] - 1e-9))
    return f"{h(r['horas_trabalho'])} de trabalho ≈ {dias} {'dia' if dias == 1 else 'dias'} de {h(float(o['horas']))}"


def _linhas_preco(o, r):
    linhas = [(_horas_txt(o, r), "")]
    equipe = []
    if o["assist"]:
        quem = "Assistente" if o["assist"] == 1 else f'{o["assist"]} assistentes'
        horas = f'{round(r["horas_assistentes"], 1):g}'.replace(".", ",")
        equipe = [(f"{quem}: {horas} h × {_brl(o.get('assist_hora'))}", _brl(r["equipe_preco"]))]
    if o["modo"] == "meu":
        if o["cobra"] == "diaria":
            linhas.append((f'Você: {r["dias_cobrados"]} {"dia" if r["dias_cobrados"] == 1 else "dias"} × {_brl(o["preco"])}', _brl(r["dias_cobrados"] * o["preco"])))
        else:
            linhas.append((f'Você: {r["horas_trabalho"]:g} h × '.replace(".", ",") + _brl(o["preco"]), _brl(r["horas_trabalho"] * o["preco"])))
        return linhas + equipe
    if equipe:
        linhas.append(("Você", _brl(r["seu_preco"])))
    return linhas + equipe + [("Fica para você", _brl(r["lucro"])), ("Preço mínimo", _brl(r["preco_minimo"]))]


def _t_valor(o):
    meu = o["modo"] == "meu"
    _titulo("O preço da proposta", "Pelo seu preço," if meu else "Sugerimos", "fica assim" if meu else "este valor")
    r = orcamento(o)
    if not r:   # voltou e desmarcou tudo
        _ir("ambientes")
    sug = float(r["sugerido"])
    chave = "ob_sel_valor"
    if chave not in st.session_state:
        st.session_state[chave] = int(round(_valor(o)))
    st.markdown(f'<style>.st-key-{chave} [data-testid="stNumberInputContainer"]::before {{ content:"R$"; padding-left:16px; color:#5F6B7A; '
                'font-size:1.1rem; }</style>', unsafe_allow_html=True)
    v = st.number_input("Valor da proposta", 50, 500000, step=50, key=chave, label_visibility="collapsed")
    o["valor"] = float(v) if abs(v - round(sug)) > 0.5 else None
    if o["valor"]:
        def _sugerido():
            st.session_state[chave], o["valor"] = int(round(sug)), None
        st.button(f"Voltar para {_brl(sug)}", key="ob_val_volta", type="tertiary", use_container_width=True, on_click=_sugerido)
    else:
        st.markdown('<div class="ob-sub">toque em − ou + para ajustar</div>', unsafe_allow_html=True)
    st.markdown(f'<div class="ob-res"><div class="l">Como chegamos em {_brl(sug)}</div>'
                + "".join(f'<div class="ln"><span>{a}</span><b>{b}</b></div>' for a, b in _linhas_preco(o, r)) + "</div>", unsafe_allow_html=True)
    _continuar(o)


def _t_sinal(o):
    _titulo("Para reservar a data", "Quanto você pede", "de sinal?")
    valor = o["valor"]
    n = _seletor(o, "sinal_pct", 0, 100, 5, "Sinal em %")
    o["valor"] = valor   # o sinal não mexe no preço
    st.markdown(f'<div class="ob-sub">{f"{n}% = {_brl(_valor(o) * n / 100)} na aprovação" if n else "sem sinal"}</div>', unsafe_allow_html=True)
    _continuar(o)


def _t_cliente(o):
    _titulo("Quase lá", "Para quem é", "essa proposta?")
    t, _ = _texto(o, "cliente", "Nome da cliente", "Nome da cliente", valor="" if o["cliente"] == CLIENTE_EXEMPLO else o["cliente"])
    exemplo = st.button("Ainda não tenho cliente · **usar um exemplo**", key="ob_cli_ex", type="tertiary", use_container_width=True)
    if exemplo or t == "":
        o["cliente"], o["tel_cliente"] = CLIENTE_EXEMPLO, ""
        _ir("cor")
    elif t:
        o["cliente"] = t[:120]
        _seguir(o)


def _t_telcliente(o):
    _titulo("Para enviar a proposta", "Qual é o WhatsApp", f"de {o['cliente'].split(' ')[0]}?")
    t, esp = _texto(o, "tel_cliente", "WhatsApp da cliente", "(11) 99999-9999", botao="Ver minha proposta")
    esp.markdown('<div class="ob-balao">Não tem agora? Pode continuar sem preencher.</div>', unsafe_allow_html=True)
    if t is not None:
        if t and not _fone(t):
            st.error("Faltam números. Escreva com o DDD.")
        else:
            o["tel_cliente"] = _fone(t) or ""
            _seguir(o)


def _folha(o):
    png = _previa_png(o)
    if png:
        with st.container(key="ob_folha"):
            st.image(png)
    else:
        _previa(o)


def _t_cor(o):
    _titulo("Com a sua cara", "Escolha a", "sua cor")
    # as opções do rádio viram bolinhas na cor (o nome fica só para leitores de tela)
    bolas = "".join(
        f'.st-key-ob_cor [role="radiogroup"] > div:nth-child({i}) label > div > div:first-child {{ background:{c} !important; }}'
        for i, c in enumerate(CORES.values(), 1))
    st.markdown('<style>.st-key-ob_cor [role="radiogroup"] { gap:12px !important; flex-wrap:wrap; margin:0 0 4px; justify-content:center; }'
                '.st-key-ob_cor [role="radiogroup"] label > div > div:first-child { width:38px !important; '
                'height:38px !important; border:none !important; border-radius:50% !important; margin:0 !important; '
                'cursor:pointer; box-shadow:0 0 0 1px rgba(13,27,42,.12); }'
                '.st-key-ob_cor [role="radiogroup"] label > div > div:first-child > div { display:none !important; }'
                '.st-key-ob_cor [role="radiogroup"] > div[data-selected="true"] label > div > div:first-child '
                '{ box-shadow:0 0 0 3px #FFFFFF, 0 0 0 5px #C9A84C !important; }'
                '.st-key-ob_cor [data-testid="stMarkdownContainer"] { position:absolute; width:1px; height:1px; '
                'overflow:hidden; clip:rect(0 0 0 0); }' + bolas + '</style>', unsafe_allow_html=True)
    o["cor"] = st.radio("Cor da proposta", list(CORES), index=list(CORES).index(o["cor"]), horizontal=True,
                        key="ob_cor", label_visibility="collapsed")
    _folha(o)
    _continuar(o)


def _t_whatsapp(o):
    _titulo("Último passo", "Qual é o", "seu WhatsApp?")
    cor = CORES.get(o["cor"], "#2F7D57")
    letra = "#0D1B2A" if cor == "#B8943D" else "#FFFFFF"
    st.markdown('<p class="ob-p">A proposta vai com o <b>link do seu WhatsApp</b>, pronta para a cliente clicar. '
                '<b>É opcional:</b> se preferir, deixe em branco e continue.</p>', unsafe_allow_html=True)
    with st.container(key="ob_txt_whatsapp"):
        with st.form("ob_f_whatsapp", border=False):
            t = st.text_input("Seu WhatsApp com DDD", value=o["whatsapp"], placeholder="(11) 98765-4321", label_visibility="collapsed")
            st.markdown(f'<div class="ob-zap">A cliente vê este botão na proposta:<b style="background:{cor};color:{letra}">Aprovar pelo '
                        'WhatsApp</b>Ela toca e a conversa abre direto com você.</div>', unsafe_allow_html=True)
            dicas = st.checkbox("Quero dicas do Planner no WhatsApp", value=o["ok_whats"])
            ok = st.form_submit_button("Continuar", type="primary", use_container_width=True)
    if ok:
        t = (t or "").strip()
        if t and not _fone(t):
            st.error("Faltam números. Escreva com o DDD.")
            return
        o["whatsapp"], o["ok_whats"] = _fone(t) or "", bool(dicas)
        salvar_rascunho(o)
        st.query_params["onb"] = o["token"]
        _evento("onboarding_proposta_pronta")
        _seguir(o)


def _t_festa(o):
    nome = esc((o["nome"] or "").split(" ")[0])
    st.markdown(ESTILO, unsafe_allow_html=True)
    st.markdown(f'<div class="ob-festa"><div class="i">🎉</div><div class="ob-ey">Parabéns{", " + nome if nome else ""}!</div>'
                '<div class="ob-t">Sua primeira proposta <em>está pronta</em></div></div>', unsafe_allow_html=True)
    _folha(o)
    with st.container(key="ob_comecar"):
        _continuar(o, "Entre para baixar o Planner")
    st.markdown('<div class="ob-pequeno">' + ("A conta e esta proposta são grátis" if plano_gratis.ligado_no_site()
                else "7 dias grátis com tudo liberado · sem cartão") + '</div>', unsafe_allow_html=True)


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
                                           "valor", "sinal_pct", "renda", "dias", "horas", "formal",
                                           "modo", "cobra", "preco", "assist_hora", "amb_horas")], default=str)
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


def _tela_conta(o):
    _topo(o)
    st.markdown('<div class="ob-ey">Falta só isso</div>'
                '<div class="ob-t">Crie sua <em>conta grátis</em></div>'
                '<p class="ob-p">Assim a sua proposta fica guardada e você já pode enviar para a cliente. Funciona no celular e no '
                'computador.</p>', unsafe_allow_html=True)
    if not o.get("token"):
        salvar_rascunho(o)
    from utils.google_auth_component import google_login_button, navegador_interno
    if navegador_interno():
        st.markdown('<div class="ob-pequeno" style="margin:6px 0">Crie sua conta com e-mail. Para usar o Google, abra esta página '
                    'no navegador do celular.</div>', unsafe_allow_html=True)
    else:
        try:
            google_login_button(rascunho=o["token"])
        except Exception as e:
            print(f"[onboarding] google: {e}", flush=True)
        st.markdown('<div class="ob-pequeno" style="margin:6px 0">ou com e-mail</div>', unsafe_allow_html=True)
    with st.form("ob_conta"):
        email = st.text_input("E-mail", value=o.get("email") or "")
        senha = st.text_input("Senha (mínimo 6 caracteres)", type="password")
        aceito = st.checkbox("Li e aceito os Termos de Uso e a Política de Privacidade")
        st.markdown('<div class="ob-pequeno ob-termos"><a href="?show_termos=true" target="_blank">Termos de Uso</a> · '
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


def _evento(nome):
    try:
        from utils.rastreamento import evento
        evento(nome, nome, meta_custom=True)
    except Exception:
        pass


def mostrar():
    """Tela do onboarding antes da conta (chamar no bloco sem login, com st.stop() depois)."""
    o = estado()
    telas = {"nome": _t_nome, "negocio": _t_negocio, "modo": _t_modo, "cobra": _t_cobra, "preco": _t_preco, "renda": _t_renda,
             "dias": _t_dias, "horas": _t_horas, "formal": _t_formal, "suahora": _t_suahora, "tipo": _t_tipo,
             "ambientes": _t_ambientes, "tempo": _t_tempo, "assist": _t_assist, "assisthora": _t_assisthora, "valor": _t_valor,
             "sinal": _t_sinal, "cliente": _t_cliente, "telcliente": _t_telcliente, "cor": _t_cor, "whatsapp": _t_whatsapp}
    if o["passo"] in telas:
        _topo(o)
        telas[o["passo"]](o)
    else:
        {"festa": _t_festa, "conta": _tela_conta}.get(o["passo"], _tela_inicio)(o)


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
/* no computador: a proposta de um lado, o envio e os próximos passos do outro */
@media (min-width:900px) {
  [data-testid="stMain"] [data-testid="stMainBlockContainer"], .main .block-container { max-width:1000px !important; }
  .pb-t { font-size:2.6rem; } .pb-sub { margin-bottom:18px; }
  .st-key-pb_cols > [data-testid="stHorizontalBlock"], .st-key-pb_cols > div > [data-testid="stHorizontalBlock"] { flex-wrap:nowrap !important;
    gap:44px !important; align-items:flex-start; }
  .st-key-pb_cols [data-testid="stColumn"] { flex:1 1 0 !important; min-width:0 !important; width:auto !important; }
  .st-key-pb_cols .pb-sec:first-child { margin-top:0; }
}
.st-key-pb_cols [data-testid="stImage"] img { border:1px solid #E6E1D6; border-radius:12px; box-shadow:0 10px 28px rgba(13,27,42,.10); }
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
    """Tela final, já com a conta: a proposta na cor dela, enviar (WhatsApp e PDF), o que ficou salvo e o
    que vem agora. True se mostrou."""
    r = st.session_state.get("_ob_resumo")
    if not r:
        return False
    st.markdown(_um_estilo(CARTAO, CSS, PARABENS_CSS), unsafe_allow_html=True)
    nome = (r.get("nome") or "").split(" ")[0] or "organizer"
    st.markdown(f'<div class="pb-ey">Tudo salvo, {esc(nome)}!</div>'
                '<div class="pb-t">Agora é só enviar <em>a sua proposta</em></div>'
                '<p class="pb-sub">Sua conta foi criada e a proposta já está guardada.</p>',
                unsafe_allow_html=True)
    with st.container(key="pb_cols"):
        folha, acoes = st.columns(2)
    with folha:
        png = _imagem_proposta(r)
        if png:
            st.image(png, use_container_width=True)
        else:
            st.markdown(_miniatura(r), unsafe_allow_html=True)
    with acoes:
        _acoes_pronto(r)
    return True


def _acoes_pronto(r):
    """Enviar a proposta, o que ficou salvo, o que vem agora e o botão para seguir."""
    from datetime import timedelta
    from utils.visual import hoje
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
            st.markdown(f'<div class="pb-sec">Envie para {esc(primeiro)}</div>', unsafe_allow_html=True)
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
