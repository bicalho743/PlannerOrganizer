"""
Plano e cobrança — situação da assinatura e o que fazer a seguir.

- Pro: portal do cliente Stripe (cartão, faturas, cancelamento).
- Plano Grátis (utils/plano_gratis.py): 7 dias grátis com cartão, pelo checkout do utils/checkout_teste.py.
- Teste grátis ou expirado/cancelado: planos mensal, trimestral e anual (Payment Links do Stripe
  com o UID da conta em client_reference_id; o webhook da API ativa o plano).
"""
import streamlit as st

from pages.perfil import (STRIPE_CHECKOUT_MENSAL, STRIPE_CHECKOUT_TRIMESTRAL, STRIPE_CHECKOUT_ANUAL, STRIPE_PORTAL_LINK,
                          STRIPE_CHECKOUT_ANUAL_INDICADA, STRIPE_PORTAL_RETURN_URL,
                          checkout_url, carregar_perfil, _criar_portal_session)
from utils.trial import is_pro, dias_restantes_trial, DIAS_TRIAL
from utils.rastreamento import onclick_checkout

CSS = """
<style>
.pl-eyebrow { font-size: .74rem; font-weight: 700; letter-spacing: .14em; text-transform: uppercase; color: #80631A; margin: 0 0 4px; }
h1.pl-titulo { margin: 0 !important; padding: 0 !important; font-family: 'Cormorant Garamond', Georgia, serif !important;
               font-size: 2.6rem !important; font-weight: 600 !important; color: var(--navy) !important; line-height: 1.15 !important; }
h1.pl-titulo::after { content: ""; display: block; width: 40px; height: 3px; border-radius: 2px; background: var(--gold); margin-top: 8px; }
.pl-subt { color: #5B6B80; font-size: .98rem; margin: 10px 0 22px; }
.pl-status { border: 1px solid #E7E2D6; border-radius: 16px; padding: 18px 20px; background: #fff; margin-bottom: 18px; max-width: 1040px; }
.pl-status .rot { font-size: .7rem; font-weight: 700; letter-spacing: .12em; text-transform: uppercase; color: #5B6B80; }
.pl-status .val { font-size: 1.45rem; font-weight: 700; color: var(--navy); margin: 6px 0 4px; }
.pl-status .sub { font-size: .88rem; color: #5B6B80; line-height: 1.5; }
.pl-status.alerta { border-color: #E8D5A3; background: #FBF6E6; }
.pl-status.alerta .rot { color: #80631A; }
.pl-status.pro { background: var(--navy); border-color: var(--navy); }
.pl-status.pro .rot { color: var(--gold); }
.pl-status.pro .val { color: #fff; }
.pl-status.pro .sub { color: #C8D1DC; }
.pl-cards { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; max-width: 1040px; margin-top: 8px; }
.pl-card { border: 1px solid #E7E2D6; border-radius: 16px; padding: 20px; background: #fff; position: relative; }
.pl-card.destaque { border: 2px solid var(--gold); }
.pl-card .selo { position: absolute; top: -11px; left: 18px; background: var(--gold); color: var(--navy);
                 font-size: .68rem; font-weight: 700; letter-spacing: .06em; padding: 3px 10px; border-radius: 999px; }
.pl-card .nome { font-size: .7rem; font-weight: 700; text-transform: uppercase; letter-spacing: .12em; color: #5B6B80; }
.pl-card .preco { font-size: 1.7rem; font-weight: 700; color: var(--navy); margin: 6px 0 4px; font-variant-numeric: tabular-nums; }
.pl-card .preco span { font-size: .85rem; font-weight: 500; color: #5B6B80; }
.pl-card .obs { font-size: .84rem; color: #5B6B80; min-height: 2.6em; line-height: 1.4; }
.pl-card a.cta { display: block; text-align: center; margin-top: 14px; padding: 11px 0; border-radius: 10px; font-weight: 700;
                 text-decoration: none !important; font-size: .9rem; }
.pl-card a.cta.primario { background: var(--gold); color: var(--navy) !important; }
.pl-card a.cta.primario:hover { background: #B8943D; }
.pl-card a.cta.secundario { border: 1px solid #E7E2D6; color: var(--navy) !important; background: #fff; }
.pl-card a.cta.secundario:hover { border-color: var(--gold); }
.pl-inclui { border: 1px solid #E7E2D6; border-radius: 16px; padding: 20px 22px; background: #fff; max-width: 1040px; }
.pl-inclui .tit { font-size: .74rem; font-weight: 700; letter-spacing: .12em; text-transform: uppercase; color: #80631A; margin-bottom: 14px; }
.pl-inclui .grade { display: grid; grid-template-columns: repeat(auto-fit, minmax(215px, 1fr)); gap: 14px 20px; }
.pl-inclui .it { display: flex; gap: 11px; align-items: flex-start; }
.pl-inclui .ic { flex: 0 0 34px; height: 34px; border-radius: 10px; background: #FBF6E6; color: #80631A; overflow: hidden; text-align: center;
                 font: 400 20px/34px 'Material Symbols Rounded'; font-feature-settings: 'liga'; white-space: nowrap; }
.pl-inclui b { display: block; color: var(--navy); font-size: .92rem; line-height: 1.3; }
.pl-inclui small { display: block; color: #5B6B80; font-size: .82rem; line-height: 1.4; margin-top: 2px; }
/* escolha do plano do teste: o radio vira três cards */
.st-key-pl_teste_plano, .st-key-pl_teste_plano > div { width: 100% !important; max-width: 1040px; }
.st-key-pl_teste_plano [role="radiogroup"] { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; width: 100%; padding-top: 12px; align-items: stretch; }
.st-key-pl_teste_plano [role="radiogroup"] > div { position: relative; height: auto; align-items: flex-start; margin: 0; padding: 20px 18px 16px; border-radius: 16px;
    border: 1px solid #E7E2D6; background: #fff; cursor: pointer; transition: border-color .15s, box-shadow .15s; }
.st-key-pl_teste_plano [role="radiogroup"] > div:hover { border-color: var(--gold); }
.st-key-pl_teste_plano [role="radiogroup"] > div:has(input:checked) { border-color: var(--gold); box-shadow: 0 0 0 1px var(--gold), 0 8px 22px rgba(13,27,42,.08); background: #FFFDF7; }
.st-key-pl_teste_plano [role="radiogroup"] > div:has(input:focus-visible) { outline: 3px solid rgba(201,168,76,.35); outline-offset: 2px; }
.st-key-pl_teste_plano label { position: static !important; }
.st-key-pl_teste_plano label::after { content: ""; position: absolute; inset: 0; cursor: pointer; }  /* o card inteiro é clicável */
.st-key-pl_teste_plano label p { margin: 0; }
.st-key-pl_teste_plano label p strong { font-size: 1.02rem; color: var(--navy); }
.st-key-pl_teste_plano [data-testid="stCaptionContainer"] p { color: #5B6B80; font-size: .86rem; line-height: 1.45; opacity: 1; }
.st-key-pl_teste_plano [data-testid="stCaptionContainer"] { color: #5B6B80; opacity: 1; }
.st-key-pl_teste_plano [data-testid="stCaptionContainer"] strong { font-size: 1.75rem; font-weight: 700; line-height: 1.35; color: var(--navy); font-variant-numeric: tabular-nums; }
.st-key-pl_teste_plano [data-testid="stCaptionContainer"] em { display: block; font-style: normal; font-weight: 600; color: #2F6B4F; }
.st-key-pl_teste_plano [role="radiogroup"] > div:first-of-type::before { content: "MELHOR PREÇO"; position: absolute; top: -11px; left: 18px;
    background: var(--gold); color: var(--navy); font-size: .68rem; font-weight: 700; letter-spacing: .06em; padding: 3px 10px; border-radius: 999px; }
.st-key-pl_resumo { border: 1px solid #E7E2D6; border-radius: 16px; padding: 20px 22px 12px; background: #fff; gap: .7rem; }
.pl-quando { display: grid; gap: 10px; padding-bottom: 20px; }
.pl-quando div { display: flex; justify-content: space-between; align-items: baseline; gap: 12px; color: #4A5B73; font-size: .95rem; }
.pl-quando div b { color: var(--navy); font-size: 1.15rem; white-space: nowrap; font-variant-numeric: tabular-nums; }
.pl-quando div + div { border-top: 1px solid #EFEBE1; padding-top: 10px; }
.pl-quando p { margin: 0; font-size: .86rem; line-height: 1.45; color: #5B6B80; }
@media (max-width: 760px) { .pl-cards { grid-template-columns: 1fr; gap: 20px; }
  .st-key-pl_teste_plano [role="radiogroup"] { grid-template-columns: 1fr; gap: 12px; }
  .st-key-pl_teste_plano [role="radiogroup"] > div { padding: 16px 16px 12px; }
  .st-key-pl_teste_plano [data-testid="stCaptionContainer"] strong { font-size: 1.45rem; } }
@media (max-width: 640px) { h1.pl-titulo { font-size: 2.1rem !important; } }
</style>
"""

