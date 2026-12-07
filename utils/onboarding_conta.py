"""
Contas do onboarding "Seu primeiro orçamento em 3 minutos", sem Streamlit: usadas pelo site
(utils/onboarding_novo.py) e pelo app (API /onboarding/calcular e /onboarding/concluir), para os dois darem o
mesmo preço e gravarem a mesma coisa na conta nova.

O rascunho `o` tem: nome, empresa, renda, dias, horas, formal (mei|simples|nao), tipo (organizacao|pre|pos),
amb {ambiente: quantidade}, assist, cliente, tel_cliente, valor (None = o sugerido), sinal_pct, cor (nome em CORES),
whatsapp, ok_whats.

assist_hora (site e app 1.0.25 em diante): quanto a assistente recebe por hora. Com ele, a assistente é cobrada À PARTE: o preço da
personal fica inteiro (como se fosse sozinha) e as horas das assistentes somam por cima, sem margem. Sem ele (app até a
1.0.24) vale a conta anterior, em que as horas da personal são divididas.
"""
import math
from datetime import date

from utils import precificacao as pr

CORES = {"Verde": "#2F7D57", "Ameixa": "#5B4B8A", "Azul-marinho": "#0D1B2A", "Rosa": "#B5546A",
         "Dourado": "#B8943D", "Azul": "#3D6BB3"}
AMB_ORGANIZACAO = ["Cozinha", "Closet / guarda-roupa", "Quarto de casal", "Quarto infantil", "Banheiro",
                   "Área de serviço", "Despensa", "Home office", "Sala / estante"]
COMODOS_MUDANCA = ["Cozinha", "Sala", "Quarto de casal", "Quarto infantil", "Banheiro", "Área de serviço",
                   "Escritório"]
TIPOS = {"organizacao": "Organização", "pre": "Pré-mudança", "pos": "Pós-mudança"}
por_ambientes = pr.por_ambientes
FORMAIS = {"mei": "MEI", "simples": "Simples Nacional", "nao": "Ainda não sou formalizada"}
CLIENTE_EXEMPLO = "Cliente de exemplo"
# "Já tenho o meu preço": ela escolhe como cobra e o valor só tocando (sem digitar)
COBRA = {"hora": "Por hora", "diaria": "Por diária"}
PRECOS_RAPIDOS = {"hora": [50, 60, 80, 100, 120, 150], "diaria": [300, 400, 500, 600, 800, 1000]}
ASSIST_HORA = 30.0   # R$ por hora da assistente, ajustável no app
PRECO_LIMITES = {"hora": (20, 500, 5), "diaria": (100, 3000, 50)}   # mínimo, máximo, passo do − / +


def novo():
    return {"passo": "inicio", "nome": "", "empresa": "", "renda": pr.PADROES["renda_desejada"],
            "dias": int(pr.PADROES["dias_mes"]), "horas": float(pr.PADROES["horas_dia"]), "formal": "mei",
            "tipo": "organizacao", "amb": {}, "assist": 0, "assist_hora": ASSIST_HORA, "cliente": "", "tel_cliente": "", "valor": None,
            "sinal_pct": 20, "cor": "Verde", "whatsapp": "", "ok_whats": False, "email": "",
            "modo": "calcular", "cobra": "hora", "preco": 0, "amb_horas": {}}


def _f(v, padrao=0.0, lo=None, hi=None):
    try:
        x = float(v)
    except (TypeError, ValueError):
        x = padrao
    if x != x:   # NaN
        x = padrao
    if lo is not None:
        x = max(lo, x)
    if hi is not None:
        x = min(hi, x)
    return x


