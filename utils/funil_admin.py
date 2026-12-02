"""
Funil do Planner para o OpenBot e o Hub: GET /admin/funil?dias=N (api/router.py). Só leitura e só TOTAIS:
nunca devolve e-mail, telefone, nome nem id de conta.

De onde vem cada número (nada é estimado; o que o banco não guarda volta null e entra em `nao_medido`):
- cadastros ............ dia de Brasília do evento conta_criada (horário exato); sem ele, perfis.data_cadastro
                          (só a data, gravada no relógio do servidor, UTC)
- origem ............... perfis.origem_cadastro (JSON com utm_source/medium/campaign/content)
- canal app × site ..... eventos_funil "conta_criada" (canal); contas antigas sem o evento = "desconhecido"
- precificação salva ... perfis.precificacao preenchido (a data em que salvou não é guardada)
- 1º cliente ........... existe linha em clientes
- 1ª proposta .......... existe linha em propostas
- 1º PDF de proposta ... eventos_funil "primeiro_pdf"
- viu os planos ........ eventos_funil "planos_vistos"
- em teste / teste terminado sem assinar: as mesmas regras do app (utils/trial, dias do convite)
- assinou .............. perfis.plano pro/ativo, por perfis.assinatura_origem (stripe, google, apple)
- cancelou ............. perfis.plano = cancelado
- mediana até o 1º PDF . de eventos_funil "conta_criada" até "primeiro_pdf" (só contas com os dois horários)
"""
import json
import statistics
from datetime import date, datetime, timedelta

from sqlalchemy import text

VERSAO = "2"
MEDIDO_DESDE = "2026-11-30"   # acessos por dia, 1ª precificação, plano da assinatura e estorno
FUSO = "America/Sao_Paulo"
NAO_MEDIDO: list = []   # desde a versão 2 tudo é medido, mas só a partir de MEDIDO_DESDE (ver "medido_desde")
CAMPOS_NOVOS = ["voltou_em_outro_dia_ate_7_dias", "assinaram_por_plano", "estornaram", "mediana_horas.ate_1a_precificacao"]


def _origem(txt):
    try:
        o = json.loads(txt) if txt else {}
    except (TypeError, ValueError):
        o = {}
    o = o if isinstance(o, dict) else {}
    campos = ("utm_source", "utm_medium", "utm_campaign", "utm_content")
    valores = tuple((str(o.get(k) or "").strip().lower()[:80] or None) for k in campos)
    return dict(zip(campos, valores)) if any(valores) else None


def carregar(engine, desde: date, ate: date):
    """Linhas por conta (uso interno; o id nunca sai daqui)."""
    from utils import funil
    funil.criar_tabela(engine)
    with engine.begin() as c:
        c.execute(text("CREATE TABLE IF NOT EXISTS acessos_diarios (usuario_id TEXT NOT NULL, dia DATE NOT NULL, "
                       "canal TEXT, PRIMARY KEY (usuario_id, dia))"))
    with engine.connect() as c:
        return [dict(r) for r in c.execute(text(
            "SELECT p.usuario_id, lower(coalesce(p.email, '')) AS email, p.data_cadastro, p.plano, p.role, p.onboarding, "
            " p.assinatura_origem, p.origem_cadastro, (coalesce(p.precificacao, '') NOT IN ('', '{}', 'null')) AS precificacao, "
            " (SELECT canal FROM eventos_funil e WHERE e.usuario_id = p.usuario_id AND e.nome = 'conta_criada') AS canal, "
            " (SELECT criado_em FROM eventos_funil e WHERE e.usuario_id = p.usuario_id AND e.nome = 'conta_criada') AS criada_em, "
            " (SELECT criado_em FROM eventos_funil e WHERE e.usuario_id = p.usuario_id AND e.nome = 'primeiro_pdf') AS pdf_em, "
            " EXISTS (SELECT 1 FROM eventos_funil e WHERE e.usuario_id = p.usuario_id AND e.nome = 'planos_vistos') AS planos, "
            " (SELECT criado_em FROM eventos_funil e WHERE e.usuario_id = p.usuario_id AND e.nome = 'primeira_precificacao') AS precif_em, "
            " (SELECT canal FROM eventos_funil e WHERE e.usuario_id = p.usuario_id AND e.nome = 'assinou') AS assinou_canal, "
            " EXISTS (SELECT 1 FROM eventos_funil e WHERE e.usuario_id = p.usuario_id AND e.nome = 'estornou') AS estornou, "
            " (SELECT array_agg(a.dia) FROM acessos_diarios a WHERE a.usuario_id = p.usuario_id) AS acessos, "
            " EXISTS (SELECT 1 FROM clientes x WHERE x.usuario_id = p.usuario_id) AS cliente, "
            " EXISTS (SELECT 1 FROM propostas x WHERE x.usuario_id = p.usuario_id) AS proposta "
            "FROM perfis p WHERE p.data_cadastro >= :d AND p.data_cadastro <= :a"),
            {"d": desde - timedelta(days=1), "a": ate + timedelta(days=1)}).mappings().all()]


def dia_br(linha):
    """Dia do cadastro em Brasília: pelo horário do evento conta_criada (UTC no banco), senão a data gravada."""
    c = linha.get("criada_em")
    if isinstance(c, datetime):
        return (c - timedelta(hours=3)).date()
    d = linha.get("data_cadastro")
    return d.date() if isinstance(d, datetime) else d