# assinaturas feitas no celular: nome da loja, onde gerenciar e link
LOJAS_CELULAR = {
    "google": ("Google Play", "o app Google Play no celular (Perfil → Pagamentos e assinaturas → Assinaturas)",
               "https://play.google.com/store/account/subscriptions?package=com.plannerorganiza.app"),
    "apple": ("iPhone (App Store)", "os Ajustes do iPhone (seu nome → Assinaturas)",
              "https://apps.apple.com/account/subscriptions"),
}


# símbolo da loja no botão de gerenciar (Google Play: triângulo colorido; App Store: maçã)
ICONE_LOJA = {
    "google": ('<svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true">'
               '<path fill="#00D7FE" d="M3.6 1.8 13.4 12 3.6 22.2c-.4-.2-.6-.7-.6-1.2V3c0-.5.2-1 .6-1.2z"/>'
               '<path fill="#32BBFF" d="M3.6 1.8 13.4 12 3.6 22.2c-.4-.2-.6-.7-.6-1.2V3c0-.5.2-1 .6-1.2z" opacity=".35"/>'
               '<path fill="#00F076" d="M16.8 8.6 13.4 12 3.6 1.8c.3-.2.8-.2 1.2 0z"/>'
               '<path fill="#FF3A44" d="M16.8 15.4 4.8 22.2c-.4.2-.9.2-1.2 0L13.4 12z"/>'
               '<path fill="#FFD109" d="m20.6 10.7-3.8-2.1L13.4 12l3.4 3.4 3.8-2.1c.9-.5.9-2.1 0-2.6z"/></svg>'),
    "apple": ('<svg width="17" height="17" viewBox="0 0 24 24" aria-hidden="true"><path fill="#111" d="M16.4 12.6c0-2.6 2.1-3.8 2.2-3.9-1.2-1.8-3.1-2-3.7-2-1.6-.2-3.1.9-3.9.9s-2-.9-3.4-.9C5.8 6.8 4.2 7.9 3.3 9.5c-1.8 3.2-.5 7.8 1.3 10.4.9 1.3 1.9 2.7 3.3 2.6 1.3-.1 1.8-.9 3.4-.9s2 .9 3.4.8c1.4 0 2.3-1.3 3.2-2.6 1-1.5 1.4-2.9 1.4-3-.1 0-2.9-1.1-2.9-4.2zM13.8 4.9c.7-.9 1.2-2.1 1.1-3.3-1 0-2.3.7-3 1.6-.7.8-1.3 2-1.1 3.2 1.1.1 2.3-.6 3-1.5z"/></svg>'),
}
PL_LOJA_CSS = """<style>
.pl-loja { display:inline-flex; align-items:center; gap:10px; padding:10px 16px; border-radius:10px;
  border:1px solid #E7E2D6; background:#fff; color:#0D1B2A !important; text-decoration:none !important;
  font-size:.92rem; font-weight:500; margin-top:4px; }
.pl-loja:hover { border-color:#C9A84C; background:#FFFDF7; }
</style>"""


