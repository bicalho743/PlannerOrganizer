from datetime import datetime

from utils import cadastros_crm


def linha(**k):
    base = {"usuario_id": "u1", "email": "Ana@Ex.com", "nome": "Ana Souza", "telefone": "(11) 98888-7777", "plano": None,
            "role": "user", "onboarding": '{"whatsapp_ok": true}', "origem_cadastro": '{"utm_source": "meta", "utm_campaign": "PLANNER_X"}',
            "data_cadastro": datetime(2026, 12, 1), "criada_em": datetime(2026, 12, 1, 13, 0), "canal": "app"}
    base.update(k)
    return base


def test_montar_basico():
    [c] = cadastros_crm.montar([linha()])
    assert c["telefone"] == "5511988887777" and c["email"] == "ana@ex.com" and c["whatsapp_ok"] is True
    assert c["utm"]["utm_campaign"] == "planner_x" and c["canal"] == "app" and c["plano"] == "gratuito"
    assert c["id"] != "u1" and len(c["id"]) == 16


def test_exclui_admin_lista_e_sem_contato():
    assert cadastros_crm.montar([linha(role="admin")]) == []
    assert cadastros_crm.montar([linha()], ["ana@ex.com"]) == []
    assert cadastros_crm.montar([linha(email="", telefone="")]) == []
    [c] = cadastros_crm.montar([linha(telefone="", onboarding="nada")])
    assert c["telefone"] is None and c["whatsapp_ok"] is False