def normalizar(dados):
    """Rascunho vindo de fora (app), com tipos e limites seguros."""
    d = dict(dados or {})
    o = novo()
    o["nome"] = str(d.get("nome") or "").strip()[:80]
    o["empresa"] = str(d.get("empresa") or "").strip()[:120]
    o["renda"] = _f(d.get("renda"), o["renda"], 500, 100000)
    o["dias"] = int(_f(d.get("dias"), o["dias"], 1, 31))
    o["horas"] = _f(d.get("horas"), o["horas"], 1, 14)
    o["formal"] = d.get("formal") if d.get("formal") in FORMAIS else "mei"
    o["tipo"] = d.get("tipo") if d.get("tipo") in TIPOS else "organizacao"
    lista = AMB_ORGANIZACAO if por_ambientes(o["tipo"]) else COMODOS_MUDANCA
    o["amb"] = {a: int(_f(q, 0, 0, 9)) for a, q in (d.get("amb") or {}).items() if a in lista and _f(q, 0) > 0}
    # horas de cada ambiente ajustadas por ela (− / + de 1 h); sem ajuste vale o padrão da Precificação
    o["amb_horas"] = {a: float(int(_f(h, 0, 1, 16))) for a, h in (d.get("amb_horas") or {}).items()
                      if a in lista and _f(h, 0) > 0 and int(_f(h, 0, 1, 16)) != horas_padrao(o["tipo"], a)}
    o["assist"] = int(_f(d.get("assist"), 0, 0, 10))
    o["assist_hora"] = _f(d.get("assist_hora"), ASSIST_HORA, 5, 500) if d.get("assist_hora") is not None else None
    o["cliente"] = str(d.get("cliente") or "").strip()[:120]
    o["tel_cliente"] = str(d.get("tel_cliente") or "").strip()[:30]
    v = _f(d.get("valor"), 0, 0, 500000)
    o["valor"] = v or None
    o["sinal_pct"] = int(_f(d.get("sinal_pct"), 20, 0, 100))
    o["cor"] = d.get("cor") if d.get("cor") in CORES else "Verde"
    o["whatsapp"] = str(d.get("whatsapp") or "").strip()[:30]
    o["ok_whats"] = bool(d.get("ok_whats"))
    o["modo"] = d.get("modo") if d.get("modo") in ("calcular", "meu") else "calcular"
    o["cobra"] = d.get("cobra") if d.get("cobra") in COBRA else "hora"
    lo, hi, _ = PRECO_LIMITES[o["cobra"]]
    o["preco"] = _f(d.get("preco"), 0, 0, hi)
    if o["modo"] == "meu":
        o["preco"] = max(o["preco"], lo) if o["preco"] else PRECOS_RAPIDOS[o["cobra"]][2]
    return o


def hora_dela(o):
    """Modo "Já tenho o meu preço": o valor da hora que ela já cobra (a diária vira hora pelas horas do dia)."""
    if o.get("modo") != "meu" or not o.get("preco"):
        return None
    return float(o["preco"]) / (float(o["horas"] or 1) if o.get("cobra") == "diaria" else 1.0)


def parametros(o):
    """Números da Precificação a partir das respostas (os custos fixos ficam nos padrões)."""
    p = dict(pr.PADROES)
    p["renda_desejada"] = float(o["renda"] or 0)
    p["dias_mes"] = int(o["dias"] or 1)
    p["horas_dia"] = float(o["horas"] or 1)
    p["imposto_pct"] = 0.0 if o["formal"] in ("mei", "nao") else 6.0
    p["custo_impostos_fixos"] = pr.PADROES["custo_impostos_fixos"] if o["formal"] == "mei" else 0.0
    if o.get("assist_hora"):
        p["valor_hora_assistente"] = float(o["assist_hora"])
    if o.get("sinal_pct") is not None:   # o sinal escolhido nas boas-vindas vale também na Precificação e nas próximas propostas
        p["sinal_pct"] = float(o["sinal_pct"])
    h = hora_dela(o)
    if h:
        # o preço dela manda: a renda do mês é a que faz a "hora sugerida" da Precificação ser exatamente a hora dela
        # (assim a proposta, a Precificação e as próximas propostas usam o mesmo valor)
        fator = (1 - p["imposto_pct"] / 100) / (1 + float(p["margem_pct"]) / 100)
        p["renda_desejada"] = round(max(0.0, h * fator * pr.horas_vendidas(p) - pr.custos_fixos(p)), 2)
    return p