INCLUI = [
    ("description", "Propostas sem limite", "Em PDF, com a sua marca e as suas cores"),
    ("group", "Clientes sem limite", "Histórico e serviços de cada uma"),
    ("event", "Agenda", "Visitas e serviços organizados por dia"),
    ("payments", "Financeiro", "O que entrou, o que falta receber e os gastos"),
    ("account_balance", "MEI em dia", "Impostos e limite do ano"),
    ("bar_chart", "Relatórios", "Também para entregar à cliente"),
    ("favorite", "Pós-organização", "A hora certa de voltar a falar com cada cliente"),
    ("devices", "Celular e computador", "A mesma conta no Android, no iPhone e no site"),
]


def _inclui_html():
    itens = "".join(f'<div class="it"><span class="ic" aria-hidden="true">{i}</span><div><b>{b}</b><small>{s}</small></div></div>'
                    for i, b, s in INCLUI)
    return f'<div class="pl-inclui"><div class="tit">Incluído em todos os planos</div><div class="grade">{itens}</div></div>'


def _ir_para(url):
    """Leva a pessoa ao Stripe na mesma aba; o link fica só para o navegador que não deixar."""
    st.markdown(f'<meta http-equiv="refresh" content="0; url={url}">'
                f'<p style="font-size:.88rem;color:#5B6B80">Abrindo… Se não abrir, <a href="{url}" target="_self">clique aqui</a>.</p>',
                unsafe_allow_html=True)


