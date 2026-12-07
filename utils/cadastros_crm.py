"""
Cadastros novos do Planner para o Candeia CRM (Supabase). Só leitura. Rota /admin/cadastros, cabeçalho
X-Funil-Chave = PLANNER_FUNIL_CHAVE (a mesma do /admin/funil, que já está nos Secrets do Supabase do CRM).

Quem chama é a função "crm-cadastros" do CRM (repositório Candeia_Tec), a cada 15 minutos. Sai só o que o CRM usa
para o contato: nome, e-mail, telefone, se aceitou WhatsApp, quando criou a conta, canal (app/site), etiqueta de
origem (UTM) e plano. O id da conta sai embaralhado (nunca o uid). Contas de admin e de PLANNER_FUNIL_EXCLUIR ficam de fora.
"""
import json
from datetime import date, datetime

from utils.contatos_clara import telefone
from utils.funil_admin import _origem


def carregar(engine, desde: date):
    from sqlalchemy import text
    from utils import funil
    funil.criar_tabela(engine)
    with engine.connect() as c:
        return [dict(r) for r in c.execute(text(
            "SELECT p.usuario_id, lower(coalesce(p.email, '')) AS email, p.nome, p.telefone, p.plano, p.role, p.onboarding, "
            " p.origem_cadastro, p.data_cadastro, "
            " (SELECT criado_em FROM eventos_funil e WHERE e.usuario_id = p.usuario_id AND e.nome = 'conta_criada') AS criada_em, "
            " (SELECT canal FROM eventos_funil e WHERE e.usuario_id = p.usuario_id AND e.nome = 'conta_criada') AS canal "
            "FROM perfis p WHERE p.data_cadastro >= :d"), {"d": desde}).mappings().all()]


def _iso(v):
    return v.isoformat() if isinstance(v, (datetime, date)) else None


def montar(linhas, excluir=()):
    import hashlib
    excluir = {e.strip().lower() for e in excluir if e and e.strip()}
    saida = []
    for x in linhas:
        email = (x.get("email") or "").strip().lower()
        if email in excluir or (x.get("role") or "") == "admin":
            continue
        fone = telefone(x.get("telefone"))
        if not fone and "@" not in email:
            continue
        try:
            ob = json.loads(x.get("onboarding") or "{}") or {}
        except (TypeError, ValueError):
            ob = {}
        ob = ob if isinstance(ob, dict) else {}
        saida.append({
            "id": hashlib.sha256(str(x["usuario_id"]).encode()).hexdigest()[:16],
            "nome": str(x.get("nome") or "").strip()[:80],
            "email": email if "@" in email else None,
            "telefone": fone,
            "whatsapp_ok": bool(ob.get("whatsapp_ok")),
            "criada_em": _iso(x.get("criada_em")) or _iso(x.get("data_cadastro")),
            "canal": x.get("canal") or None,
            "utm": _origem(x.get("origem_cadastro")),
            "plano": (x.get("plano") or "gratuito").lower(),
        })
    return saida