def _situacao(linha, dias_trial_de):
    from utils.trial import is_pro, trial_expirado
    perfil = {"plano": linha.get("plano"), "role": linha.get("role"), "email": linha.get("email"),
              "data_cadastro": linha.get("data_cadastro")}
    if is_pro(perfil):
        from utils.plano_gratis import marcada
        # teste com cartão (utils/plano_gratis.py): só vira assinatura no primeiro pagamento
        return "em_teste" if marcada(linha.get("onboarding")) and not linha.get("assinou_canal") else "assinou"
    if (linha.get("plano") or "").lower() == "cancelado":
        return "cancelou"
    return "teste_terminado" if trial_expirado(perfil, dias_trial_de(linha["usuario_id"])) else "em_teste"


def _voltou(x):
    """Entrou de novo em outro dia, até 7 dias depois do cadastro (None se a conta é de antes da medição)."""
    d = dia_br(x)
    if not d or d.isoformat() < MEDIDO_DESDE:
        return None
    return any(d < a <= d + timedelta(days=7) for a in (x.get("acessos") or []))


def _contar(linhas, sit):
    assinaram = [x for x in linhas if sit[id(x)] == "assinou"]
    por_plano = {}
    for x in assinaram:
        canal = x.get("assinou_canal") or ""
        plano = canal.split(":", 1)[1] if ":" in canal else ("sem_registro" if not canal else canal)
        por_plano[plano] = por_plano.get(plano, 0) + 1
    origens = {"stripe": 0, "google": 0, "apple": 0, "outra": 0}
    for x in assinaram:
        o = (x.get("assinatura_origem") or "").lower()
        origens[o if o in origens else "outra"] += 1
    return {
        "cadastros": len(linhas),
        "ativacao": {
            "precificacao_salva": sum(1 for x in linhas if x["precificacao"]),
            "primeiro_cliente": sum(1 for x in linhas if x["cliente"]),
            "primeira_proposta": sum(1 for x in linhas if x["proposta"]),
            "primeiro_pdf_proposta": sum(1 for x in linhas if x["pdf_em"]),
            "voltou_em_outro_dia_ate_7_dias": sum(1 for x in linhas if _voltou(x)),
            "contas_medidas_para_voltar": sum(1 for x in linhas if _voltou(x) is not None),
        },
        "teste_e_pagamento": {
            "em_teste": sum(1 for x in linhas if sit[id(x)] == "em_teste"),
            "teste_terminado_sem_assinar": sum(1 for x in linhas if sit[id(x)] == "teste_terminado"),
            "viram_planos": sum(1 for x in linhas if x["planos"]),
            "assinaram": len(assinaram),
            "assinaram_por_origem": origens,
            "assinaram_por_plano": por_plano,
            "cancelaram": sum(1 for x in linhas if sit[id(x)] == "cancelou"),
            "estornaram": sum(1 for x in linhas if x.get("estornou")),
        },
    }


def _mediana_horas(linhas, campo="pdf_em"):
    horas = [(x[campo] - x["criada_em"]).total_seconds() / 3600 for x in linhas
             if isinstance(x.get(campo), datetime) and isinstance(x.get("criada_em"), datetime)
             and x[campo] >= x["criada_em"]]
    return {"valor": round(statistics.median(horas), 1), "contas_com_dado": len(horas)} if horas else \
        {"valor": None, "contas_com_dado": 0}


def montar(linhas, dias: int, hoje: date, excluir=(), dias_trial_de=lambda uid: 7, agora: datetime = None):
    """Resposta da rota: totais do período, por dia, por origem e por canal. Sem dado pessoal."""
    excluir = {e.strip().lower() for e in excluir if e and e.strip()}
    desde = hoje - timedelta(days=dias - 1)
    linhas = [x for x in linhas if (x.get("email") or "").lower() not in excluir and desde <= (dia_br(x) or hoje) <= hoje]
    sit = {id(x): _situacao(x, dias_trial_de) for x in linhas}

    por_dia = []
    for i in range(dias):
        d = desde + timedelta(days=i)
        grupo = [x for x in linhas if dia_br(x) == d]
        por_dia.append({"data": d.isoformat(), **_contar(grupo, sit)})

    grupos = {}
    for x in linhas:
        o = _origem(x.get("origem_cadastro"))
        chave = tuple(o.values()) if o else None
        grupos.setdefault(chave, []).append(x)
    por_origem = []
    for chave, g in sorted(grupos.items(), key=lambda kv: -len(kv[1])):
        rot = dict(zip(("utm_source", "utm_medium", "utm_campaign", "utm_content"), chave)) if chave else {"sem_origem": True}
        c = _contar(g, sit)
        por_origem.append({**rot, "cadastros": c["cadastros"], "primeira_proposta": c["ativacao"]["primeira_proposta"],
                           "primeiro_pdf_proposta": c["ativacao"]["primeiro_pdf_proposta"],
                           "assinaram": c["teste_e_pagamento"]["assinaram"]})

    por_canal = {}
    for nome in ("app", "site", "desconhecido"):
        g = [x for x in linhas if (x.get("canal") or "desconhecido") == nome]
        c = _contar(g, sit)
        por_canal[nome] = {"cadastros": c["cadastros"], "primeira_proposta": c["ativacao"]["primeira_proposta"],
                           "assinaram": c["teste_e_pagamento"]["assinaram"]}

    return {
        "versao": VERSAO,
        "gerado_em": (agora or datetime.now()).isoformat(timespec="seconds"),
        "fuso": FUSO,
        "periodo": {"dias": dias, "de": desde.isoformat(), "ate": hoje.isoformat()},
        "total": {**_contar(linhas, sit),
                  "mediana_horas": {"ate_1a_precificacao": _mediana_horas(linhas, "precif_em"),
                                   "ate_1o_pdf_proposta": _mediana_horas(linhas)}},
        "por_dia": por_dia,
        "por_origem": por_origem,
        "por_canal": por_canal,
        "nao_medido": NAO_MEDIDO,
        "medido_desde": {c: MEDIDO_DESDE for c in CAMPOS_NOVOS},
    }
