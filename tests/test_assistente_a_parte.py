"""Onboarding do app (1.0.25): a assistente é cobrada à parte e o preço da personal não cai."""
from utils import onboarding_conta as oc


def _calc(**k):
    d = {"modo": "meu", "cobra": "hora", "preco": 130, "horas": 6, "formal": "mei",
         "amb": {"Cozinha": 1, "Closet / guarda-roupa": 1, "Quarto de casal": 1}}   # 15 h
    return oc.calcular(oc.normalizar({**d, **k}))["orcamento"]


def test_preco_dela_fica_inteiro_e_assistente_soma():
    assert _calc(assist_hora=30)["sugerido"] == 1950
    r = _calc(assist=1, assist_hora=30)
    assert (r["seu_preco"], r["horas_equipe"], r["equipe"], r["sugerido"]) == (1950, 7.5, 225, 2175)
    assert r["fica_para_voce"] == 1950
    assert r["dias"] == 2 and r["pessoas"] == 2


def test_valor_da_assistente_muda():
    assert _calc(assist=1, assist_hora=40)["sugerido"] == 1950 + 300
    assert _calc(assist=2, assist_hora=30)["sugerido"] == 1950 + 300   # 2 assistentes x 5 h
    o = oc.normalizar({"assist": 1, "assist_hora": 45})
    assert oc.parametros(o)["valor_hora_assistente"] == 45   # vai para a Precificação da conta


def test_diaria():
    r = _calc(cobra="diaria", preco=600, assist=1, assist_hora=30)
    assert r["dias_cobrados"] == 3 and r["sugerido"] == 1800 + 225 and r["dias"] == 2


def test_calcular_e_imposto():
    for formal in ("mei", "simples", "nao"):
        so, com = (_calc(modo="calcular", formal=formal, assist=n, assist_hora=30) for n in (0, 1))
        assert com["seu_preco"] == so["sugerido"] and com["sugerido"] == so["sugerido"] + 225
        assert com["minimo"] < com["sugerido"]


def test_app_antigo_continua_como_antes():
    assert _calc(assist=1)["sugerido"] == 1250
    assert _calc()["sugerido"] == 1950


def test_site_ja_nasce_com_a_assistente_a_parte():
    o = {**oc.novo(), "modo": "meu", "cobra": "hora", "preco": 130, "horas": 6, "assist": 1,
         "amb": {"Cozinha": 1, "Closet / guarda-roupa": 1, "Quarto de casal": 1}}
    assert oc.orcamento(o)["sugerido"] == 2175


def test_precificacao_e_nova_proposta_assistente_soma_e_nao_baixa():
    from utils import precificacao as pr
    for tipo, k in (("organizacao", {"horas_ambientes": 15}), ("pos", {"horas_ambientes": 15}), ("pre", {"caixas": 30})):
        for imposto in (0, 6):
            p = dict(pr.PADROES, imposto_pct=imposto)
            so = pr.orcamento_completo(p, tipo, **k)
            anterior = so["total"]
            for n in (1, 2, 3):
                r = pr.orcamento_completo(p, tipo, assistentes=n, **k)
                assert r["voce"] == so["voce"] and r["assistente"] > 0
                assert abs(r["total"] - so["total"] - r["assistente"]) < 0.01 and r["total"] > anterior
                assert r["dias"] <= so["dias"] and r["minimo"] < r["total"]
                anterior = r["total"]
    r = pr.orcamento_completo(dict(pr.PADROES), horas_ambientes=15, assistentes=1)
    assert r["assistente"] == 225   # 7,5 h x R$ 30