def horas_padrao(tipo, ambiente):
    """Horas de trabalho de um ambiente (as da Precificação); na mudança, por cômodo."""
    if por_ambientes(tipo):
        return pr.AMBIENTES_PADRAO.get(ambiente, 3.0)
    return pr.AMBIENTES_PADRAO["Mudança (por cômodo)"]


def horas_de(o, ambiente):
    return float((o.get("amb_horas") or {}).get(ambiente) or horas_padrao(o["tipo"], ambiente))


def horas_do_orcamento(o):
    return sum(horas_de(o, a) * q for a, q in o["amb"].items() if q)


def orcamento(o):
    p = parametros(o)
    h = horas_do_orcamento(o)
    if h <= 0:
        return None
    r = pr.preco_projeto(p, h, 1.0, o["assist"])
    if o["assist"] and o.get("assist_hora"):
        return _assistente_a_parte(o, p, h, r)
    r["sugerido"] = math.ceil(r["preco_sugerido"] / 10) * 10
    # a parte das assistentes (com margem e imposto, como na Precificação)
    fator = (1 + float(p["margem_pct"]) / 100) / max(1 - float(p["imposto_pct"]) / 100, 0.01)
    r["equipe_preco"] = r["custo_equipe"] * fator
    if hora_dela(o) and o.get("cobra") == "diaria":
        # quem cobra por diária: diária × dias inteiros, mais as assistentes
        r["dias_cobrados"] = max(1, math.ceil(r["dias_no_local"] - 1e-9))
        r["sugerido"] = math.ceil((float(o["preco"]) * r["dias_cobrados"] + r["equipe_preco"]) / 10) * 10
    return r


def _assistente_a_parte(o, p, h, r):
    """O preço da personal inteiro (o mesmo de quando vai sozinha) + horas das assistentes × valor da hora delas."""
    so = orcamento({**o, "assist": 0})
    seu = round(float(so["preco_sugerido"]), 2) if hora_dela(o) and o.get("cobra") != "diaria" else float(so["sugerido"])
    equipe = round(r["custo_equipe"], 2)
    r["seu_preco"], r["equipe_preco"] = seu, equipe
    r["sugerido"] = r["preco_sugerido"] = round(seu + equipe, 2)
    r["preco_minimo"] = so["preco_minimo"] + equipe
    r["imposto"] = r["sugerido"] * float(p["imposto_pct"]) / 100
    r["lucro"] = r["sugerido"] - r["imposto"] - equipe
    if so.get("dias_cobrados"):
        r["dias_cobrados"] = so["dias_cobrados"]
    return r


def descricao(o):
    itens = ", ".join(f"{a} ({q})" if q > 1 else a for a, q in o["amb"].items() if q)
    r = orcamento(o) or {}
    dias = r.get("dias_no_local") or 0
    n = int(o["assist"] or 0)
    equipe = f"com {n} assistente{'s' if n > 1 else ''}" if n else "atendimento individual"
    base = TIPOS[o["tipo"]] + (" de " + itens if por_ambientes(o["tipo"]) and itens else
                               (": " + itens if itens else ""))
    return f"{base}. Prazo estimado: {max(1, math.ceil(dias))} dia(s), {equipe}."


def brl(v):
    return ("R$ " + f"{float(v or 0):,.2f}").replace(",", "X").replace(".", ",").replace("X", ".").replace(",00", "")


def valor(o):
    r = orcamento(o)
    return float(o["valor"]) if o.get("valor") else float((r or {}).get("sugerido") or 0)