def _tela_teste(uid, email, engine):
    """Cartão depois da proposta: escolhe o plano, vê quando e quanto será cobrado e vai para o Stripe."""
    from datetime import timedelta
    from utils import checkout_teste, plano_gratis
    from utils.afiliados import tem_desconto_indicada
    from utils.visual import hoje
    indicada = tem_desconto_indicada(engine, uid)
    planos = {
        # link, valor cobrado, período, valor por mês, observação do card
        "anual": (STRIPE_CHECKOUT_ANUAL_INDICADA if indicada else STRIPE_CHECKOUT_ANUAL,
                  "R$ 429,90" if indicada else "R$ 479,90", "por ano", "R$ 35,83" if indicada else "R$ 39,99",
                  "10% a menos por indicação" if indicada else "Economia de R$ 238,90 no ano"),
        "trimestral": (STRIPE_CHECKOUT_TRIMESTRAL, "R$ 149,90", "a cada 3 meses", "R$ 49,97", "Economia de R$ 29,80 por trimestre"),
        "mensal": (STRIPE_CHECKOUT_MENSAL, "R$ 59,90", "por mês", "R$ 59,90", "Sem fidelidade"),
    }
    dias = plano_gratis.DIAS_TESTE
    st.markdown(f'<div class="pl-status pro"><span class="rot">Plano Pro</span>'
                f'<div class="val">{dias} dias grátis para usar tudo</div>'
                '<span class="sub">Escolha o plano para depois do teste. O acesso é o mesmo nos três; muda só o valor.</span></div>',
                unsafe_allow_html=True)
    escolha = st.radio("Plano para depois dos 7 dias", list(planos), key="pl_teste_plano", label_visibility="collapsed",
                       format_func=lambda k: f"**{k.capitalize()}**", width="stretch",
                       captions=[f"**{v[3]}** /mês *{v[4]}* {v[1] + ' ' + v[2] if k != 'mensal' else 'Cancele quando quiser'}".replace("$", "\$")
                                 for k, v in planos.items()])
    link, preco, periodo = planos[escolha][:3]
    cobra = f"{hoje() + timedelta(days=dias):%d/%m/%Y}"
    resumo, inclui = st.columns([1, 1.55], gap="medium")
    inclui.markdown(_inclui_html(), unsafe_allow_html=True)
    with resumo.container(key="pl_resumo"):
        st.markdown(f'<div class="pl-quando"><div><span>Hoje</span><b>R$ 0,00</b></div>'
                    f'<div><span>Em {cobra}</span><b>{preco}</b></div>'
                    f'<p>Plano {escolha}: depois, {preco} {periodo} no cartão. Cancele antes de {cobra}, nesta tela, e nada é cobrado.</p></div>',
                    unsafe_allow_html=True)
        if st.button(f"Começar {dias} dias grátis", key="pl_teste", type="primary", use_container_width=True, icon=":material/credit_card:"):
            try:
                with st.spinner("Abrindo o pagamento seguro…"):
                    url = checkout_teste.criar(link, uid, email, dias, STRIPE_PORTAL_RETURN_URL)
                try:   # abriu o pagamento: se não terminar, a Clara pergunta se ficou alguma dúvida (utils/contatos_clara.py)
                    from utils import funil as _fc
                    from utils.database import engine as _eng_c
                    _fc.registrar(_eng_c, uid, "checkout_aberto", "site")
                except Exception:
                    pass
                _ir_para(url)
            except Exception as e:
                print(f"[checkout teste] {uid}: {e}", flush=True)
                st.error("Não consegui abrir o pagamento agora. Tente de novo em alguns minutos; nada foi cobrado.")
        if st.button("Agora não, continuar no Plano Grátis", key="pl_teste_nao", type="tertiary", use_container_width=True):
            st.session_state.current_page = "Dashboard"
            st.rerun()


