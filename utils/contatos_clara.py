"""
Contatos para a Clara (assistente virtual no WhatsApp, roda no Garimpo) dar o primeiro oi: quem deixou o WhatsApp
no cadastro. Só leitura. Rota /admin/contatos-clara, cabeçalho X-Clara-Chave = variável CLARA_CONTATOS_CHAVE.

Quem decide quem recebe e quando é o Garimpo. Aqui só sai o necessário: primeiro nome, telefone, se marcou
"Quero dicas do Planner no WhatsApp", quando criou a conta, se abriu o pagamento e não terminou, se já assinou,
quantas propostas tem e o último dia em que entrou. O id da conta sai embaralhado (nunca o uid).
"""
import hashlib
import json
from datetime import date, datetime


def carregar(engine, desde: date):
    from sqlalchemy import text
    from utils import funil
    funil.criar_tabela(engine)
    with engine.begin() as c:
        c.execute(text("CREATE TABLE IF NOT EXISTS acessos_diarios (usuario_id TEXT NOT NULL, dia DATE NOT NULL, "
                       "canal TEXT, PRIMARY KEY (usuario_id, dia))"))
    with engine.connect() as c:
        return [dict(r) for r in c.execute(text(
            "SELECT p.usuario_id, lower(coalesce(p.email, '')) AS email, p.nome, p.telefone, p.plano, p.role, p.onboarding, "
            " p.data_cadastro, "
            " (SELECT criado_em FROM eventos_funil e WHERE e.usuario_id = p.usuario_id AND e.nome = 'conta_criada') AS criada_em, "
            " (SELECT criado_em FROM eventos_funil e WHERE e.usuario_id = p.usuario_id AND e.nome = 'checkout_aberto') AS checkout_em, "
            " (SELECT criado_em FROM eventos_funil e WHERE e.usuario_id = p.usuario_id AND e.nome = 'planos_vistos') AS planos_em, "
            " EXISTS (SELECT 1 FROM eventos_funil e WHERE e.usuario_id = p.usuario_id AND e.nome IN ('assinou', 'teste_cartao')) AS assinou, "
            " (SELECT count(*) FROM propostas x WHERE x.usuario_id = p.usuario_id) AS propostas, "
            " (SELECT count(*) FROM clientes x WHERE x.usuario_id = p.usuario_id) AS clientes, "
            " EXISTS (SELECT 1 FROM eventos_funil e WHERE e.usuario_id = p.usuario_id AND e.nome = 'primeiro_pdf') AS pdf, "
            " (SELECT count(*) FROM financeiro x WHERE x.usuario_id = p.usuario_id) AS financeiro, "
            " (SELECT count(*) FROM compromissos x WHERE x.usuario_id = p.usuario_id) AS agenda, "
            " (SELECT count(*) FROM post_organizations x WHERE x.usuario_id = p.usuario_id) AS pos, "
            " (SELECT count(*) FROM acessos_diarios a WHERE a.usuario_id = p.usuario_id) AS dias_uso, "
            " (SELECT max(a.dia) FROM acessos_diarios a WHERE a.usuario_id = p.usuario_id) AS ultimo_acesso "
            "FROM perfis p WHERE p.data_cadastro >= :d AND coalesce(p.telefone, '') <> ''"),
            {"d": desde}).mappings().all()]


def telefone(t):
    """Só dígitos, com 55 na frente. None se não parecer celular ou fixo do Brasil."""
    d = "".join(ch for ch in str(t or "") if ch.isdigit())
    if len(d) in (12, 13) and d.startswith("55"):
        d = d[2:]
    return "55" + d if len(d) in (10, 11) else None


def _iso(v):
    return v.isoformat() if isinstance(v, (datetime, date)) else None


def montar(linhas, excluir=()):
    excluir = {e.strip().lower() for e in excluir if e and e.strip()}
    saida = []
    for x in linhas:
        if (x.get("email") or "").lower() in excluir or (x.get("role") or "") == "admin":
            continue
        fone = telefone(x.get("telefone"))
        if not fone:
            continue
        try:
            ob = json.loads(x.get("onboarding") or "{}") or {}
        except (TypeError, ValueError):
            ob = {}
        plano = (x.get("plano") or "gratuito").lower()
        saida.append({
            "id": hashlib.sha256(str(x["usuario_id"]).encode()).hexdigest()[:16],
            "nome": (str(x.get("nome") or "").strip().split() or [""])[0][:30],
            "telefone": fone,
            "whatsapp_ok": bool(ob.get("whatsapp_ok")),
            "criada_em": _iso(x.get("criada_em")) or _iso(x.get("data_cadastro")),
            "plano": plano,
            "assinou": bool(x.get("assinou")) or plano in ("pro", "ativo"),
            "checkout_em": _iso(x.get("checkout_em")),
            "planos_em": _iso(x.get("planos_em")),
            "propostas": int(x.get("propostas") or 0),
            "dias_uso": int(x.get("dias_uso") or 0),
            "usou": {"clientes": int(x.get("clientes") or 0), "pdf": bool(x.get("pdf")), "financeiro": int(x.get("financeiro") or 0),
                     "agenda": int(x.get("agenda") or 0), "pos": int(x.get("pos") or 0)},
            "ultimo_acesso": _iso(x.get("ultimo_acesso")),
        })
    return saida