def calcular(o):
    """Tudo o que as telas mostram: a hora (passo 2) e o orçamento (passo 3), para o app."""
    p = parametros(o)
    hora = pr.hora_sugerida(p)
    r = orcamento(o)
    lista = AMB_ORGANIZACAO if por_ambientes(o["tipo"]) else COMODOS_MUDANCA
    out = {"horas_por_ambiente": {a: horas_de(o, a) for a in lista}, "hora": round(hora), "diaria": round(hora * p["horas_dia"]), "hora_minima": round(pr.hora_minima(p)),
           "orcamento": None, "modo": o.get("modo"), "renda": round(p["renda_desejada"])}
    if r:
        v = valor(o)
        out["orcamento"] = {"sugerido": float(r["sugerido"]), "minimo": round(float(r["preco_minimo"]), 2),
                            "dias": max(1, math.ceil(r["dias_no_local"])), "pessoas": int(r["pessoas"]),
                            "fica_para_voce": round(float(r["lucro"]), 2), "valor": v,
                            "sinal": round(v * o["sinal_pct"] / 100, 2), "descricao": descricao(o),
                            "suas_horas": round(float(r["suas_horas"]), 1), "equipe": round(float(r["equipe_preco"]), 2),
                            "dias_cobrados": r.get("dias_cobrados"), "horas_total": round(float(r["horas_trabalho"]), 1),
                            "horas_dia": float(p["horas_dia"]), "seu_preco": r.get("seu_preco", float(r["sugerido"])),
                            "horas_equipe": round(float(r["horas_assistentes"]), 1)}
    return out


def gravar(db, o, origem, cartao=False):
    """cartao=True: conta da regra "cartão depois da proposta" (Plano Grátis, utils/plano_gratis.py).

    Grava o rascunho na conta recém-criada: Precificação, perfil (nome, negócio, WhatsApp, cor, regime), a cliente
    e a proposta "Em aberto". Devolve o resumo para a tela de parabéns, ou None se a conta já tem propostas
    (conta antiga: não mistura o rascunho com os dados dela)."""
    try:
        if not db.get_propostas().empty:
            return None
    except Exception:
        pass
    resumo = {"nome": (o.get("nome") or "").strip(), "empresa": (o.get("empresa") or "").strip(),
              "cliente": o.get("cliente") or CLIENTE_EXEMPLO, "valor": valor(o)}
    try:
        db.salvar_precificacao({k: v for k, v in parametros(o).items() if k in pr.PADROES})
        resumo["hora"] = round(pr.hora_sugerida(parametros(o)))
    except Exception as e:
        print(f"[onboarding] precificação: {e}", flush=True)
    try:
        # sem nome de empresa (pulou), a proposta sai com o nome dela: sem isso ficaria o padrão "Planner Organiza"
        perfil = {"nome": resumo["nome"], "empresa": resumo["empresa"] or resumo["nome"],
                  "cor_principal": CORES.get(o.get("cor"), "#2F7D57")}
        if (o.get("whatsapp") or "").strip():
            perfil["telefone"] = o["whatsapp"].strip()
        db.salvar_perfil_usuario({k: v for k, v in perfil.items() if v})
        if o.get("formal") == "mei":
            db.salvar_regime("MEI")
        elif o.get("formal") == "simples":
            db.salvar_regime("Simples Nacional")
    except Exception as e:
        print(f"[onboarding] perfil: {e}", flush=True)
    try:
        from utils.proposta_status import STATUS_EM_ABERTO
        cli = db.add_cliente(nome=(o.get("cliente") or CLIENTE_EXEMPLO).strip(),
                             telefone=(o.get("tel_cliente") or "").strip() or None, origem_cliente=None)
        r = orcamento(o) or {}
        pid = db.add_proposta(cliente_id=cli, descricao=descricao(o), valor=valor(o), status=STATUS_EM_ABERTO,
                              tipo_proposta=TIPOS.get(o.get("tipo"), "Organização"),
                              previsao_dias=max(1, math.ceil(r.get("dias_no_local") or 1)),
                              gerar_transacoes_automaticas=False)
        sinal = round(valor(o) * int(o.get("sinal_pct") or 0) / 100, 2)
        if pid:   # data de hoje (o padrão do modelo é a data em que o servidor subiu)
            from utils.visual import hoje
            db.update_proposta(pid, data_proposta=hoje(), **({"sinal": sinal} if sinal > 0 else {}))
        resumo["proposta_id"] = int(pid) if pid else None
        resumo["sinal"] = sinal
        resumo["numero"] = None
        try:
            db.invalidar_cache()
            prop = db.get_propostas()
            resumo["numero"] = int(prop[prop["id"] == int(pid)].iloc[0]["numero"])
        except Exception:
            pass
    except Exception as e:
        print(f"[onboarding] proposta: {e}", flush=True)
    try:
        db.salvar_onboarding({"formal": o.get("formal"), "origem": origem, "respondido": date.today().isoformat(),
                              "passos": "ativo", "whatsapp_ok": bool(o.get("ok_whats")),
                              **({"cartao": True} if cartao and resumo.get("proposta_id") else {})})
        resumo["plano_gratis"] = bool(cartao and resumo.get("proposta_id"))
        db.marcar_tutorial_visto()
    except Exception as e:
        print(f"[onboarding] marcar: {e}", flush=True)
    r = orcamento(o) or {}
    resumo.update({"tel_cliente": o.get("tel_cliente"), "cor": o.get("cor"),
                   "cor_hex": CORES.get(o.get("cor"), "#2F7D57"), "whatsapp": o.get("whatsapp"),
                   "tipo": TIPOS.get(o.get("tipo"), "Organização"), "descricao": descricao(o),
                   "dias": max(1, math.ceil(r.get("dias_no_local") or 1)) if r else 1,
                   "sinal_pct": int(o.get("sinal_pct") or 0)})
    return resumo