def show():
    from utils.auth_guard import require_auth
    require_auth()
    from utils.database import get_usuario_id_from_session

    st.markdown(CSS, unsafe_allow_html=True)
    st.markdown(PL_LOJA_CSS, unsafe_allow_html=True)
    st.markdown('<div class="pl-eyebrow">Sua assinatura</div><h1 class="pl-titulo">Plano e cobrança</h1>'
                '<div class="pl-subt">A situação do seu plano e onde cuidar do pagamento.</div>', unsafe_allow_html=True)
    try:  # funil de conversão: viu os planos (utils/funil.py)
        from utils import funil
        from utils.database import engine as _eng, get_usuario_id_from_session
        funil.registrar(_eng, get_usuario_id_from_session(), "planos_vistos", "site")
    except Exception as _e:
        print(f"[funil] planos: {_e}")

    usuario = st.session_state.get("usuario") or {}
    email = (usuario.get("email") if isinstance(usuario, dict) else getattr(usuario, "email", "")) or ""
    uid = get_usuario_id_from_session()
    perfil = carregar_perfil(email or uid or "") or {}
    plano = (perfil.get("plano") or "gratuito").lower()

    # ---------- situação ----------
    if is_pro(perfil):
        # cada assinatura é gerenciada onde foi feita: site (Stripe), Google Play ou App Store
        from utils.assinatura import dados_assinatura
        origem = dados_assinatura(uid).get("origem") if uid else None
        if origem in LOJAS_CELULAR:
            nome, onde, link = LOJAS_CELULAR[origem]
            st.markdown('<div class="pl-status pro"><span class="rot">Situação</span>'
                        f'<div class="val">Plano Pro ativo · assinado pelo {nome}</div>'
                        f'<span class="sub">Para trocar o cartão ou cancelar, use {onde}.</span></div>',
                        unsafe_allow_html=True)
            st.markdown(f'<a class="pl-loja" href="{link}" target="_blank" rel="noopener">'
                        f'{ICONE_LOJA.get(origem, "")}<span>Gerenciar no {nome}</span></a>',
                        unsafe_allow_html=True)
            return
        st.markdown('<div class="pl-status pro"><span class="rot">Situação</span>'
                    '<div class="val">Plano Pro ativo</div>'
                    '<span class="sub">Todos os recursos liberados. Troque o cartão, veja as faturas ou cancele quando quiser.</span></div>',
                    unsafe_allow_html=True)
        if st.button("Gerenciar assinatura", type="primary", icon=":material/credit_card:", key="pl_portal"):
            with st.spinner("Abrindo a página segura do Stripe…"):
                url, erro = _criar_portal_session(perfil.get("email") or email)
            if url:
                _ir_para(url)
            elif erro == "sem_assinatura":
                st.info("Não encontramos assinatura no Stripe com o seu e-mail. Se acabou de assinar, aguarde alguns minutos.")
            else:
                st.markdown(f'Não foi possível abrir pelo app. <a href="{STRIPE_PORTAL_LINK}" target="_blank">'
                            'Entre no portal pelo seu e-mail</a>.', unsafe_allow_html=True)
        return

    from utils.convites import dias_trial_da_conta
    from utils.database import engine as _engine_plano
    dias_teste = dias_trial_da_conta(_engine_plano, uid)   # 30 para quem entrou com convite, senão 7
    dias = dias_restantes_trial(perfil, dias_teste)
    from utils import plano_gratis
    if plano_gratis.pode_testar(_engine_plano, uid) and dias <= 0:
        _tela_teste(uid, email, _engine_plano)
        return
    if plano == "cancelado":
        st.markdown('<div class="pl-status alerta"><span class="rot">Situação</span>'
                    '<div class="val">Assinatura cancelada</div>'
                    '<span class="sub">Seus dados continuam guardados. Assine de novo para voltar a usar todos os recursos.</span></div>',
                    unsafe_allow_html=True)
    elif dias > 0:
        st.markdown(f'<div class="pl-status"><span class="rot">Situação</span>'
                    f'<div class="val">Teste grátis: {dias} dia{"s" if dias != 1 else ""} restante{"s" if dias != 1 else ""}</div>'
                    f'<span class="sub">O teste dura {dias_teste} dias com tudo liberado. Assine antes do fim para não interromper o acesso.</span></div>',
                    unsafe_allow_html=True)
    else:
        st.markdown('<div class="pl-status alerta"><span class="rot">Situação</span>'
                    '<div class="val">Teste grátis encerrado</div>'
                    '<span class="sub">Seus dados continuam guardados. Escolha um plano para continuar.</span></div>',
                    unsafe_allow_html=True)

    # ---------- planos ----------
    url_mensal = checkout_url(STRIPE_CHECKOUT_MENSAL, email, uid)
    url_trimestral = checkout_url(STRIPE_CHECKOUT_TRIMESTRAL, email, uid)
    # indicada por uma afiliada: anual com 10% de desconto (utils/afiliados.py)
    from utils.afiliados import tem_desconto_indicada
    indicada = tem_desconto_indicada(_engine_plano, uid)
    if indicada:
        url_anual = checkout_url(STRIPE_CHECKOUT_ANUAL_INDICADA, email, uid)
        anual_mes, anual_obs, anual_valor = "R$ 35,83", "R$ 429,90 por ano, com 10% de desconto por indicação.", 429.9
        anual_selo = "INDICAÇÃO · 10% OFF NO ANUAL"
    else:
        url_anual = checkout_url(STRIPE_CHECKOUT_ANUAL, email, uid)
        anual_mes, anual_obs, anual_valor = "R$ 39,99", "R$ 479,90 por ano. Menos de R$ 1,35 por dia.", 479.9
        anual_selo = "MELHOR PREÇO · 33% OFF"
    st.markdown(f"""
    <div class="pl-cards">
      <div class="pl-card">
        <div class="nome">Mensal</div>
        <div class="preco">R$ 59,90 <span>/mês</span></div>
        <div class="obs">Sem fidelidade. Cancele quando quiser.</div>
        <a class="cta secundario" href="{url_mensal}" target="_blank" rel="noopener" {onclick_checkout('mensal', 59.9)}>Assinar mensal</a>
      </div>
      <div class="pl-card">
        <span class="selo">17% MAIS BARATO</span>
        <div class="nome">Trimestral</div>
        <div class="preco">R$ 49,97 <span>/mês</span></div>
        <div class="obs">R$ 149,90 a cada 3 meses.</div>
        <a class="cta secundario" href="{url_trimestral}" target="_blank" rel="noopener" {onclick_checkout('trimestral', 149.9)}>Assinar trimestral</a>
      </div>
      <div class="pl-card destaque">
        <span class="selo">{anual_selo}</span>
        <div class="nome">Anual</div>
        <div class="preco">{anual_mes} <span>/mês</span></div>
        <div class="obs">{anual_obs}</div>
        <a class="cta primario" href="{url_anual}" target="_blank" rel="noopener" {onclick_checkout('anual', anual_valor)}>Assinar anual</a>
      </div>
    </div>
    <div style="height:18px"></div>{_inclui_html()}
    <p style="font-size:.85rem;color:#667085;margin-top:14px">
      Pagamento seguro pelo Stripe, no cartão de crédito. Depois de pagar, o plano é liberado em alguns instantes; atualize a página.
      Já assinou e continua em modo consulta? <a href="{STRIPE_PORTAL_LINK}" target="_blank">Confira sua assinatura no portal</a>
      ou escreva para contato@candeiatec.com.br.
    </p>
    """, unsafe_allow_html=True)
