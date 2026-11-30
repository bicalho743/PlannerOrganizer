"""
Nova proposta em passos do APP (mesma conta do site, utils/nova_proposta.py, sem Streamlit).

O app manda o estado da proposta (o mesmo formato do site) e o servidor:
- devolve as opções (ambientes, cômodos, materiais, complexidade, sinal padrão);
- calcula o preço com pr.orcamento_completo e monta a descrição com propostas_dados.montar_descricao;
- grava a proposta em aberto (como nova_proposta.salvar).
"""
from datetime import date, timedelta

from utils import precificacao as pr
from utils import propostas_dados as dados

AMBIENTES = {k: v for k, v in pr.AMBIENTES_PADRAO.items() if k != "Mudança (por cômodo)"}


def _f(v, padrao=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return padrao


def _i(v):
    return int(round(_f(v)))


def normalizar(o):
    """Estado vindo do app, com padrões e tipos seguros."""
    o = dict(o or {})
    tipo = o.get("tipo") if o.get("tipo") in pr.TIPOS_SERVICO else "organizacao"
    return {
        "tipo": tipo,
        "amb": {str(k): _i(v) for k, v in (o.get("amb") or {}).items() if _i(v) > 0},
        "amb_horas": {str(k): _f(v) for k, v in (o.get("amb_horas") or {}).items() if _f(v) > 0},
        "complexidade": o.get("complexidade") if o.get("complexidade") in pr.COMPLEXIDADE else "Média",
        "modo": o.get("modo") if o.get("modo") in ("total", "comodo", "area") else "comodo",
        "caixas_total": _i(o.get("caixas_total")),
        "comodos": {str(k): _i(v) for k, v in (o.get("comodos") or {}).items() if _i(v) > 0},
        "m2": _f(o.get("m2")),
        "mats": {str(k): _i(v) for k, v in (o.get("mats") or {}).items() if _i(v) > 0},
        "obs": str(o.get("obs") or "")[:2000],
        "assist": max(_i(o.get("assist")), 0),
        "dias_assist": max(_i(o.get("dias_assist")), 0),
        "km": max(_f(o.get("km")), 0.0),
        "outros": max(_f(o.get("outros")), 0.0),
        "sinal_pct": None if o.get("sinal_pct") in (None, "") else min(max(_f(o.get("sinal_pct")), 0.0), 100.0),
        "valor_final": _f(o.get("valor_final")) or None,
        "data_inicio": o.get("data_inicio") or None,
    }


def opcoes(p):
    return {
        "tipos": [{"id": k, "nome": v[0], "sub": v[1]} for k, v in pr.TIPOS_SERVICO.items()],
        "ambientes": [{"nome": k, "horas": v} for k, v in AMBIENTES.items()],
        "complexidade": list(pr.COMPLEXIDADE),
        "comodos": [{"nome": k, "caixas": v} for k, v in pr.CAIXAS_POR_COMODO.items()],
        "materiais": [{"nome": m.get("nome"), "preco": _f(m.get("preco")), "unidade": m.get("unidade") or ""}
                      for m in pr.materiais(p) if m.get("nome")],
        "sinal_pct": _f(p.get("sinal_pct")),
        "valor_hora_assistente": _f(p.get("valor_hora_assistente")),
        "km_valor": _f(p.get("km_valor")),
    }


def _antigo_pos(o):
    """App até a 1.0.23: pós-mudança vinha por caixas (sem ambientes). Continua valendo para quem não atualizou."""
    return o["tipo"] == "pos" and not o["amb"] and (o["caixas_total"] or o["comodos"] or o["m2"])


def _caixas(o):
    if pr.por_ambientes(o["tipo"]) and not _antigo_pos(o):
        return 0
    if o["modo"] == "total":
        return o["caixas_total"]
    if o["modo"] == "area":
        return pr.caixas_por_area(o["m2"])
    return int(sum(o["comodos"].values()))


def _itens(o):
    if pr.por_ambientes(o["tipo"]) and not _antigo_pos(o):
        return list(o["amb"].items())
    if o["modo"] == "comodo":
        return list(o["comodos"].items())
    return []


def _materiais(o, p):
    lista = []
    for m in pr.materiais(p):
        q = o["mats"].get(m.get("nome"))
        if q:
            lista.append((m["nome"], q, _f(m.get("preco"))))
    return lista


def calcular(o, p):
    o = normalizar(o)
    horas = 0.0
    if pr.por_ambientes(o["tipo"]):
        horas = sum((o["amb_horas"].get(n) or AMBIENTES.get(n, 3.0)) * q for n, q in o["amb"].items())
    mats = _materiais(o, p)
    r = pr.orcamento_completo(p, o["tipo"], horas_ambientes=horas, caixas=_caixas(o),
                              complexidade=pr.COMPLEXIDADE.get(o["complexidade"], 1.0), assistentes=o["assist"],
                              km=o["km"], outros=o["outros"], materiais_escolhidos=mats,
                              dias_assistente=o["dias_assist"] or None)
    valor = float(o["valor_final"] or r["total"])
    sinal_pct = o["sinal_pct"] if o["sinal_pct"] is not None else _f(p.get("sinal_pct"))
    desc = dados.montar_descricao(o["tipo"], _itens(o), _caixas(o), r["dias"], o["assist"],
                                  [n for n, _, _ in mats], o["obs"], True)
    return {
        "total_calculado": round(float(r["total"]), 2), "minimo": round(float(r["minimo"]), 2),
        "valor": round(valor, 2), "abaixo_do_minimo": valor < float(r["minimo"]) - 0.5,
        "sinal_pct": sinal_pct, "sinal": round(valor * sinal_pct / 100, 2),
        "dias": int(r["dias"] or 0), "horas": round(float(r["horas"]), 1), "caixas": int(r["caixas"]),
        "fica_para_voce": round(float(r["fica_para_voce"]), 2), "assistente": round(float(r["assistente"]), 2),
        "materiais": round(float(r["materiais"]), 2), "deslocamento": round(float(r["deslocamento"]), 2),
        "tipo_nome": pr.TIPOS_SERVICO[o["tipo"]][0], "descricao": desc,
    }


def salvar(db, cliente_id, o, p):
    """Grava a proposta em aberto (igual a nova_proposta.salvar do site). Devolve {id, numero}."""
    from utils.proposta_status import STATUS_EM_ABERTO
    from utils.visual import hoje
    o = normalizar(o)
    c = calcular(o, p)
    dias = max(c["dias"], 1)
    ini = None
    if o["data_inicio"]:
        try:
            ini = date.fromisoformat(str(o["data_inicio"])[:10])
        except ValueError:
            ini = None
    campos = dict(descricao=c["descricao"], valor=c["valor"], tipo_proposta=c["tipo_nome"], previsao_dias=dias)
    pid = db.add_proposta(cliente_id=int(cliente_id), status=STATUS_EM_ABERTO, data_inicio=ini,
                          data_fim=(ini + timedelta(days=dias - 1)) if ini else None,
                          gerar_transacoes_automaticas=False, **campos)
    if not pid:
        raise RuntimeError("Não foi possível salvar a proposta.")
    pid = int(pid)
    db.update_proposta(pid, data_proposta=hoje(), **({"sinal": c["sinal"]} if c["sinal"] > 0 else {}))
    dados.marcar(db, pid, "Rascunho", "Proposta criada no app")
    if o["obs"].strip():
        dados.marcar(db, pid, dados.VISITA, o["obs"].strip(), substituir=True)
    numero = pid
    try:
        db.invalidar_cache()
        prop = db.get_propostas()
        numero = int(prop[prop["id"] == pid].iloc[0]["numero"])
    except Exception:
        pass
    return {"id": pid, "numero": numero, **c}
