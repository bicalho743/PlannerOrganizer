from datetime import date, datetime

from utils import contatos_clara as cc


def test_telefone():
    assert cc.telefone("(11) 98765-4321") == "5511987654321"
    assert cc.telefone("55 31 3333-4444") == "553133334444"
    assert cc.telefone("123") is None and cc.telefone(None) is None


def test_montar():
    base = {"usuario_id": "abc", "email": "a@x.com", "nome": "Ana Paula", "telefone": "(11) 98765-4321", "plano": "gratuito",
            "role": "user", "onboarding": '{"whatsapp_ok": true}', "data_cadastro": date(2026, 12, 1),
            "criada_em": datetime(2026, 12, 1, 12), "checkout_em": None, "planos_em": None, "assinou": False,
            "propostas": 2, "ultimo_acesso": date(2026, 12, 3), "pdf": True, "financeiro": 0, "dias_uso": 3}
    r = cc.montar([base, {**base, "usuario_id": "t", "email": "teste@x.com"}, {**base, "usuario_id": "s", "telefone": "12"},
                   {**base, "usuario_id": "p", "plano": "pro", "onboarding": None}], excluir=["teste@x.com"])
    assert [x["nome"] for x in r] == ["Ana", "Ana"]
    a, p = r
    assert a["telefone"] == "5511987654321" and a["whatsapp_ok"] and not a["assinou"] and a["propostas"] == 2
    assert a["id"] != "abc" and len(a["id"]) == 16 and a["criada_em"].startswith("2026-12-01")
    assert p["assinou"] and not p["whatsapp_ok"]
    assert a["dias_uso"] == 3 and a["usou"]["pdf"] and a["usou"]["financeiro"] == 0
    assert "email" not in a and "usuario_id" not in a
