"""
Checkout do Stripe com 7 dias grátis e cartão obrigatório (contas do Plano Grátis, utils/plano_gratis.py).

Os links de pagamento (pages/perfil.py) cobram na hora; aqui o servidor cria uma sessão com o MESMO preço do link e o
teste grátis. O webhook é o mesmo: checkout.session.completed libera o Pro, e a cobrança vem sozinha no fim do teste.
"""
import os
import threading
import time

_precos = {}        # link de pagamento -> id do preço no Stripe
_conferido = []     # conferência única por processo (conferir_uma_vez)
_falhou_em = [0.0]  # não insiste no Stripe a cada tela quando ele está fora


def _stripe():
    chave = os.environ.get("STRIPE_SECRET_KEY", "")
    if not chave.startswith("sk_"):
        return None
    import stripe
    stripe.api_key = chave
    return stripe


def preco_do_link(url):
    """Preço usado pelo link de pagamento, para o teste grátis cobrar sempre o mesmo valor dele."""
    if url in _precos:
        return _precos[url]
    s = _stripe()
    if not s:
        return None
    for link in s.PaymentLink.list(active=True, limit=100).auto_paging_iter():
        if link.url == url:
            _precos[url] = s.PaymentLink.list_line_items(link.id, limit=1).data[0].price.id
            return _precos[url]
    return None


def disponivel() -> bool:
    """Os três planos têm preço no Stripe? Na dúvida, False: a conta nova fica com os 7 dias sem cartão."""
    from pages.perfil import STRIPE_CHECKOUT_ANUAL, STRIPE_CHECKOUT_MENSAL, STRIPE_CHECKOUT_TRIMESTRAL
    if time.time() - _falhou_em[0] < 300:
        return False
    try:
        if all(preco_do_link(u) for u in (STRIPE_CHECKOUT_MENSAL, STRIPE_CHECKOUT_TRIMESTRAL, STRIPE_CHECKOUT_ANUAL)):
            return True
        print("[checkout teste] preço não encontrado no Stripe", flush=True)
    except Exception as e:
        print(f"[checkout teste] {e}", flush=True)
    _falhou_em[0] = time.time()
    return False


def conferir_uma_vez():
    """Na primeira visita às boas-vindas, busca os preços em segundo plano: a conta nova não espera o Stripe e o log do
    Render diz se a cobrança está pronta."""
    if _conferido:
        return
    _conferido.append(True)
    threading.Thread(target=lambda: print("[checkout teste] pronto" if disponivel() else "[checkout teste] INDISPONÍVEL: "
                     "contas novas ficam com 7 dias sem cartão", flush=True), daemon=True).start()


def criar(link, uid, email, dias, volta):
    """Endereço do checkout com `dias` grátis e cartão obrigatório. Levanta erro se não der."""
    s = _stripe()
    preco = preco_do_link(link) if s else None
    if not preco:
        raise RuntimeError("Pagamento indisponível agora.")
    sessao = s.checkout.Session.create(
        mode="subscription", line_items=[{"price": preco, "quantity": 1}], client_reference_id=str(uid),
        payment_method_collection="always", locale="pt-BR",
        subscription_data={"trial_period_days": int(dias), "metadata": {"uid": str(uid), "origem": "teste_com_cartao"}},
        success_url=f"{volta}/?teste=ok", cancel_url=f"{volta}/?teste=voltou",
        **({"customer_email": email} if email else {}))
    return sessao.url
