"""
Plano Grátis e cartão depois da proposta (decisão da dona, 02/12/2026).

Conta nova marcada com `cartao` (perfis.onboarding) não ganha os 7 dias automáticos: entra no Plano Grátis
(Precificação à vontade e a primeira proposta, com PDF e WhatsApp) e, logo depois da proposta, é convidada a pôr o
cartão para ter 7 dias grátis de Pro. Quem não põe continua vendo tudo, sem gravar (utils/somente_leitura.py).

Quem marca a conta:
- site: só com a chave CARTAO_APOS_PROPOSTA=1 no Render E o Stripe respondendo (utils/checkout_teste.disponivel);
- app (1.0.25 em diante): só quando a loja oferece o teste grátis naquele celular.
Sem a marca nada muda: 7 dias grátis sem cartão, como nas contas antigas. Convite continua dando os dias dele, sem cartão.
"""
import json
import os

from sqlalchemy import text

DIAS_TESTE = 7
MENSAGEM = "Isso faz parte do Plano Pro. Comece os seus 7 dias grátis para cadastrar, editar e gerar PDFs."


def ligado_no_site() -> bool:
    return os.environ.get("CARTAO_APOS_PROPOSTA", "").strip() == "1"


def _linha(engine, uid):
    if not uid:
        return None
    try:
        with engine.connect() as c:
            return c.execute(text("SELECT onboarding, plano, assinatura_origem FROM perfis WHERE usuario_id = :u"),
                             {"u": uid}).first()
    except Exception as e:
        print(f"[plano grátis] {uid}: {e}")
        return None


def marcada(onboarding) -> bool:
    try:
        return bool((json.loads(onboarding) if onboarding else {}).get("cartao"))
    except (TypeError, ValueError, AttributeError):
        return False


def conta_cartao(engine, uid) -> bool:
    """A conta nasceu na regra nova (sem os 7 dias automáticos)?"""
    r = _linha(engine, uid)
    return bool(r) and marcada(r[0])


def pode_testar(engine, uid) -> bool:
    """Conta no Plano Grátis que ainda não usou os 7 dias com cartão (nunca teve assinatura em canal nenhum)."""
    r = _linha(engine, uid)
    return bool(r) and marcada(r[0]) and (r[1] or "gratuito").lower() in ("gratuito", "gratis", "free") and not r[2]


def proposta_livre(engine, uid, proposta_id) -> bool:
    """A primeira proposta da conta é do Plano Grátis: PDF e envio continuam liberados."""
    if not conta_cartao(engine, uid):
        return False
    try:
        with engine.connect() as c:
            primeira = c.execute(text("SELECT MIN(id) FROM propostas WHERE usuario_id = :u"), {"u": uid}).scalar()
        return primeira is not None and int(primeira) == int(proposta_id)
    except Exception as e:
        print(f"[plano grátis] proposta {proposta_id}: {e}")
        return False


def em_teste_com_cartao(engine, uid) -> bool:
    """Plano ativo, mas ainda nos 7 dias (nenhum pagamento confirmado): não conta como compra."""
    r = _linha(engine, uid)
    if not r or not marcada(r[0]) or (r[1] or "").lower() != "pro":
        return False
    try:
        with engine.connect() as c:
            return c.execute(text("SELECT 1 FROM eventos_funil WHERE usuario_id = :u AND nome = 'assinou'"),
                             {"u": uid}).first() is None
    except Exception:
        return False
