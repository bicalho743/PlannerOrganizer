"""Nova proposta em passos do app: mesma conta e mesma descrição do site."""
from utils import orcamento_app as oa
from utils import precificacao as pr


def _p():
    return dict(pr.PADROES)


def test_organizacao_igual_ao_orcamento_completo():
    p = _p()
    c = oa.calcular({"tipo": "organizacao", "amb": {"Cozinha": 1, "Closet / guarda-roupa": 2}, "assist": 1}, p)
    r = pr.orcamento_completo(p, "organizacao", horas_ambientes=6 + 2 * 5, assistentes=1)
    assert c["total_calculado"] == round(r["total"], 2) and c["dias"] == r["dias"]
    assert c["descricao"].startswith("Organização de Cozinha, Closet / guarda-roupa (2).")


def test_mudanca_por_comodo_e_materiais():
    p = _p()
    mat = pr.materiais(p)[0]["nome"]
    c = oa.calcular({"tipo": "pre", "modo": "comodo", "comodos": {"Cozinha": 12, "Sala": 8}, "mats": {mat: 10}}, p)
    assert c["caixas"] == 20 and c["materiais"] > 0
    assert "Pré-mudança" in c["descricao"] and "20 caixas" in c["descricao"]


def test_valor_final_abaixo_do_minimo_e_sinal():
    p = _p()
    c = oa.calcular({"amb": {"Cozinha": 1}, "valor_final": 10, "sinal_pct": 50}, p)
    assert c["abaixo_do_minimo"] and c["valor"] == 10 and c["sinal"] == 5


def test_opcoes():
    o = oa.opcoes(_p())
    assert {t["id"] for t in o["tipos"]} == {"organizacao", "pre", "pos"}
    assert o["ambientes"] and o["comodos"] and o["materiais"]