def previa_png(o, largura=900):
    """Imagem da proposta de verdade (1ª página do PDF) ANTES de a conta existir: mesmo desenho do PDF que a
    cliente recebe, com a cor, o negócio e o WhatsApp dela. Nada é gravado."""
    import os
    import tempfile
    from utils.pdf_proposta import condicoes, gerar_pdf_proposta
    from utils.pdf_imagem import primeira_pagina_png
    from utils.visual import hoje
    v = valor(o)
    tipo = TIPOS.get(o.get("tipo"), "Organização")
    r = orcamento(o) or {}
    dias = max(1, math.ceil(r.get("dias_no_local") or 1))
    n = int(o.get("assist") or 0)
    subs = {"Pré-mudança": "Embalar e organizar a mudança", "Pós-mudança": "Desembalar e organizar a casa nova",
            "Organização": "Organização dos ambientes da casa"}
    # o mesmo que utils/propostas_helper monta para o PDF da proposta gravada
    dados = {"numero": 1, "cliente": (o.get("cliente") or "").strip() or CLIENTE_EXEMPLO, "tipo": tipo,
             "subtitulo": subs.get(tipo, ""), "prazo": f"{dias} dia{'s' if dias > 1 else ''}", "inicio": "",
             "data": hoje(), "descricao": descricao(o), "itens": [(f"Serviço de {tipo.lower()}", "", v)], "total": v,
             "sinal": round(v * int(o.get("sinal_pct") or 0) / 100, 2), "sinal_pago": False, "condicoes": condicoes(None),
             "equipe": f"você + {n} assistente{'s' if n > 1 else ''}" if n else ""}
    perfil = {"empresa": (o.get("empresa") or o.get("nome") or "Seu negócio").strip(), "nome": (o.get("nome") or "").strip(),
              "cor_principal": CORES.get(o.get("cor"), "#2F7D57"), "telefone": (o.get("whatsapp") or "").strip(), "email": ""}
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
        caminho = tmp.name
    try:
        gerar_pdf_proposta(dados, caminho, perfil=perfil)
        return primeira_pagina_png(caminho, largura)
    finally:
        try:
            os.remove(caminho)
        except OSError:
            pass
