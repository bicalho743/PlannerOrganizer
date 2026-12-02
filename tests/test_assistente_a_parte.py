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


def test_app_antigo_e_site_continuam_como_antes():
    assert _calc(assist=1)["sugerido"] == 1250
    assert _calc()["sugerido"] == 1950
