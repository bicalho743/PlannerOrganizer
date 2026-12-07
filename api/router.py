from fastapi import FastAPI, HTTPException, Request, Depends
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from datetime import datetime
from typing import Optional
import pandas as pd
import os
import re
import requests
import stripe
from pydantic import BaseModel
from utils.database import Database
from utils.proposta_status import label_for as _label_status

api = FastAPI(title="Planner Organiza API", version="3.0.0")

ALLOWED_ORIGINS = [
    o.strip() for o in os.environ.get(
        "CORS_ALLOWED_ORIGINS",
        "https://app.plannerorganiza.com.br,https://plannerorganiza.com.br,https://www.plannerorganiza.com.br,"
        "https://plannerorganiza-api.onrender.com,https://api.plannerorganiza.com.br,http://localhost:8081,http://localhost:19006"
    ).split(",") if o.strip()
]


FIREBASE_API_KEY = os.environ.get('FIREBASE_API_KEY', 'AIzaSyAtuIO-4oyI99rQSl9dAMu756FI4q10kcY')

# ── AUTH ──────────────────────────────────────────────────────────────────────

_TOKENS = {}  # id_token -> (uid, validade): o middleware do modo consulta e a rota checam o mesmo token
_TOKEN_TTL = 300


_PERFIS_CONFERIDOS = set()  # uids que já têm perfil (conferidos neste processo)


def garantir_perfil(conta: dict) -> None:
    """Conta criada pelo app ganha o perfil (ficha) que o site já cria no cadastro.

    Sem o perfil, a conta não tinha data de cadastro: o teste grátis nunca acabava, e onboarding, origem e plano
    não eram gravados. A data de cadastro é a de criação da conta no Firebase (createdAt), não a de hoje.
    """
    uid = conta.get("localId")
    if not uid or uid in _PERFIS_CONFERIDOS:
        return
    try:
        from sqlalchemy import text as _text
        from utils.database import engine as _engine
        email = (conta.get("email") or "").strip().lower()
        try:
            criado = datetime.fromtimestamp(int(conta.get("createdAt")) / 1000).date()
        except (TypeError, ValueError):
            criado = datetime.now().date()
        nome = (conta.get("displayName") or "").strip() or (email.split("@")[0].title() if email else "Usuária")
        with _engine.begin() as c:
            if c.execute(_text("SELECT 1 FROM perfis WHERE usuario_id = :u"), {"u": uid}).first():
                _PERFIS_CONFERIDOS.add(uid)
                return
            if not email:
                print(f"[perfil] conta {uid} sem e-mail: perfil não criado")
                return
            if c.execute(_text("SELECT 1 FROM perfis WHERE lower(email) = :e"), {"e": email}).first():
                print(f"[perfil] conta {uid}: o e-mail já tem perfil de outra conta (conta recriada?)")
                _PERFIS_CONFERIDOS.add(uid)
                return
            c.execute(_text(
                "INSERT INTO perfis (usuario_id, email, nome, empresa, role, plano, data_cadastro, ultimo_login, ativo) "
                "VALUES (:u, :e, :n, '', 'user', 'gratuito', :d, :agora, TRUE)"),
                {"u": uid, "e": email, "n": nome, "d": criado, "agora": datetime.now()})
        _PERFIS_CONFERIDOS.add(uid)
        print(f"[perfil] criado para a conta do app {uid} (cadastro em {criado})")
        from utils import funil, boas_vindas
        funil.registrar(_engine, uid, "conta_criada", "app")
        boas_vindas.enviar_se_nova(_engine, uid, email, nome, criado)
    except Exception as e:
        print(f"[perfil] erro ao garantir perfil de {uid}: {e}")


def verify_firebase_token(request: Request) -> str:
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Token não fornecido")
    id_token = auth_header.replace("Bearer ", "").strip()
    agora = datetime.now().timestamp()
    em_cache = _TOKENS.get(id_token)
    if em_cache and em_cache[1] > agora:
        return em_cache[0]
    try:
        url = f"https://identitytoolkit.googleapis.com/v1/accounts:lookup?key={FIREBASE_API_KEY}"
        response = requests.post(url, json={"idToken": id_token}, timeout=10)
        if response.status_code != 200:
            raise HTTPException(status_code=401, detail="Token inválido")
        data = response.json()
        users = data.get("users", [])
        if not users:
            raise HTTPException(status_code=401, detail="Usuário não encontrado")
        if len(_TOKENS) > 5000:
            _TOKENS.clear()
        _TOKENS[id_token] = (users[0]["localId"], agora + _TOKEN_TTL)
        garantir_perfil(users[0])
        return users[0]["localId"]
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=401, detail=f"Erro auth: {str(e)}")

# ── MODO CONSULTA ─────────────────────────────────────────────────────────────
# Depois do teste grátis, sem assinatura, a conta continua lendo tudo, mas não grava nem gera PDF
# (mesma regra da web, utils/somente_leitura.py). O perfil e o tipo de empresa continuam liberados.

MODO_CONSULTA = "modo_consulta"
MENSAGEM_CONSULTA = "Seu teste grátis terminou. Assine para voltar a cadastrar, editar e gerar PDFs."
_LIVRES_NO_CONSULTA = ("/webhook/", "/perfil", "/impostos/regime", "/precificacao", "/api/status", "/conta/excluir",
                       "/push/", "/tarefas/", "/assinatura/", "/convites/", "/onboarding", "/eventos")


def _uid_da_requisicao(request: Request):
    try:
        return verify_firebase_token(request)
    except HTTPException:
        return None


def _dias_trial_da_conta(uid: str) -> int:
    """7 dias padrão, ou os dias do convite que a conta usou (ex.: 30)."""
    from utils.convites import dias_trial_da_conta
    from utils.database import engine as _engine
    return dias_trial_da_conta(_engine, uid)


def _em_modo_consulta(uid: str) -> bool:
    from utils.trial import trial_expirado
    try:
        return trial_expirado(get_db(uid).get_perfil_usuario() or None, _dias_trial_da_conta(uid))
    except Exception as e:
        print(f"[modo consulta] {e}")
        return False  # na dúvida, não bloqueia


_ROTA_GRATIS = re.compile(r"^/(?:pdf/proposta/(\d+)/comercial|propostas/(\d+)/enviada)/?$")


def _primeira_proposta_gratis(uid: str, metodo: str, caminho: str) -> bool:
    """Plano Grátis: o PDF da primeira proposta e o "Enviada" dela continuam liberados (utils/plano_gratis.py)."""
    m = _ROTA_GRATIS.match(caminho)
    if not m or (m.group(1) and metodo != "GET") or (m.group(2) and metodo != "POST"):
        return False
    from utils import plano_gratis
    from utils.database import engine as _engine
    return plano_gratis.proposta_livre(_engine, uid, m.group(1) or m.group(2))


@api.middleware("http")
async def bloquear_no_modo_consulta(request: Request, call_next):
    caminho = request.url.path
    grava = request.method in ("POST", "PUT", "PATCH", "DELETE")
    if (grava or caminho.startswith("/pdf/")) and not caminho.startswith(_LIVRES_NO_CONSULTA):
        uid = _uid_da_requisicao(request)
        if uid and _em_modo_consulta(uid) and not _primeira_proposta_gratis(uid, request.method, caminho):
            from utils import plano_gratis
            from utils.database import engine as _engine
            msg = plano_gratis.MENSAGEM if plano_gratis.pode_testar(_engine, uid) else MENSAGEM_CONSULTA
            return JSONResponse(status_code=402, content={"detail": msg, "codigo": MODO_CONSULTA})
    resposta = await call_next(request)
    if caminho.startswith("/pdf/proposta/") and resposta.status_code == 200:
        uid = _uid_da_requisicao(request)  # token já está em cache: não consulta o Firebase de novo
        if uid:
            from utils import funil
            from utils.database import engine as _engine
            funil.registrar(_engine, uid, "primeiro_pdf", "app")
    return resposta


# CORS por último: o middleware adicionado depois fica por fora, e o 402 acima sai com os cabeçalhos.
api.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_perfil_dados(uid: str) -> dict:
    """Busca dados do perfil do usuário para personalizar PDFs."""
    try:
        db = get_db(uid)
        perfil = db.get_perfil_usuario()
        if perfil:
            return perfil if isinstance(perfil, dict) else {}
    except Exception:
        pass
    return {}

def _aniversario_valido(valor):
    """Aniversário só com dia e mês, guardado como "14/jun". Aceita "1406", "14/06", "14/jun", "14/06/1990"..."""
    from utils.agenda import normalizar_aniversario
    norm = normalizar_aniversario(valor)
    if norm is None:
        raise HTTPException(status_code=422, detail="Aniversário: informe dia e mês, por exemplo 14/06.")
    return norm or None


def get_db(uid: str) -> Database:
    return Database(usuario_id=uid)

def safe_records(df):
    if df is None or (hasattr(df, 'empty') and df.empty):
        return []
    try:
        records = df.to_dict(orient='records')
        for record in records:
            for key, value in record.items():
                if hasattr(value, 'isoformat'):
                    record[key] = value.isoformat()
                elif not isinstance(value, (list, dict, str, int, float, bool, type(None))):
                    record[key] = str(value)
                elif isinstance(value, float) and pd.isna(value):
                    record[key] = None
        return records
    except Exception:
        return []

# ── MODELS ────────────────────────────────────────────────────────────────────

class ClienteCreate(BaseModel):
    nome: str
    email: Optional[str] = None
    telefone: Optional[str] = None
    estado: Optional[str] = None
    cidade: Optional[str] = None
    bairro: Optional[str] = None
    endereco: Optional[str] = None
    cpf: Optional[str] = None
    data_aniversario: Optional[str] = None
    origem_cliente: Optional[str] = None
    observacoes: Optional[str] = None

class ClienteUpdate(BaseModel):
    nome: Optional[str] = None
    email: Optional[str] = None
    telefone: Optional[str] = None
    estado: Optional[str] = None
    cidade: Optional[str] = None
    bairro: Optional[str] = None
    endereco: Optional[str] = None
    cpf: Optional[str] = None
    data_aniversario: Optional[str] = None
    origem_cliente: Optional[str] = None
    observacoes: Optional[str] = None

class PropostaCreate(BaseModel):
    cliente_id: int
    descricao: str
    valor: float
    status: str = 'em_aberto'
    tipo_proposta: Optional[str] = None
    ambiente: Optional[str] = None
    sinal: Optional[float] = None

class PropostaUpdate(BaseModel):
    descricao: Optional[str] = None
    valor: Optional[float] = None
    status: Optional[str] = None
    ambiente: Optional[str] = None
    sinal: Optional[float] = None

class TransacaoCreate(BaseModel):
    tipo: str
    descricao: str
    valor: float
    categoria: str
    tipo_receita: Optional[str] = None

class TransacaoUpdate(BaseModel):
    tipo: Optional[str] = None
    descricao: Optional[str] = None
    valor: Optional[float] = None
    categoria: Optional[str] = None
    data: Optional[str] = None      # AAAA-MM-DD (editar lançamento no app)
    status: Optional[str] = None    # Recebido | Pendente | Pago (o app troca a situação só com este campo)

class VendaCreate(BaseModel):
    cliente_id: int
    itens: list
    forma_pagamento: Optional[str] = None
    observacoes: Optional[str] = None
    data_venda: Optional[str] = None
    recebido: bool = True                        # False = a receber (igual ao site)
    entrada: float = 0.0
    parcelas: int = 1
    primeiro_vencimento: Optional[str] = None    # AAAA-MM-DD

class VendaUpdate(BaseModel):
    forma_pagamento: Optional[str] = None
    observacoes: Optional[str] = None
    status: Optional[str] = None
    data_venda: Optional[str] = None

class VendaItensUpdate(BaseModel):
    itens: list

# ── STATUS ────────────────────────────────────────────────────────────────────

@api.get("/api/status")
async def api_status():
    return {"status": "online", "versão": "3.0.0"}

# ── DASHBOARD ─────────────────────────────────────────────────────────────────

@api.get("/dashboard")
async def get_dashboard(uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        clientes_df = db.get_clientes()
        propostas_df = db.get_propostas()
        financeiro_df = db.get_financeiro()

        from utils.proposta_status import is_ativa

        total_clientes = len(clientes_df) if clientes_df is not None and not clientes_df.empty else 0
        propostas_abertas = []
        if propostas_df is not None and not propostas_df.empty and 'status' in propostas_df.columns:
            # "Em aberto" = ainda não concluída (em aberto/aprovada/em execução).
            abertas = propostas_df[propostas_df['status'].apply(is_ativa)]
            propostas_abertas = safe_records(abertas)

        # Saldo = a receber (pendente) − a pagar (pendente): mesma definição da
        # web e da página Financeiro. Comparação case-insensitive porque o banco
        # grava 'Receita'/'Despesa' (maiúsculo) e alguns lançamentos minúsculo.
        receita = despesas = 0.0
        if financeiro_df is not None and not financeiro_df.empty and 'tipo' in financeiro_df.columns:
            tipo_l = financeiro_df['tipo'].astype(str).str.lower()
            if 'classificacao' in financeiro_df.columns:
                classif = financeiro_df['classificacao'].astype(str).str.lower()
            else:
                classif = pd.Series([''] * len(financeiro_df), index=financeiro_df.index)
            if 'status' in financeiro_df.columns:
                is_pendente = financeiro_df['status'].astype(str).str.lower() == 'pendente'
            else:
                is_pendente = pd.Series([True] * len(financeiro_df), index=financeiro_df.index)
            is_rec = tipo_l.isin(['receita', 'receita_a_receber', 'entrada']) | (classif == 'contas_a_receber')
            is_desp = tipo_l.isin(['despesa', 'despesa_a_pagar', 'saida']) | (classif == 'contas_a_pagar')
            receita = float(financeiro_df[is_rec & is_pendente]['valor'].sum())
            despesas = float(financeiro_df[is_desp & is_pendente]['valor'].sum())

        aniversariantes_hoje = []
        aniversariantes_mes = []
        hoje = datetime.now()
        if clientes_df is not None and not clientes_df.empty:
            for col in ['data_nascimento', 'data_aniversario', 'aniversario']:
                if col in clientes_df.columns:
                    for _, row in clientes_df.iterrows():
                        try:
                            raw = str(row.get(col, '') or '').strip()
                            if not raw or raw in ('None', 'nan', ''):
                                continue
                            from utils.agenda import dia_mes_aniversario
                            day, month = dia_mes_aniversario(raw) or (None, None)
                            if day and month and month > 0:
                                nome = str(row.get('nome', ''))
                                tel = str(row.get('telefone', '') or '')
                                if month == hoje.month and day == hoje.day:
                                    aniversariantes_hoje.append({'nome': nome, 'telefone': tel})
                                elif month == hoje.month:
                                    aniversariantes_mes.append({'nome': nome, 'dia': day, 'telefone': tel})
                        except:
                            pass
                    break

        return JSONResponse(content={
            "total_clientes": total_clientes,
            "total_propostas": len(propostas_df) if propostas_df is not None and not propostas_df.empty else 0,
            "propostas_abertas": len(propostas_abertas),
            "receita_mes": round(receita, 2),
            "despesas_mes": round(despesas, 2),
            "saldo": round(receita - despesas, 2),
            "ultimas_propostas": propostas_abertas[:5],
            "aniversariantes_hoje": aniversariantes_hoje,
            "aniversariantes_mes": sorted(aniversariantes_mes, key=lambda x: x.get('dia', 0))
        })
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ── CLIENTES ──────────────────────────────────────────────────────────────────

@api.get("/clientes")
async def get_clientes(uid: str = Depends(verify_firebase_token)):
    try:
        return JSONResponse(content=safe_records(get_db(uid).get_clientes()))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api.post("/clientes")
async def create_cliente(body: ClienteCreate, uid: str = Depends(verify_firebase_token)):
    try:
        get_db(uid).add_cliente(
            nome=body.nome, email=body.email, telefone=body.telefone,
            estado=body.estado, cidade=body.cidade, bairro=body.bairro,
            endereco=body.endereco, cpf=body.cpf, data_aniversario=_aniversario_valido(body.data_aniversario),
            origem_cliente=body.origem_cliente, observacoes=body.observacoes
        )
        return JSONResponse(content={"success": True})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api.put("/clientes/{cliente_id}")
async def update_cliente(cliente_id: int, body: ClienteUpdate, uid: str = Depends(verify_firebase_token)):
    try:
        get_db(uid).update_cliente(
            cliente_id=cliente_id, nome=body.nome, email=body.email,
            telefone=body.telefone, estado=body.estado, cidade=body.cidade,
            bairro=body.bairro, endereco=body.endereco, cpf=body.cpf,
            data_aniversario=_aniversario_valido(body.data_aniversario), origem_cliente=body.origem_cliente,
            observacoes=body.observacoes
        )
        return JSONResponse(content={"success": True})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api.delete("/clientes/{cliente_id}")
async def delete_cliente(cliente_id: int, uid: str = Depends(verify_firebase_token)):
    try:
        get_db(uid).delete_cliente(cliente_id)
        return JSONResponse(content={"success": True})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ── PROPOSTAS ─────────────────────────────────────────────────────────────────

@api.get("/propostas")
async def get_propostas(uid: str = Depends(verify_firebase_token)):
    try:
        return JSONResponse(content=safe_records(get_db(uid).get_propostas()))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api.post("/propostas")
async def create_proposta(body: PropostaCreate, uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        novo_id = db.add_proposta(
            cliente_id=body.cliente_id, descricao=body.descricao,
            valor=body.valor, status=body.status, tipo_proposta=body.tipo_proposta
        )
        if body.sinal and body.sinal > 0 and novo_id:
            db.update_proposta(novo_id, sinal=body.sinal)
        return JSONResponse(content={"success": True})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

def _exigir_proposta(uid: str, proposta_id: int) -> None:
    """404 se a proposta não existe ou é de outra conta. Obrigatório antes de SQL direto com o id da proposta: o filtro
    automático por conta (utils/database._filtrar_pela_conta) só vale para o ORM."""
    from sqlalchemy import text as _text
    from utils.database import engine as _engine
    with _engine.connect() as c:
        dona = c.execute(_text("SELECT 1 FROM propostas WHERE id = :p AND usuario_id = :u"), {"p": proposta_id, "u": uid}).first()
    if not dona:
        raise HTTPException(status_code=404, detail="Proposta não encontrada")


@api.delete("/propostas/{proposta_id}")
async def delete_proposta(proposta_id: int, uid: str = Depends(verify_firebase_token)):
    """Exclui a proposta e tudo ligado a ela (produtos, acréscimos, financeiro, vendas, pós-organização).
    Mesma exclusão da web; só apaga se a proposta for da usuária."""
    try:
        db = get_db(uid)
        ok, msg = db.excluir_proposta_segura(proposta_id, uid)
        if not ok:
            raise HTTPException(status_code=404 if "não encontrada" in msg or "permissão" in msg else 500, detail=msg)
        db.invalidar_cache()
        return JSONResponse(content={"success": True, "message": msg})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api.put("/propostas/{proposta_id}")
async def update_proposta(proposta_id: int, body: PropostaUpdate, uid: str = Depends(verify_firebase_token)):
    try:
        import psycopg2 as _pg2, os as _os
        _exigir_proposta(uid, proposta_id)
        if body.status:
            from utils.proposta_status import normalize_strict as _norm_status_strict
            from utils.status_execucao import derive_exec_from_status as _derive_exec
            # Gravar sempre o status canônico e manter status_execucao alinhado
            # (regra "proposta finalizada = dois campos"). REJEITA status fora
            # do vocabulário para não persistir valor inválido.
            try:
                _status_canon = _norm_status_strict(body.status) or body.status
            except ValueError as _ve:
                raise HTTPException(status_code=422, detail=str(_ve))
            _exec_implicito = _derive_exec(_status_canon)
            _conn = _pg2.connect(_os.environ.get("DATABASE_URL"))
            _cur = _conn.cursor()
            try:
                _cur.execute(
                    "UPDATE propostas SET status = %s WHERE id = %s AND usuario_id = %s",
                    (_status_canon, proposta_id, uid)
                )
                if _status_canon == 'em_execucao':
                    _cur.execute(
                        "UPDATE propostas SET status_execucao = %s, data_inicio_execucao = COALESCE(data_inicio, CURRENT_DATE) WHERE id = %s",
                        ('Em execução', proposta_id)
                    )
                elif _exec_implicito is not None:
                    _cur.execute(
                        "UPDATE propostas SET status_execucao = %s WHERE id = %s",
                        (_exec_implicito, proposta_id)
                    )
                _conn.commit()
                rows = _cur.rowcount
                print(f"[update_proposta] status={_status_canon} id={proposta_id} rows={rows}")
            finally:
                _cur.close()
                _conn.close()
            if rows == 0:
                raise HTTPException(status_code=404, detail="Proposta não encontrada")
            # Invalidar cache do ORM para garantir dados frescos
            try:
                db = get_db(uid)
                db.invalidar_cache()
            except Exception:
                pass
            # Lançamento financeiro ao aprovar
            if _status_canon == 'aprovada':
                try:
                    import psycopg2 as _pg2b, os as _osb
                    _conn2 = _pg2b.connect(_osb.environ.get("DATABASE_URL"))
                    _cur2 = _conn2.cursor()
                    try:
                        _cur2.execute("SELECT valor, numero, descricao, tipo_proposta, cliente_id, usuario_id FROM propostas WHERE id = %s", (proposta_id,))
                        _row = _cur2.fetchone()
                        if _row:
                            _valor, _num, _desc, _tipo, _cli_id, _uid = _row
                            _valor = float(_valor or 0)
                            _cur2.execute("SELECT COUNT(*) FROM financeiro WHERE proposta_id = %s AND origem_tipo = 'proposta_aprovacao'", (proposta_id,))
                            if _cur2.fetchone()[0] == 0 and _valor > 0:
                                _cur2.execute(
                                    "INSERT INTO financeiro (descricao, valor, data, categoria, subcategoria, tipo, origem_id, origem_tipo, proposta_id, status, classificacao, usuario_id) VALUES (%s,%s,CURRENT_DATE,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                                    (f"Proposta #{_num} — {_desc or 'Servico'} (Aprovacao)", _valor, "Servicos de organizacao", _tipo or "Organizacao", "Receita", _cli_id, "proposta_aprovacao", proposta_id, "Pendente", "contas_a_receber", _uid)
                                )
                                _conn2.commit()
                                print(f"[aprovacao] lancamento R${_valor} proposta #{_num}")
                    finally:
                        _cur2.close()
                        _conn2.close()
                except Exception as _ae:
                    print(f"[aprovacao] erro: {_ae}")

            # Disparar lançamentos financeiros ao finalizar
            if _status_canon == 'finalizada':
                try:
                    from utils.finalizar_proposta_v2 import finalizar_proposta_v2
                    finalizar_proposta_v2(proposta_id)
                except Exception as _fe:
                    print(f"[finalizar] erro nao critico: {_fe}")
        if body.descricao is not None or body.valor is not None or body.sinal is not None:
            db = get_db(uid)
            _campos = {}
            if body.descricao is not None:
                _campos['descricao'] = body.descricao
            if body.valor is not None:
                _campos['valor'] = body.valor
            if body.sinal is not None:
                _campos['sinal'] = body.sinal
            db.update_proposta(proposta_id=proposta_id, **_campos)
        return JSONResponse(content={"success": True})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ── FINANCEIRO ────────────────────────────────────────────────────────────────

@api.get("/financeiro")
async def get_financeiro(uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        financeiro = db.get_financeiro()
        records = safe_records(financeiro)
        receitas = sum(float(r.get('valor', 0) or 0) for r in records if r.get('tipo') in ['receita', 'entrada'])
        despesas = sum(float(r.get('valor', 0) or 0) for r in records if r.get('tipo') in ['despesa', 'saida'])
        return JSONResponse(content={
            "transacoes": records,
            "saldo": round(receitas - despesas, 2),
            "receitas": round(receitas, 2),
            "despesas": round(despesas, 2)
        })
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api.post("/financeiro")
async def create_transacao(body: TransacaoCreate, uid: str = Depends(verify_firebase_token)):
    try:
        get_db(uid).add_transacao(
            tipo=body.tipo, descricao=body.descricao,
            valor=body.valor, categoria=body.categoria,
            tipo_receita=body.tipo_receita
        )
        return JSONResponse(content={"success": True})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api.put("/financeiro/{transacao_id}")
async def update_transacao(transacao_id: int, body: TransacaoUpdate, uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        # campos que não vieram ficam como estavam (antes o que faltava virava vazio)
        atual = {}
        try:
            df = db.get_financeiro()
            linha = df[df["id"] == transacao_id] if df is not None and not df.empty else None
            if linha is not None and not linha.empty:
                atual = linha.iloc[0].to_dict()
        except Exception:
            atual = {}
        if not atual:
            raise HTTPException(status_code=404, detail="Lançamento não encontrado")
        db.update_transacao(
            transacao_id=transacao_id, tipo=body.tipo or atual.get("tipo"),
            descricao=body.descricao if body.descricao is not None else atual.get("descricao"),
            valor=body.valor if body.valor is not None else atual.get("valor"),
            categoria=body.categoria or atual.get("categoria"),
            tipo_receita=atual.get("tipo_receita"),
        )
        if body.data or body.status:
            from utils.models import Transacao as _T
            _d = None
            if body.data:
                try:
                    _d = datetime.strptime(body.data[:10], '%Y-%m-%d').date()
                except ValueError:
                    raise HTTPException(status_code=400, detail="Data inválida.")
            t = db.session.query(_T).filter_by(id=transacao_id, usuario_id=db.usuario_id).first()
            if t:
                if _d:
                    t.data = _d
                if body.status:
                    t.status = body.status.strip()[:30]
                db.session.commit()
        db.invalidar_cache()
        return JSONResponse(content={"success": True})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api.delete("/financeiro/{transacao_id}")
async def delete_transacao(transacao_id: int, uid: str = Depends(verify_firebase_token)):
    try:
        get_db(uid).delete_transacao(transacao_id)
        return JSONResponse(content={"success": True})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ── VENDAS ────────────────────────────────────────────────────────────────────

@api.get("/vendas")
async def get_vendas(uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        vendas = db.get_vendas()
        records = safe_records(vendas)
        # pelo Financeiro de cada venda (get_vendas): o que já entrou e o que falta receber
        total_pago = sum(float(r.get('recebido', 0) or 0) for r in records if r.get('situacao') != 'Cancelada')
        total_pendente = sum(float(r.get('a_receber', 0) or 0) for r in records)
        return JSONResponse(content={
            "vendas": records,
            "total_pago": round(total_pago, 2),
            "total_pendente": round(total_pendente, 2)
        })
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api.post("/vendas")
async def create_venda(body: VendaCreate, uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        data_venda = None
        if body.data_venda:
            try:
                data_venda = datetime.strptime(body.data_venda, '%Y-%m-%d').date()
            except:
                pass
        venda_id = db.add_venda(
            cliente_id=body.cliente_id,
            itens=body.itens,
            forma_pagamento=body.forma_pagamento,
            observacoes=body.observacoes,
            data_venda=data_venda,
            recebido=body.recebido,
            entrada=max(float(body.entrada or 0), 0.0),
            parcelas=min(max(int(body.parcelas or 1), 1), 24),
            primeiro_vencimento=(datetime.strptime(body.primeiro_vencimento[:10], '%Y-%m-%d').date()
                                 if body.primeiro_vencimento else None),
        )
        return JSONResponse(content={"success": True, "venda_id": venda_id})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

def _venda_pertence(db, venda_id: int) -> bool:
    """Confirma que a venda existe e pertence ao usuário atual (guarda anti-IDOR)."""
    vendas = db.get_vendas()
    return vendas is not None and not vendas.empty and venda_id in set(vendas['id'].values)

@api.put("/vendas/{venda_id}")
async def update_venda(venda_id: int, body: VendaUpdate, uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        if not _venda_pertence(db, venda_id):
            raise HTTPException(status_code=404, detail="Venda não encontrada")
        data_venda = None
        if body.data_venda:
            try:
                data_venda = datetime.strptime(body.data_venda, '%Y-%m-%d').date()
            except Exception:
                data_venda = None
        db.atualizar_venda(
            venda_id=venda_id,
            forma_pagamento=body.forma_pagamento,
            observacoes=body.observacoes,
            status=body.status,
            data_venda=data_venda,
        )
        return JSONResponse(content={"success": True})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api.delete("/vendas/{venda_id}")
async def delete_venda(venda_id: int, uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        if not _venda_pertence(db, venda_id):
            raise HTTPException(status_code=404, detail="Venda não encontrada")
        db.excluir_venda(venda_id)
        return JSONResponse(content={"success": True})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api.get("/vendas/{venda_id}/itens")
async def get_venda_itens(venda_id: int, uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        if not _venda_pertence(db, venda_id):
            raise HTTPException(status_code=404, detail="Venda não encontrada")
        return JSONResponse(content=safe_records(db.get_itens_venda(venda_id)))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api.put("/vendas/{venda_id}/itens")
async def update_venda_itens(venda_id: int, body: VendaItensUpdate, uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        if not _venda_pertence(db, venda_id):
            raise HTTPException(status_code=404, detail="Venda não encontrada")
        db.substituir_itens_venda(venda_id, body.itens)
        return JSONResponse(content={"success": True})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api.get("/produtos")
async def get_produtos(uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        produtos = db.get_produtos()
        return JSONResponse(content=safe_records(produtos))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ── PÓS-ORGANIZAÇÃO ───────────────────────────────────────────────────────────

@api.get("/pos-organizacao")
async def get_pos_organizacao(uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        pos = db.get_post_organizations()
        return JSONResponse(content=safe_records(pos))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))



# ── RELATÓRIOS ────────────────────────────────────────────────────────────────

@api.get("/relatorios")
async def get_relatorios(uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        financeiro = db.get_financeiro()
        propostas = db.get_propostas()
        clientes = db.get_clientes()
        vendas = db.get_vendas()
        hoje = datetime.now()
        fin_records = safe_records(financeiro)
        vendas_records = safe_records(vendas)

        def _is_receita_tipo(tipo):
            # Case-insensitive: banco grava 'Receita'/'receita'/'receita_a_receber'
            return str(tipo or '').lower() in ('receita', 'entrada', 'receita_a_receber')

        def get_receita_mes(records, mes, ano):
            total = 0.0
            for r in records:
                if _is_receita_tipo(r.get('tipo')):
                    try:
                        data_str = r.get('data') or r.get('data_lancamento', '')
                        if data_str:
                            dt = datetime.fromisoformat(str(data_str)[:10])
                            if dt.month == mes and dt.year == ano:
                                total += float(r.get('valor', 0) or 0)
                    except:
                        pass
            return round(total, 2)

        mes_atual = hoje.month
        ano_atual = hoje.year
        mes_anterior = mes_atual - 1 if mes_atual > 1 else 12
        ano_anterior = ano_atual if mes_atual > 1 else ano_atual - 1

        servicos_atual = 0
        if propostas is not None and not propostas.empty and 'status' in propostas.columns:
            servicos_atual = len(propostas[propostas['status'].isin(['aprovada', 'finalizada'])])

        from collections import defaultdict
        cat_totais = defaultdict(float)
        for r in fin_records:
            if _is_receita_tipo(r.get('tipo')) and r.get('categoria'):
                cat_totais[r['categoria']] += float(r.get('valor', 0) or 0)
        top_categorias = [{'categoria': k, 'total': round(v, 2)} for k, v in sorted(cat_totais.items(), key=lambda x: -x[1])[:5]]

        total_vendas = sum(float(r.get('valor_total', 0) or 0) for r in vendas_records)

        # Status de propostas
        status_propostas = []
        if propostas is not None and not propostas.empty and 'status' in propostas.columns:
            for status, grupo in propostas.groupby('status'):
                valor_total = float(grupo['valor'].sum()) if 'valor' in grupo.columns else 0
                status_propostas.append({
                    'status': str(status),
                    'quantidade': len(grupo),
                    'valor_total': round(valor_total, 2)
                })

        # Origem dos clientes
        origens_clientes = []
        if clientes is not None and not clientes.empty and 'origem_cliente' in clientes.columns:
            for origem, grupo in clientes.groupby('origem_cliente'):
                if origem and str(origem) != 'nan':
                    origens_clientes.append({'origem': str(origem), 'quantidade': len(grupo)})
            origens_clientes.sort(key=lambda x: -x['quantidade'])

        # Ticket médio
        ticket_medio = 0.0
        prop_records = safe_records(propostas)
        valores = [float(r.get('valor', 0) or 0) for r in prop_records if r.get('valor')]
        if valores:
            ticket_medio = round(sum(valores) / len(valores), 2)

        # Propostas por cliente
        propostas_por_cliente = 0.0
        total_cli = len(clientes) if clientes is not None and not clientes.empty else 0
        total_prop = len(propostas) if propostas is not None and not propostas.empty else 0
        if total_cli > 0:
            propostas_por_cliente = round(total_prop / total_cli, 1)

        return JSONResponse(content={
            "mes_atual": {
                "receita": get_receita_mes(fin_records, mes_atual, ano_atual),
                "servicos": servicos_atual,
                "novos_clientes": total_cli,
                "total_vendas": round(total_vendas, 2)
            },
            "mes_anterior": {
                "receita": get_receita_mes(fin_records, mes_anterior, ano_anterior),
                "servicos": 0,
                "novos_clientes": 0
            },
            "top_categorias": top_categorias,
            "status_propostas": status_propostas,
            "origens_clientes": origens_clientes[:10],
            "ticket_medio": ticket_medio,
            "propostas_por_cliente": propostas_por_cliente
        })
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ── PERFIL ────────────────────────────────────────────────────────────────────

@api.get("/perfil")
async def get_perfil(uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        try:   # funil: o app lê o perfil ao abrir e ao voltar para a tela → um acesso por dia
            from utils import funil as _f
            from utils.database import engine as _eng
            _f.registrar_acesso(_eng, uid, "app")
        except Exception:
            pass
        try:
            perfil = db.get_perfil_usuario()
            if perfil is not None:
                if hasattr(perfil, 'to_dict'):
                    perfil = perfil.to_dict()
                if isinstance(perfil, dict):
                    # Nunca mexeu nas condições: o campo já vem com o texto padrão, para ela ver o que sai no PDF e poder apagar.
                    if perfil.get("observacoes_relatorio") is None:
                        from utils.pdf_proposta import CONDICOES_PADRAO
                        perfil["observacoes_relatorio"] = "\n".join(CONDICOES_PADRAO)
                    from utils.trial import trial_expirado, dias_restantes_trial, is_pro
                    _dias = _dias_trial_da_conta(uid)
                    perfil["modo_consulta"] = trial_expirado(perfil, _dias)
                    from utils import plano_gratis as _pg
                    from utils.database import engine as _eng_pg
                    perfil["plano_gratis"] = bool(perfil["modo_consulta"]) and _pg.pode_testar(_eng_pg, uid)
                    from utils.trial import cleo_liberada
                    perfil["cleo_liberada"] = cleo_liberada(perfil)
                    perfil["dias_restantes_trial"] = None if is_pro(perfil) else dias_restantes_trial(perfil, _dias)
                    from utils.assinatura import dados_assinatura
                    _ass = dados_assinatura(uid)
                    perfil["assinatura_origem"] = _ass["origem"] if is_pro(perfil) else None
                    perfil["assinatura_expira_em"] = _ass["expira_em"]
                    # Serializar datas e outros tipos não-JSON para string
                    for k, v in perfil.items():
                        if hasattr(v, 'isoformat'):
                            perfil[k] = v.isoformat()
                        elif v is not None and not isinstance(v, (str, int, float, bool, list, dict)):
                            perfil[k] = str(v)
                    return JSONResponse(content=perfil)
        except Exception as _pe:
            print(f"[perfil] erro: {_pe}")
        return JSONResponse(content={"usuario_id": uid})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api.post("/convites/resgatar")
async def resgatar_convite(request: Request, uid: str = Depends(verify_firebase_token)):
    """A conta nova digita o código do convite e ganha o teste estendido (ex.: 30 dias)."""
    from utils.convites import resgatar, ConviteInvalido
    from utils.database import engine as _engine
    try:
        dados = await request.json()
    except Exception:
        dados = {}
    try:
        dias = resgatar(_engine, uid, (dados or {}).get("codigo", ""))
    except ConviteInvalido as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"ok": True, "dias": dias}

@api.post("/assistente/comando")
async def assistente_comando(request: Request, uid: str = Depends(verify_firebase_token)):
    """Cléo: recebe o texto falado e devolve a fala e as ações que o app executa (não grava nada)."""
    from utils.cleo import interpretar
    try:
        dados = await request.json()
    except Exception:
        dados = {}
    dados = dados if isinstance(dados, dict) else {}
    if not os.getenv("ANTHROPIC_API_KEY"):
        raise HTTPException(status_code=503, detail="A Cléo ainda não está ligada neste servidor.")
    from utils.trial import cleo_liberada
    try:
        _perfil_cleo = get_db(uid).get_perfil_usuario()
        if hasattr(_perfil_cleo, 'to_dict'):
            _perfil_cleo = _perfil_cleo.to_dict()
    except Exception:
        _perfil_cleo = None
    if not cleo_liberada(_perfil_cleo):
        raise HTTPException(status_code=403, detail="A Cléo faz parte do Plano Pro.")
    from utils.cleo import dentro_do_limite
    if not dentro_do_limite(uid):
        raise HTTPException(status_code=429, detail="Você usou muito a Cléo hoje. Ela volta amanhã.")
    try:
        return interpretar(dados.get("texto", ""), tela=str(dados.get("tela", ""))[:40],
                           formulario=str(dados.get("formulario", ""))[:40], clientes=dados.get("clientes"),
                           valores=dados.get("valores"))
    except Exception as e:
        print(f"[cleo] {e}")
        raise HTTPException(status_code=502, detail="A Cléo não conseguiu responder agora. Tente de novo.")

# ── ENDPOINTS DE PDF ─────────────────────────────────────────────────────────
import tempfile
import os
import traceback
from fastapi.responses import FileResponse

def _get_proposta_cliente(db, proposta_id):
    """Helper: busca proposta e cliente."""
    propostas = db.get_propostas()
    clientes = db.get_clientes()
    if propostas is None or propostas.empty:
        raise HTTPException(status_code=404, detail="Proposta não encontrada")
    prop_found = propostas[propostas['id'] == int(proposta_id)]
    if prop_found.empty:
        raise HTTPException(status_code=404, detail=f"Proposta #{proposta_id} não encontrada")
    prop = prop_found.iloc[0].to_dict()
    cliente_id = int(prop.get('cliente_id', 0))
    cliente = {}
    if clientes is not None and not clientes.empty:
        cli_found = clientes[clientes['id'] == cliente_id]
        if not cli_found.empty:
            cliente = cli_found.iloc[0].to_dict()
    return prop, cliente


@api.get("/pdf/proposta/{proposta_id}/cliente")
async def pdf_proposta_cliente(proposta_id: int, uid: str = Depends(verify_firebase_token)):
    """Gera PDF de fechamento para o cliente — igual ao web."""
    try:
        from utils.pdf_generator_v2 import gerar_pdf_cliente
        db = get_db(uid)
        prop, cliente = _get_proposta_cliente(db, proposta_id)

        # Buscar produtos da proposta
        itens = []
        try:
            produtos_df = db.get_produtos_organizadores(proposta_id)
            if produtos_df is not None and not produtos_df.empty:
                for _, p in produtos_df.iterrows():
                    nome = str(p.get('nome', ''))
                    qtd = float(p.get('quantidade', 1) or 1)
                    valor = float(p.get('valor', 0) or 0)
                    if qtd > 1:
                        nome = f"{nome} ({int(qtd)}x)"
                    itens.append({'descricao': nome, 'total': qtd * valor})
        except Exception:
            pass

        # Buscar acréscimos (exceto fornecedores e assistentes)
        try:
            acrescimos = db.get_acrescimos_proposta(proposta_id)
            if acrescimos is not None and not acrescimos.empty:
                for _, ac in acrescimos.iterrows():
                    tipo_ac = str(ac.get('tipo', '')).lower()
                    if tipo_ac in ('fornecedor', 'assistente'):
                        continue
                    desc = str(ac.get('descricao', '') or ac.get('fornecedor', '') or 'Item')
                    val = float(ac.get('valor', 0) or 0)
                    itens.append({'descricao': desc, 'total': val})
        except Exception:
            pass

        valor_base = float(prop.get('valor', 0) or 0)
        total = valor_base + sum(i['total'] for i in itens if 'Personal Organizer' not in i.get('descricao', ''))
        
        # Item principal
        tipo_prop = str(prop.get('tipo_proposta', 'Organização'))
        itens_final = [{'descricao': f"Personal Organizer - {tipo_prop}", 'total': valor_base}] + itens

        # Calcular valor adicionais
        valor_adicionais = sum(i['total'] for i in itens)
        total_final = valor_base + valor_adicionais

        dados = {
            'proposta_id': prop.get('numero', proposta_id),
            'cliente': str(cliente.get('nome', prop.get('cliente_nome', 'Cliente'))),
            'telefone': str(cliente.get('telefone', '') or ''),
            'tipo': tipo_prop,
            'status': _label_status(prop.get('status', '')),
            'descricao': str(prop.get('descricao', '') or ''),
            'itens': itens_final,
            'total': total_final,
            'valor_base': valor_base,
            'valor_adicionais': valor_adicionais,
        }

        with tempfile.NamedTemporaryFile(suffix='.pdf', delete=False, dir='/tmp') as tmp:
            path = tmp.name

        gerar_pdf_cliente(dados, path, perfil=get_perfil_dados(uid))
        nome_cli = str(cliente.get('nome', 'cliente')).replace(' ', '_').lower()
        num = prop.get('numero', proposta_id)
        return FileResponse(path, media_type='application/pdf',
                           filename=f"Relatorio_FechamentoCliente_{nome_cli}_{num}.pdf")

    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@api.get("/pdf/proposta/{proposta_id}/interno")
async def pdf_proposta_interno(proposta_id: int, uid: str = Depends(verify_firebase_token)):
    """Gera PDF interno — exatamente igual ao web (gerar_pdf_interno_proposta)."""
    try:
        from utils.pdf_generator_v2 import gerar_pdf_interno
        db = get_db(uid)
        prop, cliente = _get_proposta_cliente(db, proposta_id)

        valor_base = float(prop.get('valor', 0) or 0)
        acrescimos_df = None
        try:
            acrescimos_df = db.get_acrescimos_proposta(proposta_id)
        except Exception:
            pass

        # Catálogo de produtos para cálculo de lucro
        catalogo = {}
        try:
            cat_df = db.get_produtos()
            if cat_df is not None and not cat_df.empty:
                for _, p in cat_df.iterrows():
                    nome_n = str(p.get('nome', '')).strip().upper()
                    catalogo[nome_n] = {
                        'preco_custo': float(p.get('preco_custo', 0) or 0),
                        'preco_venda': float(p.get('preco_venda', 0) or 0),
                    }
        except Exception:
            pass

        # Produtos da proposta
        total_produtos_venda = 0
        lucro_produtos = 0
        try:
            prod_df = db.get_produtos_organizadores(proposta_id)
            if prod_df is not None and not prod_df.empty:
                for _, p in prod_df.iterrows():
                    nome_p = str(p.get('nome', '')).strip()
                    qtd = float(p.get('quantidade', 1) or 1)
                    val = float(p.get('valor', 0) or 0)
                    total_produtos_venda += qtd * val
                    cat = catalogo.get(nome_p.upper())
                    if cat:
                        lucro_produtos += (cat['preco_venda'] - cat['preco_custo']) * qtd
        except Exception:
            pass

        # Catálogo de fornecedores para comissões
        fornecedores_catalogo = {}
        try:
            forn_df = db.get_fornecedores()
            if forn_df is not None and not forn_df.empty:
                for _, f in forn_df.iterrows():
                    nome_f = str(f.get('descricao', f.get('nome', ''))).strip().upper()
                    pct = float(f.get('percentual_comissao', 0) or 0)
                    fornecedores_catalogo[nome_f] = pct
        except Exception:
            pass

        # Processar acréscimos
        total_fornecedores = total_assistentes = total_comissoes = total_outros = 0
        lista_assistentes = []
        if acrescimos_df is not None and not acrescimos_df.empty:
            for _, ac in acrescimos_df.iterrows():
                tipo_ac = str(ac.get('tipo', '')).upper()
                val_ac = float(ac.get('valor', 0) or 0)
                if tipo_ac == 'FORNECEDOR':
                    total_fornecedores += val_ac
                    nome_f = str(ac.get('fornecedor', '')).strip().upper()
                    pct = fornecedores_catalogo.get(nome_f, 0)
                    if pct > 0:
                        total_comissoes += val_ac * pct / 100
                elif tipo_ac == 'ASSISTENTE':
                    total_assistentes += val_ac
                    nome_a = str(ac.get('fornecedor', '') or 'Assistente').strip().title()
                    lista_assistentes.append((nome_a, val_ac))
                else:
                    total_outros += val_ac

        total_custo_cliente = valor_base + total_produtos_venda + total_fornecedores + total_outros
        receita = valor_base + total_comissoes + lucro_produtos + total_outros - total_assistentes

        itens_custo = [
            ("Personal Organizer", valor_base, False),
            ("Produtos", total_produtos_venda, False),
            ("Fornecedores", total_fornecedores, False),
            ("Outros", total_outros, False),
        ]
        itens_receita = [
            ("Personal Organizer", valor_base, False),
            ("Comissões", total_comissoes, False),
            ("Lucro em Produtos", lucro_produtos, False),
            ("Outros", total_outros, False),
        ]
        if lista_assistentes:
            for nome_a, val_a in lista_assistentes:
                itens_receita.append((f"Assistente: {nome_a}", val_a, True))
        elif total_assistentes > 0:
            itens_receita.append(("Pagamento Assistentes", total_assistentes, True))

        # Período
        periodo_str = ''
        di = prop.get('data_inicio', prop.get('data_criacao', ''))
        df = prop.get('data_fim', prop.get('data_conclusao', ''))
        if di and df:
            periodo_str = f"{str(di)[:10]} – {str(df)[:10]}"
        elif di:
            periodo_str = str(di)[:10]

        dados_pdf = {
            'proposta_id': prop.get('numero', proposta_id),
            'cliente': str(cliente.get('nome', prop.get('cliente_nome', 'Cliente'))),
            'tipo': str(prop.get('tipo_proposta', 'Organização')),
            'status': _label_status(prop.get('status', '')),
            'periodo': periodo_str,
            'itens_custo': itens_custo,
            'total_custo': total_custo_cliente,
            'itens_receita': itens_receita,
            'total_receita': receita,
        }

        with tempfile.NamedTemporaryFile(suffix='.pdf', delete=False, dir='/tmp') as tmp:
            path = tmp.name

        gerar_pdf_interno(dados_pdf, path, perfil=get_perfil_dados(uid))
        nome_cli = str(cliente.get('nome', 'cliente')).replace(' ', '_').lower()
        num = prop.get('numero', proposta_id)
        return FileResponse(path, media_type='application/pdf',
                           filename=f"Relatorio_Interno_{nome_cli}_{num}.pdf")

    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@api.get("/pdf/proposta/{proposta_id}/fornecedores")
async def pdf_proposta_fornecedores(proposta_id: int, uid: str = Depends(verify_firebase_token)):
    """Gera PDF de fornecedores — igual ao web."""
    try:
        from utils.pdf_generator_v2 import gerar_pdf_fornecedores
        db = get_db(uid)
        prop, cliente = _get_proposta_cliente(db, proposta_id)

        itens_forn = []
        try:
            acrescimos_df = db.get_acrescimos_proposta(proposta_id)
            if acrescimos_df is not None and not acrescimos_df.empty:
                for _, ac in acrescimos_df.iterrows():
                    if str(ac.get('tipo', '')).upper() == 'FORNECEDOR':
                        nome = str(ac.get('fornecedor', 'Fornecedor'))
                        val = float(ac.get('valor', 0) or 0)
                        itens_forn.append({'descricao': f"Fornecimento De {nome}", 'total': val})
        except Exception:
            pass

        dados = {
            'proposta_id': prop.get('numero', proposta_id),
            'cliente': str(cliente.get('nome', prop.get('cliente_nome', 'Cliente'))),
            'telefone': str(cliente.get('telefone', '') or ''),
            'tipo': str(prop.get('tipo_proposta', 'Organização')),
            'status': _label_status(prop.get('status', '')),
            'itens': itens_forn,
            'total': sum(i['total'] for i in itens_forn),
        }

        with tempfile.NamedTemporaryFile(suffix='.pdf', delete=False, dir='/tmp') as tmp:
            path = tmp.name

        gerar_pdf_fornecedores(dados, path, perfil=get_perfil_dados(uid))
        nome_cli = str(cliente.get('nome', 'cliente')).replace(' ', '_').lower()
        num = prop.get('numero', proposta_id)
        return FileResponse(path, media_type='application/pdf',
                           filename=f"Relatorio_Fornecedores_{nome_cli}_{num}.pdf")

    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@api.get("/pdf/proposta/{proposta_id}/produtos")
async def pdf_proposta_produtos(proposta_id: int, uid: str = Depends(verify_firebase_token)):
    """Gera PDF de venda de produtos da proposta — igual ao web (gerar_pdf_venda_proposta)."""
    try:
        from utils.pdf_generator_v2 import gerar_pdf_venda_v2
        import pandas as pd
        from utils.visual import hoje as _hoje_br
        db = get_db(uid)
        prop, cliente = _get_proposta_cliente(db, proposta_id)

        itens_data = []
        try:
            prod_df = db.get_produtos_organizadores(proposta_id)
            if prod_df is not None and not prod_df.empty:
                for _, p in prod_df.iterrows():
                    nome = str(p.get('nome', ''))
                    qtd = float(p.get('quantidade', 1) or 1)
                    val = float(p.get('valor', 0) or 0)
                    itens_data.append({
                        'produto_nome': nome,
                        'quantidade': int(qtd),
                        'preco_unitario': val,
                        'subtotal': qtd * val,
                    })
        except Exception:
            pass

        itens_df = pd.DataFrame(itens_data) if itens_data else pd.DataFrame()
        total = sum(i['subtotal'] for i in itens_data)
        num = prop.get('numero', proposta_id)
        nome_cli = str(cliente.get('nome', 'Cliente'))

        venda_dados = {
            'id': num,   # número da proposta, nunca o id interno
            'valor_total': total,
            'forma_pagamento': 'N/A',
            'data_venda': _hoje_br().strftime('%d/%m/%Y'),   # dia em que o relatório saiu, como no site
            'status': 'Proposta',
            'observacoes': f"Produtos Proposta #{num} - {nome_cli}",
        }
        cliente_dados = {
            'nome': nome_cli,
            'telefone': str(cliente.get('telefone', '') or ''),
            'email': str(cliente.get('email', '') or ''),
        }

        with tempfile.NamedTemporaryFile(suffix='.pdf', delete=False, dir='/tmp') as tmp:
            path = tmp.name

        gerar_pdf_venda_v2(venda_dados, cliente_dados, itens_df, path, perfil=get_perfil_dados(uid))
        nome_file = nome_cli.replace(' ', '_').lower()
        return FileResponse(path, media_type='application/pdf',
                           filename=f"Relatorio_Produtos_{nome_file}_{num}.pdf")

    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


def _rel_periodo(periodo, comparar, ini, fim):
    """Período do relatório (com datas livres: periodo=Personalizado, ini/fim AAAA-MM-DD)."""
    from utils import relatorio_negocio as rn
    from utils.visual import hoje as _hoje
    hoje = _hoje()
    ini_c = fim_c = None
    if periodo == "Personalizado":
        try:
            ini_c, fim_c = datetime.strptime(ini[:10], "%Y-%m-%d").date(), datetime.strptime(fim[:10], "%Y-%m-%d").date()
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="Escolha a data inicial e a final.")
        if ini_c > fim_c:
            ini_c, fim_c = fim_c, ini_c
    return rn.periodo(periodo, comparar, hoje, ini_c, fim_c), hoje


@api.get("/relatorio/resumo")
async def relatorio_resumo(periodo: str = "Últimos 6 meses", comparar: str = "Período anterior",
                           ini: Optional[str] = None, fim: Optional[str] = None,
                           uid: str = Depends(verify_firebase_token)):
    """Resumo da tela Relatórios do site para o app: números com comparação, lucro por trabalho e próximos meses."""
    from utils import relatorio_negocio as rn
    p, hoje = _rel_periodo(periodo, comparar, ini, fim)
    mov, propostas, clientes = rn.carregar(get_db(uid))
    exp = rn.exportacao(mov, propostas, clientes, p, hoje)
    tabelas = {}
    for nome in ("Lucro por trabalho", "A receber e a pagar", "Propostas aguardando", "Receitas por categoria",
                 "Gastos por categoria"):
        df = exp.get(nome)
        if df is not None and not df.empty:
            tabelas[nome] = safe_records(df.head(15))
    return {"periodo": p["rot"], "comparado_com": p["rot_comp"],
            "resumo": [{"rotulo": r, "valor": v, "detalhe": d} for r, v, d in exp.get("_resumo", [])],
            "tabelas": tabelas}


@api.get("/relatorio/excel")
async def relatorio_excel(periodo: str = "Últimos 6 meses", comparar: str = "Período anterior",
                          ini: Optional[str] = None, fim: Optional[str] = None,
                          uid: str = Depends(verify_firebase_token)):
    """Mesmo Excel do botão 'Baixar em Excel' do site."""
    from fastapi.responses import Response
    from utils import relatorio_negocio as rn
    from pages.relatorios import _excel
    p, hoje = _rel_periodo(periodo, comparar, ini, fim)
    mov, propostas, clientes = rn.carregar(get_db(uid))
    exp = rn.exportacao(mov, propostas, clientes, p, hoje)
    dados = _excel(exp, f"Relatório {p['rot']} (comparado com {p['rot_comp']})")
    nome = f"relatorio_{p['ini']:%Y-%m-%d}_{p['fim']:%Y-%m-%d}.xlsx"
    return Response(content=dados, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{nome}"'})


@api.get("/pdf/relatorio")
async def pdf_relatorio_negocio(periodo: str = "Últimos 6 meses", comparar: str = "Período anterior",
                                ini: Optional[str] = None, fim: Optional[str] = None,
                                uid: str = Depends(verify_firebase_token)):
    """Relatório do negócio em PDF, igual ao "Baixar PDF" da tela Relatórios do site (utils/relatorio_negocio).
    periodo: Este mês | Mês passado | Últimos 3 meses | Últimos 6 meses | Últimos 12 meses | Este ano | Ano passado;
    comparar: Período anterior | Mesmo período do ano passado."""
    try:
        from fastapi.responses import Response
        from utils import relatorio_negocio as rn
        from utils.visual import hoje as _hoje
        if periodo == "Personalizado" and not (ini and fim):
            periodo = "Últimos 6 meses"
        db = get_db(uid)
        p, hoje = _rel_periodo(periodo, comparar, ini, fim)
        mov, propostas, clientes = rn.carregar(db)
        conteudo = rn.pdf(rn.exportacao(mov, propostas, clientes, p, hoje), p, get_perfil_dados(uid))
        nome = f"relatorio_{p['ini']:%Y-%m-%d}_{p['fim']:%Y-%m-%d}.pdf"
        return Response(content=conteudo, media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{nome}"'})
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Erro ao gerar o relatório: {e}")


@api.get("/pdf/venda/{venda_id}")
async def pdf_venda(venda_id: int, uid: str = Depends(verify_firebase_token)):
    """Gera PDF de venda avulsa."""
    try:
        from utils.pdf_generator_v2 import gerar_pdf_venda_v2
        import pandas as pd
        db = get_db(uid)
        vendas = db.get_vendas()
        clientes = db.get_clientes()

        if vendas is None or vendas.empty:
            raise HTTPException(status_code=404, detail="Venda não encontrada")

        venda_found = vendas[vendas['id'] == venda_id]
        if venda_found.empty:
            raise HTTPException(status_code=404, detail="Venda não encontrada")

        venda_row = venda_found.iloc[0].to_dict()
        cliente_id = int(venda_row.get('cliente_id', 0))
        cliente = {}
        if clientes is not None and not clientes.empty:
            cli_found = clientes[clientes['id'] == cliente_id]
            if not cli_found.empty:
                cliente = cli_found.iloc[0].to_dict()

        # Itens da venda — mesmo caminho da web (get_itens_venda). A query antiga
        # usava a classe inexistente VendaItem, cujo ImportError era engolido,
        # deixando o PDF sem itens. Fallback: itens da proposta de origem.
        itens_df = pd.DataFrame()
        try:
            itens_df = db.get_itens_venda(venda_id)
        except Exception as e:
            print(f"[pdf_venda] erro get_itens_venda: {e}")
        if itens_df is None or itens_df.empty:
            pid = venda_row.get('proposta_id')
            if pid and not pd.isna(pid):
                try:
                    po = db.get_produtos_organizadores(proposta_id=int(pid))
                    if po is not None and not po.empty:
                        po = po.rename(columns={'nome': 'produto_nome', 'valor': 'preco_unitario'})
                        po['subtotal'] = po['preco_unitario'] * po['quantidade']
                        itens_df = po[['produto_nome', 'quantidade', 'preco_unitario', 'subtotal']]
                except Exception as e:
                    print(f"[pdf_venda] erro fallback proposta: {e}")
        if itens_df is None:
            itens_df = pd.DataFrame()

        from utils import numero_venda as _nv
        num_venda, avulsa = _nv.no_pdf(venda_row)
        venda_dados = {
            'id': num_venda,
            'avulsa': avulsa,
            'valor_total': float(venda_row.get('valor_total', 0) or 0),
            'forma_pagamento': str(venda_row.get('forma_pagamento', '') or 'N/A'),
            'data_venda': str(venda_row.get('data_venda', ''))[:10],
            'status': str(venda_row.get('status', '')).capitalize(),
            'observacoes': str(venda_row.get('observacoes', '') or ''),
        }
        cliente_dados = {
            'nome': str(cliente.get('nome', 'Cliente')),
            'telefone': str(cliente.get('telefone', '') or ''),
            'email': str(cliente.get('email', '') or ''),
        }

        with tempfile.NamedTemporaryFile(suffix='.pdf', delete=False, dir='/tmp') as tmp:
            path = tmp.name

        gerar_pdf_venda_v2(venda_dados, cliente_dados, itens_df, path, perfil=get_perfil_dados(uid))
        nome_cli = str(cliente.get('nome', 'cliente')).replace(' ', '_').lower()
        return FileResponse(path, media_type='application/pdf',
                           filename=f"Relatorio_Venda_{num_venda}_{nome_cli}.pdf")

    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@api.get("/propostas/{proposta_id}/imagem")
async def proposta_imagem(proposta_id: int, uid: str = Depends(verify_firebase_token)):
    """1ª página do PDF da proposta (o mesmo desenho do site, com prazo e equipe) em PNG, para a tela de parabéns.
    Fora de /pdf/ de propósito: só olhar a imagem não conta como "primeiro PDF" no funil."""
    from fastapi.responses import Response
    from utils.pdf_imagem import primeira_pagina_png
    from utils.propostas_helper import gerar_pdf_cliente_proposta
    ok, msg, caminho = gerar_pdf_cliente_proposta(get_db(uid), proposta_id, tipo_documento="proposta")
    if not ok or not caminho:
        raise HTTPException(status_code=404, detail=msg or "Proposta não encontrada.")
    try:
        png = primeira_pagina_png(caminho)
    finally:
        try:
            os.remove(caminho)
        except Exception:
            pass
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=300"})

@api.get("/pdf/proposta/{proposta_id}/comercial")
async def pdf_proposta_comercial(proposta_id: int, uid: str = Depends(verify_firebase_token)):
    """Gera PDF de Proposta Comercial — usa layout de fechamento com dados da proposta."""
    try:
        from utils.pdf_generator_v2 import gerar_pdf_cliente
        db = get_db(uid)
        prop, cliente = _get_proposta_cliente(db, proposta_id)

        # Buscar produtos
        itens = []
        try:
            prod_df = db.get_produtos_organizadores(proposta_id)
            if prod_df is not None and not prod_df.empty:
                for _, p in prod_df.iterrows():
                    nome = str(p.get('nome', ''))
                    qtd = float(p.get('quantidade', 1) or 1)
                    val = float(p.get('valor', 0) or 0)
                    subtotal = qtd * val
                    if qtd > 1:
                        nome = f"{nome} ({int(qtd)}x)"
                    itens.append((nome, subtotal, False))
        except Exception:
            pass

        # Buscar acréscimos não-fornecedor não-assistente
        try:
            acrescimos = db.get_acrescimos_proposta(proposta_id)
            if acrescimos is not None and not acrescimos.empty:
                for _, ac in acrescimos.iterrows():
                    tipo_ac = str(ac.get('tipo', '')).lower()
                    if tipo_ac in ('fornecedor', 'assistente'):
                        continue
                    desc = str(ac.get('descricao', '') or ac.get('fornecedor', '') or 'Item')
                    val = float(ac.get('valor', 0) or 0)
                    itens.append((desc, val, False))
        except Exception:
            pass

        valor_proposta = float(prop.get('valor', 0) or 0)
        total = valor_proposta + sum(i[1] for i in itens)

        dados = {
            'proposta_id': prop.get('numero', proposta_id),
            'cliente': str(cliente.get('nome', prop.get('cliente_nome', 'Cliente'))),
            'telefone': str(cliente.get('telefone', '') or ''),
            'tipo': str(prop.get('tipo_proposta', 'Organização')),
            'status': _label_status(prop.get('status', '')),
            'descricao': str(prop.get('descricao', '') or ''),
            'itens': [(f"Personal Organizer - {prop.get('tipo_proposta', 'Organização')}", valor_proposta, False)] + itens,
            'total': total,
            'valor_base': valor_proposta,
            'valor_adicionais': total - valor_proposta,
            'sinal': float(prop.get('sinal', 0) or 0),
            'data': prop.get('data_proposta') or prop.get('data_criacao') or prop.get('data_inicio'),
        }

        with tempfile.NamedTemporaryFile(suffix='.pdf', delete=False, dir='/tmp') as tmp:
            path = tmp.name

        gerar_pdf_cliente(dados, path, perfil=get_perfil_dados(uid), titulo="Proposta de Serviço")
        nome_cli = str(cliente.get('nome', 'cliente')).replace(' ', '_').lower()
        num = prop.get('numero', proposta_id)
        return FileResponse(path, media_type='application/pdf',
                           filename=f"Relatorio_PropostaComercial_{nome_cli}_{num}.pdf")

    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


# ── ENDPOINTS PROPOSTA EM EXECUÇÃO ────────────────────────────────────────────

class ProdutoOrganizadorCreate(BaseModel):
    nome: str
    descricao: Optional[str] = None
    valor: float
    quantidade: int = 1
    comodo: Optional[str] = None

class ProdutoOrganizadorUpdate(BaseModel):
    valor: Optional[float] = None
    quantidade: Optional[int] = None

class AcrescimoCreate(BaseModel):
    tipo: str  # fornecedor, assistente, outros
    valor: float
    descricao: Optional[str] = None
    fornecedor: Optional[str] = None

class AcrescimoUpdate(BaseModel):
    valor: Optional[float] = None
    descricao: Optional[str] = None

@api.get("/propostas/{proposta_id}/produtos")
async def get_produtos_proposta(proposta_id: int, uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        df = db.get_produtos_organizadores(proposta_id)
        return JSONResponse(content=safe_records(df))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api.post("/propostas/{proposta_id}/produtos")
async def add_produto_proposta(proposta_id: int, body: ProdutoOrganizadorCreate, uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        db.add_produto_organizador(
            proposta_id=proposta_id, nome=body.nome, descricao=body.descricao,
            valor=body.valor, quantidade=body.quantidade, comodo=body.comodo
        )
        return JSONResponse(content={"success": True})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api.put("/propostas/{proposta_id}/produtos/{produto_id}")
async def update_produto_proposta(proposta_id: int, produto_id: int, body: ProdutoOrganizadorUpdate, uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        ok = db.update_produto_organizador(produto_id, valor=body.valor, quantidade=body.quantidade)
        if not ok:
            raise HTTPException(status_code=404, detail="Produto não encontrado")
        db.invalidar_cache()
        return JSONResponse(content={"success": True})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api.delete("/propostas/{proposta_id}/produtos/{produto_id}")
async def delete_produto_proposta(proposta_id: int, produto_id: int, uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        ok = db.remove_produto_organizador(produto_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Produto não encontrado")
        db.invalidar_cache()
        return JSONResponse(content={"success": True})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api.get("/propostas/{proposta_id}/acrescimos")
async def get_acrescimos(proposta_id: int, uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        df = db.get_acrescimos_proposta(proposta_id)
        return JSONResponse(content=safe_records(df))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api.post("/propostas/{proposta_id}/acrescimos")
async def add_acrescimo(proposta_id: int, body: AcrescimoCreate, uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        db.add_acrescimo_proposta(
            proposta_id=proposta_id, tipo=body.tipo, valor=body.valor,
            descricao=body.descricao, fornecedor=body.fornecedor
        )
        return JSONResponse(content={"success": True})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api.put("/propostas/{proposta_id}/acrescimos/{acrescimo_id}")
async def update_acrescimo(proposta_id: int, acrescimo_id: int, body: AcrescimoUpdate, uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        ok = db.update_acrescimo_proposta(acrescimo_id, valor=body.valor, descricao=body.descricao)
        if not ok:
            raise HTTPException(status_code=404, detail="Acréscimo não encontrado")
        db.invalidar_cache()
        return JSONResponse(content={"success": True})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api.delete("/propostas/{proposta_id}/acrescimos/{acrescimo_id}")
async def delete_acrescimo(proposta_id: int, acrescimo_id: int, uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        ok = db.remove_acrescimo_proposta(acrescimo_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Acréscimo não encontrado")
        db.invalidar_cache()
        return JSONResponse(content={"success": True})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api.get("/fornecedores")
async def get_fornecedores(uid: str = Depends(verify_firebase_token)):
    try:
        import os as _os, psycopg2, psycopg2.extras
        db_url = _os.environ.get("DATABASE_URL")
        if db_url:
            conn = psycopg2.connect(db_url)
            cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            cursor.execute("""
                SELECT id,
                       descricao,
                       descricao AS nome,
                       contato, categoria, estado, cidade, bairro,
                       endereco, pix, recorrente, observacoes, valor,
                       percentual_comissao, usuario_id
                FROM fornecedores
                WHERE usuario_id = %s OR usuario_id IS NULL
                ORDER BY descricao
            """, (uid,))
            rows = cursor.fetchall()
            cursor.close(); conn.close()
            result = []
            for r in rows:
                item = dict(r)
                for k, v in item.items():
                    if hasattr(v, "isoformat"): item[k] = v.isoformat()
                result.append(item)
            return JSONResponse(content=result)
        # fallback ORM — normaliza nome
        db = get_db(uid)
        records = safe_records(db.get_fornecedores())
        for r in records:
            if not r.get("nome"):
                r["nome"] = r.get("descricao", "")
        return JSONResponse(content=records)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@api.get("/assistentes")
async def get_assistentes(uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        df = db.get_assistentes() if hasattr(db, 'get_assistentes') else None
        return JSONResponse(content=safe_records(df) if df is not None else [])
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── ENDPOINTS CADASTROS UNIFICADOS ────────────────────────────────────────────

class FornecedorCreate(BaseModel):
    descricao: str
    contato: Optional[str] = None
    categoria: Optional[str] = None
    estado: Optional[str] = None
    cidade: Optional[str] = None
    pix: Optional[str] = None
    percentual_comissao: Optional[float] = 0.0
    observacoes: Optional[str] = None

class ParceiroCreate(BaseModel):
    nome: str
    telefone: Optional[str] = None
    area_atuacao: Optional[str] = None
    tipo_parceria: Optional[str] = None
    cidade: Optional[str] = None
    pix: Optional[str] = None
    observacoes: Optional[str] = None

class AssistenteCreate(BaseModel):
    nome: str
    telefone: Optional[str] = None
    endereco: Optional[str] = None
    pix: Optional[str] = None
    observacoes: Optional[str] = None

class ProdutoCreate(BaseModel):
    nome: str
    preco_custo: float = 0.0
    preco_venda: float = 0.0
    descricao: Optional[str] = None
    categoria: Optional[str] = None
    estoque: int = 0

@api.get("/parceiros")
async def get_parceiros(uid: str = Depends(verify_firebase_token)):
    try:
        return JSONResponse(content=safe_records(get_db(uid).get_parceiros()))
    except HTTPException: raise
    except Exception as e: raise HTTPException(status_code=500, detail=str(e))

@api.post("/fornecedores")
async def create_fornecedor(body: FornecedorCreate, uid: str = Depends(verify_firebase_token)):
    try:
        get_db(uid).add_fornecedor(
            descricao=body.descricao, contato=body.contato, categoria=body.categoria or '',
            estado=body.estado, cidade=body.cidade, pix=body.pix,
            percentual_comissao=body.percentual_comissao or 0.0, observacoes=body.observacoes
        )
        return JSONResponse(content={"success": True})
    except HTTPException: raise
    except Exception as e: raise HTTPException(status_code=500, detail=str(e))

@api.post("/parceiros")
async def create_parceiro(body: ParceiroCreate, uid: str = Depends(verify_firebase_token)):
    try:
        get_db(uid).add_parceiro(
            nome=body.nome, telefone=body.telefone or '', area_atuacao=body.area_atuacao or '',
            tipo_parceria=body.tipo_parceria or '', cidade=body.cidade, pix=body.pix, observacoes=body.observacoes
        )
        return JSONResponse(content={"success": True})
    except HTTPException: raise
    except Exception as e: raise HTTPException(status_code=500, detail=str(e))

@api.post("/assistentes")
async def create_assistente(body: AssistenteCreate, uid: str = Depends(verify_firebase_token)):
    try:
        get_db(uid).add_assistente(
            nome=body.nome, telefone=body.telefone, endereco=body.endereco,
            pix=body.pix, observacoes=body.observacoes
        )
        return JSONResponse(content={"success": True})
    except HTTPException: raise
    except Exception as e: raise HTTPException(status_code=500, detail=str(e))

@api.post("/produtos")
async def create_produto(body: ProdutoCreate, uid: str = Depends(verify_firebase_token)):
    try:
        get_db(uid).add_produto(
            nome=body.nome, preco_custo=body.preco_custo, preco_venda=body.preco_venda,
            descricao=body.descricao, categoria=body.categoria, estoque=body.estoque
        )
        return JSONResponse(content={"success": True})
    except HTTPException: raise
    except Exception as e: raise HTTPException(status_code=500, detail=str(e))

@api.put("/produtos/{produto_id}")
async def update_produto(produto_id: int, body: ProdutoCreate, uid: str = Depends(verify_firebase_token)):
    try:
        get_db(uid).update_produto(
            produto_id=produto_id, nome=body.nome, preco_custo=body.preco_custo,
            preco_venda=body.preco_venda, descricao=body.descricao, categoria=body.categoria, estoque=body.estoque
        )
        return JSONResponse(content={"success": True})
    except HTTPException: raise
    except Exception as e: raise HTTPException(status_code=500, detail=str(e))


# ── PÓS-ORGANIZAÇÃO DETALHADO ─────────────────────────────────────────────────

# ── Pós-organização no app (1.0.22): mensagens-modelo e retorno técnico, iguais ao site ──
@api.get("/pos-organizacao/modelos")
async def pos_modelos(uid: str = Depends(verify_firebase_token)):
    t = get_db(uid).get_post_org_templates()
    return [{"etapa": k, "nome": v.get("nome"), "dias_apos": v.get("dias_apos"), "texto": v.get("texto"),
             "padrao": v.get("padrao"), "personalizado": v.get("personalizado", False)} for k, v in t.items()]


class ModeloPosBody(BaseModel):
    etapa: str
    texto: Optional[str] = None   # vazio = volta ao padrão


@api.put("/pos-organizacao/modelos")
async def pos_salvar_modelo(body: ModeloPosBody, uid: str = Depends(verify_firebase_token)):
    db = get_db(uid)
    if body.etapa not in db.get_post_org_templates():
        raise HTTPException(status_code=400, detail="Etapa desconhecida.")
    db.salvar_modelo_pos(body.etapa, (body.texto or "")[:3000])
    db.invalidar_cache()
    return {"success": True}


class RetornoBody(BaseModel):
    data: str   # AAAA-MM-DD


@api.post("/pos-organizacao/{pos_id}/retorno")
async def pos_retorno(pos_id: int, body: RetornoBody, uid: str = Depends(verify_firebase_token)):
    from utils.models import PostOrganization
    db = get_db(uid)
    if not db.session.query(PostOrganization).filter(PostOrganization.id == pos_id, PostOrganization.usuario_id == uid).first():
        raise HTTPException(status_code=404, detail="Não encontrado")
    try:
        d = datetime.strptime(body.data[:10], "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=400, detail="Data inválida.")
    if not db.add_retorno_tecnico_action(post_organization_id=pos_id, due_date=d):
        raise HTTPException(status_code=500, detail="Não consegui marcar o retorno técnico.")
    return {"success": True}


@api.get("/pos-organizacao/{pos_id}/acoes")
async def get_pos_acoes_detail(pos_id: int, uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        acoes = db.get_post_organization_actions(pos_id)
        records = safe_records(acoes)
        
        # Enriquecer com dados do template e primeiro nome do cliente
        try:
            from utils.models import PostOrganization
            po = db.session.query(PostOrganization).filter(
                PostOrganization.id == pos_id,
                PostOrganization.usuario_id == uid
            ).first()
            
            first_name = "cliente"
            if po and po.cliente:
                full_name = po.cliente.nome
                if full_name:
                    first_name = full_name.split(' ')[0]
            
            templates = db.get_post_org_templates()
            for r in records:
                action_type = r.get('action_type', '')
                if action_type in templates:
                    t = templates[action_type]
                    r['nome'] = t.get('nome', action_type)
                    r['emoji'] = t.get('emoji', '📌')
                    r['dias_apos'] = t.get('dias_apos', '')
                    raw_text = t.get('texto', '')
                    r['texto'] = raw_text.replace('{nome}', first_name) if raw_text else ''
                    r['gratuito'] = t.get('gratuito', False)
                    r['hint'] = t.get('hint', '')
                else:
                    r['nome'] = action_type.replace('_', ' ').title()
                    r['emoji'] = '📌'
                    r['dias_apos'] = ''
                    r['texto'] = ''
                    r['gratuito'] = False
                    r['hint'] = ''
        except Exception as e:
            print(f"Erro ao enriquecer acoes do pos-organizacao: {e}")
            
        return JSONResponse(content=records)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class AcaoUpdate(BaseModel):
    status: str  # FEITO ou PENDENTE
    notes: Optional[str] = None
    due_date: Optional[str] = None

@api.put("/pos-organizacao/acoes/{acao_id}")
async def update_pos_acao(acao_id: int, body: AcaoUpdate, uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        due_date = None
        if body.due_date:
            try:
                due_date = datetime.strptime(body.due_date, "%Y-%m-%d").date()
            except ValueError:
                pass
        db.update_post_organization_action(action_id=acao_id, status=body.status, notes=body.notes, due_date=due_date)
        return JSONResponse(content={"success": True})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── PERFIL UPDATE ─────────────────────────────────────────────────────────────

class PerfilUpdate(BaseModel):
    nome: Optional[str] = None
    telefone: Optional[str] = None
    instagram: Optional[str] = None
    empresa: Optional[str] = None
    cargo: Optional[str] = None
    website: Optional[str] = None
    cnpj: Optional[str] = None
    mensagem_padrao: Optional[str] = None
    observacoes_relatorio: Optional[str] = None
    cor_principal: Optional[str] = None   # cor da marca nos PDFs (#RRGGBB)
    logo: Optional[str] = None            # imagem em base64 (ou data URL); "" tira o logo


def _logo_do_app(texto: str):
    """Logo enviado pelo app (base64 da galeria): reduz para 600 px e devolve data URL PNG, como no site."""
    import base64, io
    from PIL import Image, UnidentifiedImageError
    bruto = texto.split(",", 1)[1] if texto.startswith("data:") else texto
    try:
        dados = base64.b64decode(bruto, validate=False)
    except Exception:
        raise HTTPException(status_code=400, detail="Não consegui ler essa imagem.")
    if len(dados) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="A imagem passa de 5 MB. Escolha uma menor.")
    try:
        img = Image.open(io.BytesIO(dados)); img.load()
    except (UnidentifiedImageError, OSError):
        raise HTTPException(status_code=400, detail="Não consegui abrir essa imagem. Escolha um PNG ou JPG.")
    img = img.convert("RGBA"); img.thumbnail((600, 600))
    saida = io.BytesIO(); img.save(saida, "PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(saida.getvalue()).decode()


@api.put("/perfil")
async def update_perfil(body: PerfilUpdate, uid: str = Depends(verify_firebase_token)):
    try:
        db = get_db(uid)
        dados = {k: v for k, v in body.dict().items() if v is not None and k not in ("logo", "cor_principal")}
        if body.cor_principal is not None:
            import re as _re
            if not _re.fullmatch(r"#[0-9A-Fa-f]{6}", body.cor_principal.strip()):
                raise HTTPException(status_code=400, detail="Cor inválida.")
            dados["cor_principal"] = body.cor_principal.strip().upper()
        if body.logo is not None:
            dados["logo"] = _logo_do_app(body.logo) if body.logo.strip() else None
        db.salvar_perfil_usuario(dados)
        return JSONResponse(content={"success": True})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# Onboarding: respostas (nome do negócio, o que mais pesa, regime) e o cartão Primeiros passos,
# iguais no app e na web.
@api.get("/onboarding")
async def get_onboarding(uid: str = Depends(verify_firebase_token)):
    return get_db(uid).get_onboarding()

@api.post("/eventos")
async def registrar_evento(request: Request, uid: str = Depends(verify_firebase_token)):
    """Evento do funil que só o app sabe (hoje: planos_vistos). Grava só a primeira vez."""
    from utils import funil
    from utils.database import engine as _engine
    try:
        dados = await request.json()
    except Exception:
        dados = {}
    nome = (dados or {}).get("nome", "")
    if nome not in ("planos_vistos",):
        raise HTTPException(status_code=400, detail="Evento desconhecido.")
    funil.registrar(_engine, uid, nome, "app")
    return {"ok": True}

@api.put("/onboarding")
async def put_onboarding(request: Request, uid: str = Depends(verify_firebase_token)):
    try:
        dados = await request.json()
    except Exception:
        dados = {}
    permitidos = {"tempo", "dores", "formal", "origem", "respondido", "pulou", "passos"}
    limpos = {k: v for k, v in (dados or {}).items() if k in permitidos}
    if not get_db(uid).salvar_onboarding(limpos):
        raise HTTPException(status_code=404, detail="Perfil não encontrado.")
    return {"ok": True}

@api.get("/onboarding/opcoes")
async def onboarding_opcoes():
    """Listas do onboarding do app (as mesmas do site). Pública: o app pergunta antes de a conta existir."""
    from utils import onboarding_conta as oc
    return {"tipos": oc.TIPOS, "ambientes": oc.AMB_ORGANIZACAO, "comodos": oc.COMODOS_MUDANCA,
            "cores": oc.CORES, "formais": oc.FORMAIS, "padrao": oc.novo()}

@api.post("/onboarding/calcular")
async def onboarding_calcular(request: Request):
    """Hora e preço do onboarding (mesma conta do site, utils/onboarding_conta). Pública e sem gravar nada."""
    from utils import onboarding_conta as oc
    try:
        dados = await request.json()
    except Exception:
        dados = {}
    return oc.calcular(oc.normalizar(dados if isinstance(dados, dict) else {}))

_PREVIA_USOS: dict = {}

@api.post("/onboarding/previa")
async def onboarding_previa(request: Request):
    """Imagem da proposta de verdade antes da conta (passo da cor do onboarding). Pública, não grava nada;
    no máximo 40 por minuto por endereço."""
    from fastapi.responses import Response
    from utils import onboarding_conta as oc
    import time as _t
    ip = (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "") or "?").split(",")[0].strip()
    agora = _t.time()
    usos = [x for x in _PREVIA_USOS.get(ip, []) if agora - x < 60]
    if len(usos) >= 40:
        raise HTTPException(status_code=429, detail="Muitas prévias seguidas. Espere um minuto.")
    _PREVIA_USOS[ip] = usos + [agora]
    if len(_PREVIA_USOS) > 5000:
        _PREVIA_USOS.clear()
    try:
        dados = await request.json()
    except Exception:
        dados = {}
    o = oc.normalizar(dados if isinstance(dados, dict) else {})
    if not oc.orcamento(o) and not o.get("valor"):
        raise HTTPException(status_code=422, detail="Marque pelo menos um ambiente.")
    return Response(oc.previa_png(o), media_type="image/png", headers={"Cache-Control": "no-store"})

@api.post("/onboarding/concluir")
async def onboarding_concluir(request: Request, uid: str = Depends(verify_firebase_token)):
    """Conta nova do app: grava o que ela montou no onboarding (Precificação, perfil, cliente e a 1ª proposta).
    Conta que já tem propostas devolve {"gravado": false} sem mexer em nada."""
    from utils import onboarding_conta as oc
    try:
        dados = await request.json()
    except Exception:
        dados = {}
    if _em_modo_consulta(uid):
        return {"gravado": False}
    dados = dados if isinstance(dados, dict) else {}
    # cartao: o app 1.0.25 só manda quando a loja oferece os 7 dias grátis neste celular (utils/plano_gratis.py)
    resumo = oc.gravar(get_db(uid), oc.normalizar(dados), "app_onboarding_v2", cartao=dados.get("cartao") is True)
    return {"gravado": bool(resumo), **(resumo or {})}

# ── WEBHOOK STRIPE ────────────────────────────────────────────────────────────

STRIPE_SECRET_KEY    = os.environ.get("STRIPE_SECRET_KEY", "")
STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET", "")

@api.post("/webhook/stripe")
async def stripe_webhook(request: Request):
    if not STRIPE_WEBHOOK_SECRET:
        print("[webhook] STRIPE_WEBHOOK_SECRET não configurado — evento rejeitado")
        raise HTTPException(status_code=503, detail="Webhook não configurado")
    payload = await request.body()
    sig_header = request.headers.get("stripe-signature", "")
    try:
        stripe.api_key = STRIPE_SECRET_KEY
        event = stripe.Webhook.construct_event(
            payload, sig_header, STRIPE_WEBHOOK_SECRET
        )
    except Exception as e:
        print(f"[webhook] erro validação: {e}")
        raise HTTPException(status_code=400, detail=str(e))

    import psycopg2 as _pg2, os as _os
    _db_url = _os.environ.get("DATABASE_URL")

    def _conta_do_stripe(cur, customer_id, email):
        """usuario_id da conta ligada a este cliente do Stripe: primeiro pelo código do cliente
        (guardado no primeiro pagamento), depois pelo e-mail. Achando pelo e-mail, guarda o código."""
        if customer_id:
            cur.execute("SELECT usuario_id FROM perfis WHERE stripe_customer_id = %s LIMIT 1", (customer_id,))
            r = cur.fetchone()
            if r:
                return r[0]
        if not email and customer_id and STRIPE_SECRET_KEY:
            try:
                stripe.api_key = STRIPE_SECRET_KEY
                email = stripe.Customer.retrieve(customer_id).get("email", "") or ""
            except Exception as e:
                print(f"[webhook] erro ao buscar cliente {customer_id}: {e}")
        if email:
            cur.execute("SELECT usuario_id FROM perfis WHERE LOWER(TRIM(email)) = LOWER(TRIM(%s)) LIMIT 1", (email,))
            r = cur.fetchone()
            if r:
                if customer_id:
                    cur.execute("UPDATE perfis SET stripe_customer_id = %s WHERE usuario_id = %s", (customer_id, r[0]))
                return r[0]
        return None

    def _comissao_stripe(inv):
        """Pagamento confirmado no site: se a conta foi indicada por uma afiliada, gera a comissão."""
        try:
            valor = float(getattr(inv, "amount_paid", 0) or 0) / 100
            ref = getattr(inv, "id", None)
            if valor <= 0 or not ref:
                return
            _conn = _pg2.connect(_db_url)
            _cur = _conn.cursor()
            uid = _conta_do_stripe(_cur, getattr(inv, "customer", None), getattr(inv, "customer_email", None) or "")
            _conn.commit(); _cur.close(); _conn.close()
            from utils import afiliados
            from utils.database import engine as _eng
            criado = getattr(inv, "created", None)
            quando = datetime.utcfromtimestamp(int(criado)).date() if criado else None
            com = afiliados.registrar_pagamento(_eng, uid, "stripe", str(ref), valor, quando)
            if com:
                print(f"[afiliados] comissão {com['codigo']}: R$ {com['comissao']} (conta {uid})")
        except Exception as e:
            print(f"[afiliados] erro na comissão do Stripe: {e}")

    def _mudar_plano(customer_id, email, plano, origem):
        try:
            _conn = _pg2.connect(_db_url)
            _cur = _conn.cursor()
            uid = _conta_do_stripe(_cur, customer_id, email)
            if uid and plano == "pro":
                _cur.execute("UPDATE perfis SET plano = 'pro', assinatura_origem = 'stripe' WHERE usuario_id = %s", (uid,))
            elif uid:
                # só tira o plano que veio do site: quem passou a assinar pelo celular continua com acesso
                _cur.execute("UPDATE perfis SET plano = %s WHERE usuario_id = %s "
                             "AND COALESCE(assinatura_origem, 'stripe') = 'stripe'", (plano, uid))
            _conn.commit()
            print(f"[webhook] {origem}: plano={plano} cliente={customer_id} conta={uid or 'NÃO ENCONTRADA'}")
            _cur.close()
            _conn.close()
        except Exception as e:
            print(f"[webhook] erro ao atualizar plano ({origem}): {e}")

    def _funil_stripe(customer_id, nome, canal):
        """Funil (OpenBot): 1ª assinatura com o plano, ou 1º estorno. Nunca atrapalha o webhook."""
        try:
            from utils import funil as _f
            from utils.database import engine as _eng
            from sqlalchemy import text
            with _eng.connect() as _c:
                r = _c.execute(text("SELECT usuario_id FROM perfis WHERE stripe_customer_id = :c LIMIT 1"),
                               {"c": customer_id or ""}).first()
            if r:
                _f.registrar(_eng, r[0], nome, canal)
        except Exception as _e:
            print(f"[funil] stripe {nome}: {_e}")

    if event["type"] == "checkout.session.completed":
        session = event["data"]["object"]
        # StripeObject usa atributo, não dict .get()
        uid = getattr(session, "client_reference_id", None) or ""
        customer_id = getattr(session, "customer", None) or ""
        try:
            email = getattr(session, "customer_email", None) or ""
            if not email:
                cd = getattr(session, "customer_details", None)
                email = getattr(cd, "email", "") or ""
        except Exception:
            email = ""
        print(f"[webhook] pagamento confirmado: uid={uid or '(nenhum)'} cliente={customer_id or '(nenhum)'} email={email}")
        try:
            _conn = _pg2.connect(_db_url)
            _cur = _conn.cursor()
            conta = None
            # 1ª tentativa: client_reference_id (o UID Firebase da conta que iniciou o checkout:
            # imutável, não editável por quem paga). Depois: código do cliente e e-mail.
            if uid:
                _cur.execute("SELECT usuario_id FROM perfis WHERE usuario_id = %s", (uid,))
                r = _cur.fetchone()
                conta = r[0] if r else None
            if not conta:
                conta = _conta_do_stripe(_cur, customer_id, email)
            if conta:
                _cur.execute("UPDATE perfis SET plano = 'pro', ativo = TRUE, assinatura_origem = 'stripe', "
                             "stripe_customer_id = COALESCE(NULLIF(%s, ''), stripe_customer_id) WHERE usuario_id = %s",
                             (customer_id, conta))
                print(f"[webhook] plano ativado: conta={conta} cliente={customer_id}")
                if getattr(session, "amount_total", None) == 0:   # nada cobrado hoje = 7 dias com cartão (utils/checkout_teste.py)
                    from utils import funil as _f_teste
                    from utils.database import engine as _eng_teste
                    _f_teste.registrar(_eng_teste, conta, "teste_cartao", "site")
            else:
                print(f"[webhook] ATENCAO: pagamento uid={uid or '(nenhum)'} email={email} sem perfil correspondente — plano NAO ativado")
            _conn.commit()
            _cur.close()
            _conn.close()
        except Exception as e:
            print(f"[webhook] erro ao ativar plano: {e}")

    elif event["type"] in ("customer.subscription.updated", "invoice.paid"):
        # Renovação paga reativa; assinatura que deixou de valer (cancelada no fim do
        # período, ou sem pagamento depois das novas tentativas do Stripe) bloqueia.
        obj = event["data"]["object"]
        if event["type"] == "invoice.paid":
            novo_plano = "pro"
        else:
            status = getattr(obj, "status", "") or ""
            novo_plano = {"active": "pro", "trialing": "pro", "canceled": "cancelado",
                          "unpaid": "cancelado", "incomplete_expired": "cancelado"}.get(status)
        if novo_plano:
            _mudar_plano(getattr(obj, "customer", None), getattr(obj, "customer_email", None) or "",
                         novo_plano, event["type"])
        if event["type"] == "invoice.paid":
            _comissao_stripe(obj)
            try:   # plano da assinatura (mensal/trimestral/anual) pelo intervalo do preço
                from utils.funil import plano_de
                _linhas = getattr(getattr(obj, "lines", None), "data", None) or []
                _rec = getattr(getattr(_linhas[0], "price", None), "recurring", None) if _linhas else None
                _plano = plano_de("", getattr(_rec, "interval", ""), getattr(_rec, "interval_count", 1)) if _rec else "outro"
            except Exception:
                _plano = "outro"
            if int(getattr(obj, "amount_paid", 0) or 0) > 0:   # fatura de R$ 0,00 = começo do teste com cartão
                _funil_stripe(getattr(obj, "customer", None), "assinou", f"stripe:{_plano}")

    elif event["type"] == "customer.subscription.deleted":
        sub = event["data"]["object"]
        _mudar_plano(getattr(sub, "customer", None), "", "cancelado", event["type"])

    elif event["type"] == "charge.refunded":
        # reembolso pelo site: cancela a comissão de afiliada desse pagamento (utils/afiliados.py)
        ch = event["data"]["object"]
        _funil_stripe(getattr(ch, "customer", None), "estornou", "stripe")
        ref = getattr(ch, "invoice", None) or getattr(ch, "id", None)
        try:
            from utils import afiliados
            from utils.database import engine as _eng
            if ref and afiliados.estornar(_eng, str(ref)):
                print(f"[afiliados] comissão estornada: {ref}")
        except Exception as e:
            print(f"[afiliados] erro ao estornar {ref}: {e}")

    elif event["type"] == "invoice.payment_failed":
        invoice = event["data"]["object"]
        email = invoice.get("customer_email", "")
        print(f"[webhook] pagamento falhou: {email}")

    return {"status": "ok"}


# ── ASSINATURA PELAS LOJAS (RevenueCat) ──────────────────────────────────────

@api.post("/webhook/revenuecat")
async def revenuecat_webhook(request: Request):
    """Compras, renovações e vencimentos do Google Play e da App Store, avisados pelo RevenueCat."""
    import hmac
    esperado = os.environ.get("REVENUECAT_WEBHOOK_AUTH", "")
    if not esperado:
        raise HTTPException(status_code=503, detail="Webhook não configurado")
    recebido = request.headers.get("authorization", "")
    if not (hmac.compare_digest(recebido, esperado) or hmac.compare_digest(recebido, f"Bearer {esperado}")):
        raise HTTPException(status_code=401, detail="Não autorizado")
    corpo = await request.json()
    from utils.assinatura import aplicar_evento_revenuecat
    return {"status": aplicar_evento_revenuecat((corpo or {}).get("event") or {})}


@api.post("/assinatura/sincronizar")
async def assinatura_sincronizar(uid: str = Depends(verify_firebase_token)):
    """Chamado pelo app logo depois de comprar ou restaurar: confere no RevenueCat e libera na hora."""
    from utils.assinatura import sincronizar_revenuecat
    try:
        return sincronizar_revenuecat(uid)
    except Exception as e:
        print(f"[revenuecat] erro ao sincronizar {uid}: {e}")
        raise HTTPException(status_code=502, detail="Não foi possível confirmar a assinatura agora")


@api.get("/stripe/portal")
async def stripe_portal(uid: str = Depends(verify_firebase_token)):
    try:
        import stripe as _stripe, psycopg2 as _pg2, os as _os
        _stripe.api_key = _os.environ.get("STRIPE_SECRET_KEY", "")
        if not _stripe.api_key.startswith("sk_"):
            raise HTTPException(status_code=500, detail=(
                "STRIPE_SECRET_KEY inválida no servidor: deve começar com 'sk_' "
                "(chave secreta), não 'whsec_' (segredo de webhook)."))
        # Buscar email do usuário
        _conn = _pg2.connect(_os.environ.get("DATABASE_URL"))
        _cur = _conn.cursor()
        _cur.execute("SELECT email, stripe_customer_id FROM perfis WHERE usuario_id = %s", (uid,))
        row = _cur.fetchone()
        _cur.close()
        _conn.close()
        if not row:
            raise HTTPException(status_code=404, detail="Perfil não encontrado")
        email, customer_id = row[0], row[1]
        if not customer_id:  # assinaturas anteriores ao código guardado: procura pelo e-mail
            customers = _stripe.Customer.list(email=email, limit=1)
            if not customers.data:
                raise HTTPException(status_code=404, detail="Cliente não encontrado no Stripe")
            customer_id = customers.data[0].id
        # Criar sessão do portal
        session = _stripe.billing_portal.Session.create(
            customer=customer_id,
            return_url="https://app.plannerorganiza.com.br",
        )
        return JSONResponse(content={"url": session.url})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── AGENDA ────────────────────────────────────────────────────────────────────
# Mesma montagem da página Agenda da web (utils/agenda.py): compromissos, serviços, retornos de
# pós-organização, aniversários e vencimentos do Financeiro.

class CompromissoBody(BaseModel):
    data: str
    titulo: str
    hora: Optional[str] = None
    cliente_id: Optional[int] = None
    local: Optional[str] = None
    valor: Optional[float] = 0.0
    observacoes: Optional[str] = None


def _data_iso(txt, campo):
    try:
        return datetime.strptime(str(txt)[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail=f"{campo}: use o formato AAAA-MM-DD")


def _hora_valida(hora):
    hora = (hora or "").strip()
    if not hora:
        return None
    try:
        return datetime.strptime(hora, "%H:%M").strftime("%H:%M")
    except ValueError:
        raise HTTPException(status_code=422, detail="hora: use o formato HH:MM")


def _json_datas(itens):
    return [{k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in i.items()} for i in itens]


@api.get("/agenda")
async def get_agenda(inicio: str, fim: str, uid: str = Depends(verify_firebase_token)):
    from utils.agenda import montar_agenda, totais
    ini, fim_d = _data_iso(inicio, "inicio"), _data_iso(fim, "fim")
    if fim_d < ini or (fim_d - ini).days > 62:
        raise HTTPException(status_code=422, detail="Período inválido (até 62 dias).")
    try:
        db = get_db(uid)
        compromissos = db.get_compromissos(ini, fim_d)
        itens = montar_agenda(ini, fim_d, compromissos=compromissos, propostas=db.get_propostas(),
                              acoes_pos=db.get_acoes_pos_periodo(ini, fim_d), financeiro=db.get_financeiro(),
                              clientes=db.get_clientes())
        entra, sai = totais(itens)
        return JSONResponse(content={"itens": _json_datas(itens), "entra": round(entra, 2), "sai": round(sai, 2),
                                     "compromissos": safe_records(compromissos)})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _salvar_compromisso(uid, compromisso_id, body: CompromissoBody):
    if not body.titulo.strip():
        raise HTTPException(status_code=422, detail="Diga o que é o compromisso.")
    db = get_db(uid)
    if body.cliente_id:
        clientes = db.get_clientes()
        if clientes.empty or int(body.cliente_id) not in set(clientes["id"].astype(int)):
            raise HTTPException(status_code=404, detail="Cliente não encontrada")
    cid = db.salvar_compromisso(compromisso_id, data=_data_iso(body.data, "data"), titulo=body.titulo,
                                hora=_hora_valida(body.hora), cliente_id=body.cliente_id, local=body.local,
                                valor=body.valor or 0.0, observacoes=body.observacoes)
    if not cid:
        raise HTTPException(status_code=404, detail="Compromisso não encontrado")
    return {"id": cid}


@api.post("/compromissos")
async def create_compromisso(body: CompromissoBody, uid: str = Depends(verify_firebase_token)):
    return _salvar_compromisso(uid, None, body)


@api.put("/compromissos/{compromisso_id}")
async def update_compromisso(compromisso_id: int, body: CompromissoBody, uid: str = Depends(verify_firebase_token)):
    return _salvar_compromisso(uid, compromisso_id, body)


@api.delete("/compromissos/{compromisso_id}")
async def delete_compromisso(compromisso_id: int, uid: str = Depends(verify_firebase_token)):
    if not get_db(uid).excluir_compromisso(compromisso_id):
        raise HTTPException(status_code=404, detail="Compromisso não encontrado")
    return {"ok": True}


@api.post("/compromissos/{compromisso_id}/recebido")
async def compromisso_recebido(compromisso_id: int, uid: str = Depends(verify_firebase_token)):
    """“Recebi”: dá baixa na receita pendente do compromisso, como o botão da web."""
    db = get_db(uid)
    comp = db.get_compromissos()
    linha = comp[comp["id"] == compromisso_id] if not comp.empty else comp
    if linha.empty:
        raise HTTPException(status_code=404, detail="Compromisso não encontrado")
    c = linha.iloc[0]
    if c["status_receita"] != "Pendente" or pd.isna(c["transacao_id"]):
        raise HTTPException(status_code=409, detail="Este compromisso não tem valor pendente.")
    db.atualizar_status_transacao(int(c["transacao_id"]), "Recebido", datetime.now().date())
    return {"ok": True}


# ── IMPOSTOS (MEI, Simples Nacional, outro regime) ───────────────────────────
# Mesmos cálculos da aba Impostos do Financeiro na web (utils/indicadores.py).

AVISO_CONTADOR = ("O Planner Organiza não é contador e não substitui um. Os valores desta tela são estimativas "
                  "para você se organizar, calculadas com o que foi lançado no app. Em caso de dúvida, procure "
                  "um contador.")
LINKS_IMPOSTOS = {
    "pgmei": "https://www8.receita.fazenda.gov.br/SimplesNacional/Aplicacoes/ATSPO/pgmei.app/Identificacao",
    "dasn": "https://www8.receita.fazenda.gov.br/SimplesNacional/Aplicacoes/ATSPO/dasnsimei.app/Identificacao",
    "pgdasd": "https://www8.receita.fazenda.gov.br/SimplesNacional/Aplicacoes/ATSPO/pgdasd2018.app/Identificacao",
}


class RegimeBody(BaseModel):
    regime: str
    aliquota: Optional[float] = None


class DasBody(BaseModel):
    ano: int
    mes: int
    valor: float
    pago_em: str


def _meses_json(meses):
    campos = ("mes", "vencimento", "situacao", "pago_em", "valor_pago", "receita", "rbt12", "aliquota", "das_estimado")
    return _json_datas([{k: m[k] for k in campos if k in m} for m in meses])


@api.get("/impostos")
async def get_impostos(ano: Optional[int] = None, uid: str = Depends(verify_firebase_token)):
    from utils.indicadores import (movimentos, das_do_ano, faturamento_ano, prazo_dasn, simples_do_ano,
                                   recebido_no_mes, impostos_pagos_no_mes, LIMITE_MEI, DAS_MEI, CATEGORIA_IMPOSTO)
    try:
        hoje = datetime.now().date()
        ano = ano or hoje.year
        if ano not in (hoje.year, hoje.year - 1):
            raise HTTPException(status_code=422, detail="Ano: só o atual ou o anterior.")
        db = get_db(uid)
        regime = db.get_regime()
        mov = movimentos(db.get_financeiro())
        resp = {"ano": ano, "regime": regime["regime"], "aliquota_informada": regime.get("aliquota"),
                "aviso": AVISO_CONTADOR, "links": LINKS_IMPOSTOS, "categoria_imposto": CATEGORIA_IMPOSTO}
        if regime["regime"] == "MEI":
            fat = faturamento_ano(mov, ano)
            if ano == hoje.year:
                dia = hoje.timetuple().tm_yday
                proj = fat["total"] / dia * (366 if ano % 4 == 0 else 365) if fat["total"] else 0.0
            else:
                proj = fat["total"]
            ano_decl, limite_decl, faltam = prazo_dasn(hoje)
            resp["mei"] = {"faturado": fat, "limite": LIMITE_MEI, "uso": fat["total"] / LIMITE_MEI,
                           "projecao": proj, "das_valor": DAS_MEI, "meses": _meses_json(das_do_ano(mov, ano, hoje)),
                           "declaracao": {"ano": ano_decl, "prazo": limite_decl.isoformat(), "faltam_dias": faltam,
                                          "faturado": faturamento_ano(mov, ano_decl)}}
        elif regime["regime"] == "Simples Nacional":
            meses = simples_do_ano(mov, ano, hoje, regime.get("aliquota"))
            atual = meses[hoje.month - 1] if ano == hoje.year else meses[-1]
            resp["simples"] = {"faturado": faturamento_ano(mov, ano)["total"], "rbt12": atual["rbt12"],
                               "aliquota": atual["aliquota"], "meses": _meses_json(meses)}
        else:
            ultimo = hoje.month if ano == hoje.year else 12
            resp["outro"] = {"meses": [{"mes": m, "recebido": recebido_no_mes(mov, ano, m),
                                        "impostos": impostos_pagos_no_mes(mov, ano, m)} for m in range(1, ultimo + 1)]}
        return JSONResponse(content=resp)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@api.put("/impostos/regime")
async def put_regime(body: RegimeBody, uid: str = Depends(verify_firebase_token)):
    if body.regime not in Database.REGIMES:
        raise HTTPException(status_code=422, detail="Regime: MEI, Simples Nacional ou Outro.")
    if body.aliquota is not None and not 0 < body.aliquota <= 40:
        raise HTTPException(status_code=422, detail="Alíquota entre 0 e 40%.")
    aliquota = body.aliquota if body.regime == "Simples Nacional" else None
    if not get_db(uid).salvar_regime(body.regime, aliquota):
        raise HTTPException(status_code=404, detail="Perfil não encontrado")
    return {"regime": body.regime, "aliquota": aliquota}


@api.post("/impostos/das")
async def post_das(body: DasBody, uid: str = Depends(verify_firebase_token)):
    if not 1 <= body.mes <= 12 or body.valor <= 0:
        raise HTTPException(status_code=422, detail="Informe o mês e o valor pago.")
    tid = get_db(uid).lancar_das(body.ano, body.mes, body.valor, _data_iso(body.pago_em, "pago_em"))
    if not tid:
        raise HTTPException(status_code=500, detail="Não consegui lançar agora. Tente de novo.")
    return {"id": tid}


# ── INÍCIO (mesmos números e "Para fazer" do Início da web, pages/dashboard.py) ──

@api.get("/inicio")
async def get_inicio(uid: str = Depends(verify_firebase_token)):
    try:
        import json as _json
        resposta = _montar_inicio(uid)
        # números do pandas/numpy viram tipos do Python
        return JSONResponse(content=_json.loads(_json.dumps(resposta, default=lambda o: o.item() if hasattr(o, "item") else str(o))))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _montar_inicio(uid: str) -> dict:
    """Tela Início (igual à da web): indicadores, Para fazer, andamento e aniversariantes.
    Usada pela rota /inicio e pelo resumo diário enviado ao celular (/tarefas/lembretes-diarios)."""
    from datetime import timedelta
    from pages.dashboard import (ETAPAS_POS, DIAS_FOLLOWUP, MESES, SEMANA, _hoje, _data, _num, _dm, _quando,
                                 _aniversario)
    from utils.indicadores import movimentos, entrou_gastou, funil
    from utils.proposta_status import is_ativa, normalize, label_for
    from utils.whatsapp_helper import whatsapp_link
    db = get_db(uid)
    hoje = _hoje()
    clientes, propostas, fin = db.get_clientes(), db.get_propostas(), db.get_financeiro()
    acoes_pos = db.get_pending_post_actions_for_dashboard()
    acoes_pos = acoes_pos if isinstance(acoes_pos, pd.DataFrame) else pd.DataFrame()
    perfil = db.get_perfil_usuario() or {}

    tel = dict(zip(clientes["id"], clientes["telefone"])) if not clientes.empty else {}
    if not propostas.empty:
        propostas = propostas.copy()
        propostas["valor"] = propostas["valor"].apply(_num)
        propostas["st"] = propostas["status"].apply(normalize)
        ativas = propostas[propostas["status"].apply(is_ativa)]
    else:
        ativas = pd.DataFrame()

    def _eh(df, tipos, classif):
        return df["tipo"].astype(str).str.lower().isin(tipos) | (df["classificacao"] == classif)
    if not fin.empty:
        f = fin.copy()
        f["valor"] = f["valor"].apply(_num)
        f["d"] = f["data"].apply(_data)
        rec_pend = f[_eh(f, ["receita", "receita_a_receber"], "contas_a_receber") & (f["status"] == "Pendente")]
        desp_pend = f[_eh(f, ["despesa", "despesa_a_pagar"], "contas_a_pagar") & (f["status"] == "Pendente")]
    else:
        rec_pend = desp_pend = pd.DataFrame(columns=["id", "valor", "d", "descricao"])
    atras_rec = rec_pend[rec_pend["d"].apply(lambda d: bool(d) and d < hoje)] if not rec_pend.empty else rec_pend
    prox7_pag = desp_pend[desp_pend["d"].apply(lambda d: bool(d) and d <= hoje + timedelta(days=7))] if not desp_pend.empty else desp_pend

    entrou, gastou = entrou_gastou(movimentos(fin), hoje.year, hoje.month)
    fn = funil(propostas, hoje)
    kpis = {
        "mes": MESES[hoje.month - 1], "lucro": entrou - gastou, "entrou": entrou, "gastou": gastou,
        "a_receber": float(rec_pend["valor"].sum()), "a_receber_qtd": len(rec_pend), "a_receber_atraso": len(atras_rec),
        "a_pagar": float(desp_pend["valor"].sum()), "a_pagar_qtd": len(desp_pend), "a_pagar_7dias": len(prox7_pag),
        "conversao": fn["conversao"], "fechadas": fn["fechadas"], "respondidas": fn["fechadas"] + fn["recusadas"],
        "dias_funil": fn["dias"],
    }

    itens = []
    if not acoes_pos.empty:
        try:
            templates = db.get_post_org_templates() or {}
        except Exception:
            templates = {}
        for _, a in acoes_pos.iterrows():
            at = str(a.get("action_type") or "").lower()
            nome_etapa, dmais, objetivo = ETAPAS_POS.get(at, (at.replace("_", " ").title(), "", ""))
            venc = _data(a.get("due_date")) or hoje
            cliente = a.get("cliente_nome") or "cliente"
            txt = (templates.get(at, {}) or {}).get("texto", "")
            itens.append({"tipo": "pos", "tag": "Retorno à cliente", "titulo": f"{nome_etapa} · {cliente}",
                          "detalhe": f"{objetivo} · proposta #{a.get('proposta_numero', '')}",
                          "quando": ("venceu " if venc < hoje else "") + _quando(venc, hoje), "atrasado": venc < hoje,
                          "vencimento": venc.isoformat(), "acao_id": int(a.get("action_id")),
                          "whatsapp": whatsapp_link(a.get("cliente_telefone"),
                                                    txt.replace("{nome}", str(cliente).split(" ")[0]) if txt else "")})
    for df, tipo, tag, padrao in ((rec_pend, "receber", "Receber", "Recebimento"), (desp_pend, "pagar", "Pagar", "Conta")):
        if df.empty:
            continue
        for _, r in df[df["d"].apply(lambda d: bool(d) and d <= hoje + timedelta(days=3))].sort_values("d").iterrows():
            atrasado = r["d"] < hoje
            itens.append({"tipo": tipo, "tag": tag, "titulo": f"{r.get('descricao') or padrao}", "valor": float(r["valor"]),
                          "detalhe": f"({_dm(r['d'])})", "quando": ("venceu " if atrasado else "vence ") + _quando(r["d"], hoje),
                          "atrasado": atrasado, "vencimento": r["d"].isoformat(), "transacao_id": int(r["id"])})
    if not propostas.empty:
        for _, p in propostas[propostas["st"] == "em_aberto"].iterrows():
            enviada = _data(p.get("data_proposta")) or _data(p.get("data_inicio"))
            if not enviada or (hoje - enviada).days < DIAS_FOLLOWUP:
                continue
            cliente = p.get("cliente_nome") or "cliente"
            msg = (f"Oi, {str(cliente).split(' ')[0]}! Tudo bem? Passando para saber se ficou alguma dúvida "
                   f"sobre a proposta de organização que te enviei. Fico à disposição!")
            itens.append({"tipo": "followup", "tag": "Follow-up", "titulo": f"Proposta #{p.get('numero')} · {cliente}",
                          "valor": float(p["valor"]), "detalhe": "ainda sem resposta",
                          "quando": "enviada " + _quando(enviada, hoje), "atrasado": False,
                          "whatsapp": whatsapp_link(tel.get(p.get("cliente_id")), msg)})
    niver_mes = []
    if not clientes.empty and "data_aniversario" in clientes.columns:
        for _, c in clientes.iterrows():
            d = _aniversario(c, hoje)
            if not d:
                continue
            if d.month == hoje.month:
                niver_mes.append({"nome": c["nome"], "dia": d.day})
            if (d - hoje).days <= 7:
                primeiro = str(c["nome"]).split(" ")[0]
                itens.append({"tipo": "aniversario", "tag": "Aniversário", "titulo": str(c["nome"]),
                              "detalhe": f"({_dm(d)})", "quando": _quando(d, hoje), "atrasado": False,
                              "whatsapp": whatsapp_link(c.get("telefone"),
                                                        f"Feliz aniversário, {primeiro}! Desejo um novo ciclo leve e cheio de alegria. 💛")})

    andamento = []
    if not ativas.empty:
        for _, p in ativas.sort_values("valor", ascending=False).head(8).iterrows():
            andamento.append({"id": int(p["id"]), "numero": p.get("numero"), "cliente": p.get("cliente_nome") or "—",
                              "status": label_for(p["st"]), "valor": float(p["valor"])})

    nome = str(perfil.get("nome") or "").split(" ")[0] if isinstance(perfil, dict) else ""
    return {
        "nome": nome, "data": f"{SEMANA[hoje.weekday()].capitalize()}, {hoje.day} de {MESES[hoje.month - 1]}",
        "sem_dados": clientes.empty and propostas.empty, "sem_logo": not (isinstance(perfil, dict) and perfil.get("logo")),
        "kpis": kpis, "para_fazer": itens, "andamento": andamento,
        "aniversariantes_mes": sorted(niver_mes, key=lambda x: x["dia"]),
    }


# ── PRECIFICAÇÃO (números da organizer guardados no perfil, como na web) ───────
# O cálculo roda no app, na hora em que ela digita; a regra é a de utils/precificacao.py.

class PrecificacaoBody(BaseModel):
    parametros: dict


# ── Proposta: ações que o app ganhou na 1.0.22 (iguais às do site) ──
@api.post("/propostas/{proposta_id}/enviada")
async def proposta_enviada(proposta_id: int, uid: str = Depends(verify_firebase_token)):
    from utils import propostas_dados as _pd
    _exigir_proposta(uid, proposta_id)
    db = get_db(uid)
    _pd.marcar(db, proposta_id, "Enviada", "Enviada pelo WhatsApp (app)")
    db.invalidar_cache()
    return {"success": True}


@api.post("/propostas/{proposta_id}/duplicar")
async def proposta_duplicar(proposta_id: int, uid: str = Depends(verify_firebase_token)):
    """Cópia em aberto, marcada como Rascunho (igual ao botão Duplicar do site)."""
    from utils.proposta_status import STATUS_EM_ABERTO
    from utils import propostas_dados as _pd
    from utils.visual import hoje as _hoje
    if _em_modo_consulta(uid):
        raise HTTPException(status_code=402, detail="Teste grátis encerrado: assine para criar propostas.")
    db = get_db(uid)
    df = db.get_propostas()
    linha = df[df["id"] == proposta_id] if df is not None and not df.empty else None
    if linha is None or linha.empty:
        raise HTTPException(status_code=404, detail="Proposta não encontrada")
    p = linha.iloc[0].to_dict()
    try:
        prev = int(float(p.get("previsao_dias"))) if p.get("previsao_dias") not in (None, "") else None
    except (TypeError, ValueError):
        prev = None
    novo = db.add_proposta(cliente_id=p.get("cliente_id"), descricao=str(p.get("descricao") or ""),
                           valor=float(p.get("valor") or 0), status=STATUS_EM_ABERTO,
                           tipo_proposta=str(p.get("tipo_proposta") or "") or None, previsao_dias=prev,
                           gerar_transacoes_automaticas=False)
    if not novo:
        raise HTTPException(status_code=500, detail="Não foi possível duplicar a proposta.")
    db.update_proposta(int(novo), data_proposta=_hoje())
    _pd.marcar(db, int(novo), "Rascunho", f"Cópia da proposta nº {p.get('numero') or proposta_id}")
    db.invalidar_cache()
    return {"success": True, "id": int(novo)}


class AgendaPropostaBody(BaseModel):
    data_inicio: str          # AAAA-MM-DD
    dias: int = 1


@api.put("/propostas/{proposta_id}/agenda")
async def proposta_agenda(proposta_id: int, body: AgendaPropostaBody, uid: str = Depends(verify_firebase_token)):
    """Primeiro dia e dias de serviço (Agendar na agenda, igual ao site)."""
    from datetime import date as _date, timedelta as _td
    try:
        ini = _date.fromisoformat(body.data_inicio[:10])
    except ValueError:
        raise HTTPException(status_code=400, detail="Data inválida.")
    dias = max(int(body.dias or 1), 1)
    _exigir_proposta(uid, proposta_id)
    db = get_db(uid)
    db.update_proposta(proposta_id, data_inicio=ini, previsao_dias=dias, data_fim=ini + _td(days=dias - 1))
    db.invalidar_cache()
    return {"success": True}


# ── Funil para o OpenBot e o Hub: só totais, só leitura (utils/funil_admin.py) ──
_FUNIL_CACHE: dict = {}
_FUNIL_CHAMADAS: dict = {}


@api.get("/admin/funil")
async def admin_funil(request: Request, dias: int = 30):
    """Totais do funil do Planner (sem dado pessoal). Cabeçalho X-Funil-Chave = variável PLANNER_FUNIL_CHAVE."""
    import hmac, hashlib, time as _t
    chave_ok = os.environ.get("PLANNER_FUNIL_CHAVE", "")
    if not chave_ok:
        raise HTTPException(status_code=503, detail="Funil não configurado.")
    enviada = request.headers.get("x-funil-chave", "")
    if not enviada or not hmac.compare_digest(enviada.encode(), chave_ok.encode()):
        raise HTTPException(status_code=401, detail="Chave inválida.")
    if dias < 1 or dias > 90:
        raise HTTPException(status_code=422, detail="dias precisa ficar entre 1 e 90.")
    agora = _t.time()
    marca = hashlib.sha256(enviada.encode()).hexdigest()[:16]   # nunca guarda nem registra a chave em si
    janela = [t for t in _FUNIL_CHAMADAS.get(marca, []) if agora - t < 3600]
    if len(janela) >= 30:
        raise HTTPException(status_code=429, detail="Limite de 30 chamadas por hora.")
    _FUNIL_CHAMADAS[marca] = janela + [agora]
    guardado = _FUNIL_CACHE.get(dias)
    if guardado and agora - guardado[0] < 300:
        return JSONResponse(content=guardado[1])
    from utils import funil_admin
    from utils.database import engine as _engine
    from utils.visual import hoje as _hoje
    from utils.convites import dias_trial_da_conta
    hoje = _hoje()
    from datetime import timedelta as _td
    linhas = funil_admin.carregar(_engine, hoje - _td(days=dias - 1), hoje)
    excluir = os.environ.get("PLANNER_FUNIL_EXCLUIR", "").split(",")
    from utils.visual import agora as _agora
    corpo = funil_admin.montar(linhas, dias, hoje, excluir, lambda uid: dias_trial_da_conta(_engine, uid), agora=_agora())
    _FUNIL_CACHE[dias] = (agora, corpo)
    return JSONResponse(content=corpo)


# ── Contatos para a Clara (Garimpo): quem deixou o WhatsApp no cadastro (utils/contatos_clara.py) ──
_CLARA_CHAMADAS: dict = {}


_CADASTROS_CHAMADAS: dict = {}


@api.get("/admin/cadastros")
async def admin_cadastros(request: Request, dias: int = 3):
    """Só leitura: cadastros novos para o Candeia CRM. Cabeçalho X-Funil-Chave = PLANNER_FUNIL_CHAVE."""
    import hmac, hashlib, time as _t
    chave_ok = os.environ.get("PLANNER_FUNIL_CHAVE", "")
    if not chave_ok:
        raise HTTPException(status_code=503, detail="Funil não configurado.")
    enviada = request.headers.get("x-funil-chave", "")
    if not enviada or not hmac.compare_digest(enviada.encode(), chave_ok.encode()):
        raise HTTPException(status_code=401, detail="Chave inválida.")
    if dias < 1 or dias > 60:
        raise HTTPException(status_code=422, detail="dias precisa ficar entre 1 e 60.")
    agora = _t.time()
    marca = hashlib.sha256(enviada.encode()).hexdigest()[:16]
    janela = [t for t in _CADASTROS_CHAMADAS.get(marca, []) if agora - t < 3600]
    if len(janela) >= 20:
        raise HTTPException(status_code=429, detail="Limite de 20 chamadas por hora.")
    _CADASTROS_CHAMADAS[marca] = janela + [agora]
    from utils import cadastros_crm
    from utils.database import engine as _engine
    from utils.visual import hoje as _hoje
    from datetime import timedelta as _td
    linhas = cadastros_crm.carregar(_engine, _hoje() - _td(days=dias))
    return JSONResponse(content={"cadastros": cadastros_crm.montar(linhas, os.environ.get("PLANNER_FUNIL_EXCLUIR", "").split(","))})


@api.get("/admin/contatos-clara")
async def admin_contatos_clara(request: Request, dias: int = 30):
    """Só leitura. Cabeçalho X-Clara-Chave = variável CLARA_CONTATOS_CHAVE."""
    import hmac, hashlib, time as _t
    chave_ok = os.environ.get("CLARA_CONTATOS_CHAVE", "")
    if not chave_ok:
        raise HTTPException(status_code=503, detail="Contatos da Clara não configurados.")
    enviada = request.headers.get("x-clara-chave", "")
    if not enviada or not hmac.compare_digest(enviada.encode(), chave_ok.encode()):
        raise HTTPException(status_code=401, detail="Chave inválida.")
    if dias < 1 or dias > 60:
        raise HTTPException(status_code=422, detail="dias precisa ficar entre 1 e 60.")
    agora = _t.time()
    marca = hashlib.sha256(enviada.encode()).hexdigest()[:16]
    janela = [t for t in _CLARA_CHAMADAS.get(marca, []) if agora - t < 3600]
    if len(janela) >= 30:
        raise HTTPException(status_code=429, detail="Limite de 30 chamadas por hora.")
    _CLARA_CHAMADAS[marca] = janela + [agora]
    from utils import contatos_clara
    from utils.database import engine as _engine
    from utils.visual import hoje as _hoje
    from datetime import timedelta as _td
    linhas = contatos_clara.carregar(_engine, _hoje() - _td(days=dias))
    return JSONResponse(content={"contatos": contatos_clara.montar(linhas, os.environ.get("PLANNER_FUNIL_EXCLUIR", "").split(","))})


# ── Nova proposta em passos (app): a mesma conta do site (utils/orcamento_app.py) ──
@api.get("/orcamento/opcoes")
async def orcamento_opcoes(uid: str = Depends(verify_firebase_token)):
    from utils import orcamento_app, propostas_dados
    return orcamento_app.opcoes(propostas_dados.parametros(get_db(uid)))


@api.post("/orcamento/calcular")
async def orcamento_calcular(request: Request, uid: str = Depends(verify_firebase_token)):
    from utils import orcamento_app, propostas_dados
    corpo = await request.json()
    return orcamento_app.calcular((corpo or {}).get("proposta") or {}, propostas_dados.parametros(get_db(uid)))


@api.post("/orcamento/salvar")
async def orcamento_salvar(request: Request, uid: str = Depends(verify_firebase_token)):
    from utils import orcamento_app, propostas_dados
    corpo = await request.json() or {}
    if _em_modo_consulta(uid):
        raise HTTPException(status_code=402, detail="Teste grátis encerrado: assine para criar propostas.")
    if not corpo.get("cliente_id"):
        raise HTTPException(status_code=400, detail="Escolha a cliente.")
    db = get_db(uid)
    try:
        return orcamento_app.salvar(db, corpo["cliente_id"], corpo.get("proposta") or {}, propostas_dados.parametros(db))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))


@api.get("/precificacao")
async def get_precificacao(uid: str = Depends(verify_firebase_token)):
    from utils import precificacao as pr
    try:
        salvos = get_db(uid).get_precificacao() or {}
    except Exception:
        salvos = {}
    return {"parametros": {**pr.PADROES, **{k: v for k, v in salvos.items() if k in pr.PADROES}},
            "padroes": pr.PADROES, "ambientes": pr.AMBIENTES_PADRAO, "complexidade": pr.COMPLEXIDADE}


@api.put("/precificacao")
async def put_precificacao(body: PrecificacaoBody, uid: str = Depends(verify_firebase_token)):
    from utils import precificacao as pr
    try:
        from utils import funil as _f
        from utils.database import engine as _eng
        _f.registrar(_eng, uid, "primeira_precificacao", "app")
    except Exception:
        pass
    try:
        salvos = get_db(uid).get_precificacao() or {}
    except Exception:
        salvos = {}
    limpos = {}
    for k, padrao in pr.PADROES.items():
        # o que o app não manda (números novos do site) fica como estava salvo
        v = body.parametros.get(k, salvos.get(k, padrao))
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail=f"{k}: informe um número")
        if v < 0:
            raise HTTPException(status_code=422, detail=f"{k}: não pode ser negativo")
        limpos[k] = int(v) if isinstance(padrao, int) else v
    # lista de materiais (feita no site): o app não mexe nela, então ela continua
    if isinstance(body.parametros.get("materiais"), list):
        limpos["materiais"] = body.parametros["materiais"]
    elif isinstance(salvos.get("materiais"), list):
        limpos["materiais"] = salvos["materiais"]
    if not get_db(uid).salvar_precificacao(limpos):
        raise HTTPException(status_code=404, detail="Perfil não encontrado")
    return {"parametros": limpos}



# ── EXCLUSÃO DA CONTA ─────────────────────────────────────────────────────────
# Exigida pela App Store (5.1.1(v)) e prometida na política de privacidade. A própria pessoa pede
# pelo app: cancela a assinatura no Stripe (para não continuar cobrando) e apaga todos os dados dela.
# O login no Firebase é removido pelo app logo em seguida (deleteUser), porque o servidor não tem
# credencial de administrador do Firebase.

class ExcluirContaBody(BaseModel):
    confirmacao: str


def _cancelar_assinaturas_stripe(email: str, customer_id: str = "") -> int:
    """Cancela as assinaturas ativas no Stripe ligadas à conta (código do cliente e e-mail)."""
    if not (STRIPE_SECRET_KEY and (email or customer_id)):
        return 0
    stripe.api_key = STRIPE_SECRET_KEY
    canceladas = 0
    clientes = {customer_id} if customer_id else set()
    if email:
        clientes |= {c.id for c in stripe.Customer.list(email=email, limit=20).auto_paging_iter()}
    for cliente_id in clientes:
        for assinatura in stripe.Subscription.list(customer=cliente_id, status="all", limit=50).auto_paging_iter():
            if assinatura.status in ("active", "trialing", "past_due", "unpaid", "incomplete"):
                stripe.Subscription.cancel(assinatura.id)
                canceladas += 1
    return canceladas


def _apagar_dados_do_usuario(uid: str) -> dict:
    """Apaga as linhas do usuário em todas as tabelas que têm usuario_id, respeitando as chaves
    estrangeiras: tenta tabela por tabela e repete as que ainda têm dependentes."""
    import psycopg2 as _pg2
    conn = _pg2.connect(os.environ.get("DATABASE_URL"))
    apagadas = {}
    try:
        cur = conn.cursor()
        cur.execute("SELECT table_name FROM information_schema.columns "
                    "WHERE column_name = 'usuario_id' AND table_schema = 'public'")
        pendentes = [r[0] for r in cur.fetchall()]
        # cotações de fornecedor não têm usuario_id: saem junto com os produtos e fornecedores do usuário
        cur.execute("SELECT to_regclass('public.produtos_fornecedores')")
        if cur.fetchone()[0]:
            cur.execute("DELETE FROM produtos_fornecedores WHERE produto_id IN "
                        "(SELECT id FROM produtos_organizadores WHERE usuario_id = %s) "
                        "OR fornecedor_id IN (SELECT id FROM fornecedores WHERE usuario_id = %s)", (uid, uid))
            apagadas["produtos_fornecedores"] = cur.rowcount
        for _ in range(len(pendentes) + 1):
            if not pendentes:
                break
            restantes = []
            for tabela in pendentes:
                cur.execute("SAVEPOINT apagar")
                try:
                    cur.execute(f'DELETE FROM "{tabela}" WHERE usuario_id = %s', (uid,))
                    apagadas[tabela] = cur.rowcount
                    cur.execute("RELEASE SAVEPOINT apagar")
                except _pg2.errors.ForeignKeyViolation:
                    cur.execute("ROLLBACK TO SAVEPOINT apagar")
                    restantes.append(tabela)
            if len(restantes) == len(pendentes):
                raise RuntimeError(f"não foi possível apagar: {', '.join(restantes)}")
            pendentes = restantes
        conn.commit()
        return apagadas
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@api.post("/conta/excluir")
async def excluir_conta(body: ExcluirContaBody, uid: str = Depends(verify_firebase_token)):
    if body.confirmacao.strip().upper() != "EXCLUIR":
        raise HTTPException(status_code=422, detail='Digite EXCLUIR para confirmar.')
    email, customer_id = "", ""
    try:
        import psycopg2 as _pg2
        _c = _pg2.connect(os.environ.get("DATABASE_URL"))
        _k = _c.cursor()
        _k.execute("SELECT COALESCE(stripe_customer_id, '') FROM perfis WHERE usuario_id = %s", (uid,))
        _r = _k.fetchone()
        customer_id = _r[0] if _r else ""
        _c.close()
    except Exception as e:
        print(f"[excluir_conta] código Stripe: {e}")
    try:
        perfil = get_db(uid).get_perfil_usuario()
        if hasattr(perfil, "to_dict"):
            perfil = perfil.to_dict()
        if isinstance(perfil, dict):
            email = (perfil.get("email") or "").strip()
    except Exception as e:
        print(f"[excluir_conta] perfil: {e}")
    try:
        canceladas = _cancelar_assinaturas_stripe(email, customer_id)
    except Exception as e:
        # sem cancelar a cobrança, não apaga: a pessoa continuaria pagando por uma conta que não existe
        print(f"[excluir_conta] stripe {uid}: {e}")
        raise HTTPException(status_code=502, detail="Não foi possível cancelar a assinatura agora. "
                                                    "Tente de novo em alguns minutos ou fale com o suporte.")
    try:
        apagadas = _apagar_dados_do_usuario(uid)
    except Exception as e:
        print(f"[excluir_conta] dados {uid}: {e}")
        raise HTTPException(status_code=500, detail="Não foi possível apagar os dados agora. Fale com o suporte.")
    for token, (dono, _) in list(_TOKENS.items()):
        if dono == uid:
            _TOKENS.pop(token, None)
    print(f"[excluir_conta] {uid}: assinaturas canceladas={canceladas} linhas={sum(apagadas.values())}")
    return {"ok": True, "assinaturas_canceladas": canceladas, "linhas_apagadas": sum(apagadas.values())}



# ── AVISOS NO CELULAR (Expo Push) ─────────────────────────────────────────────
# O app registra o token do celular depois do login. Todo dia de manhã uma tarefa agendada
# (GitHub Actions, .github/workflows/lembretes-diarios.yml) chama /tarefas/lembretes-diarios, que
# monta o "Para fazer" de cada usuária (o mesmo da tela Início) e manda um resumo, mesmo com o
# app fechado. Sem nada para hoje, não manda nada.

EXPO_PUSH_URL = "https://exp.host/--/api/v2/push/send"


class PushTokenBody(BaseModel):
    token: str
    plataforma: Optional[str] = None


def _pg():
    import psycopg2 as _pg2
    return _pg2.connect(os.environ.get("DATABASE_URL"))


@api.post("/push/token")
async def registrar_push(body: PushTokenBody, uid: str = Depends(verify_firebase_token)):
    token = (body.token or "").strip()
    if not (token.startswith("ExponentPushToken[") or token.startswith("ExpoPushToken[")):
        raise HTTPException(status_code=422, detail="Token de notificação inválido.")
    conn = _pg()
    try:
        cur = conn.cursor()
        # o mesmo celular pode trocar de conta: o token passa para a conta atual
        cur.execute("INSERT INTO push_tokens (token, usuario_id, plataforma, atualizado_em) VALUES (%s, %s, %s, NOW()) "
                    "ON CONFLICT (token) DO UPDATE SET usuario_id = EXCLUDED.usuario_id, "
                    "plataforma = EXCLUDED.plataforma, atualizado_em = NOW()",
                    (token, uid, (body.plataforma or "")[:10]))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True}


@api.post("/push/remover")
async def remover_push(body: PushTokenBody, uid: str = Depends(verify_firebase_token)):
    """Ao sair da conta: este celular para de receber os avisos dela."""
    conn = _pg()
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM push_tokens WHERE token = %s AND usuario_id = %s", ((body.token or "").strip(), uid))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True}


def _resumo_do_dia(inicio: dict):
    """(título, texto) do aviso da manhã a partir do Para fazer; None se não há nada para hoje."""
    itens = inicio.get("para_fazer") or []
    hoje_ou_atrasado = lambda i: i.get("atrasado") or "hoje" in str(i.get("quando", ""))
    retornos = [i for i in itens if i.get("tipo") == "pos" and hoje_ou_atrasado(i)]
    niver = [i for i in itens if i.get("tipo") == "aniversario" and i.get("quando") == "hoje"]
    receber = [i for i in itens if i.get("tipo") == "receber" and hoje_ou_atrasado(i)]
    pagar = [i for i in itens if i.get("tipo") == "pagar" and hoje_ou_atrasado(i)]
    partes = []
    if niver:
        nomes = ", ".join(str(i["titulo"]).split(" ")[0] for i in niver[:2])
        partes.append(f"aniversário de {nomes}" + (f" e mais {len(niver) - 2}" if len(niver) > 2 else ""))
    if retornos:
        partes.append(f"{len(retornos)} retorno{'s' if len(retornos) > 1 else ''} de cliente")
    if receber:
        partes.append(f"{len(receber)} valor{'es' if len(receber) > 1 else ''} a receber")
    if pagar:
        partes.append(f"{len(pagar)} conta{'s' if len(pagar) > 1 else ''} a pagar")
    if not partes:
        return None
    texto = partes[0] if len(partes) == 1 else ", ".join(partes[:-1]) + " e " + partes[-1]
    nome = inicio.get("nome") or ""
    return (f"Bom dia{', ' + nome if nome else ''}! Hoje no Planner", texto[0].upper() + texto[1:] + ".")


def _enviar_expo(mensagens):
    """Envia em lotes de 100 e devolve os tokens que o Expo diz não existirem mais."""
    mortos = []
    for i in range(0, len(mensagens), 100):
        lote = mensagens[i:i + 100]
        r = requests.post(EXPO_PUSH_URL, json=lote, timeout=30,
                          headers={"Accept": "application/json", "Content-Type": "application/json"})
        for msg, ticket in zip(lote, (r.json() or {}).get("data", []) if r.ok else []):
            if ticket.get("status") == "error" and (ticket.get("details") or {}).get("error") == "DeviceNotRegistered":
                mortos.append(msg["to"])
        if not r.ok:
            print(f"[push] Expo respondeu {r.status_code}: {r.text[:200]}")
    return mortos


@api.post("/tarefas/lembretes-diarios")
async def lembretes_diarios(request: Request):
    chave = os.environ.get("TAREFAS_CHAVE", "")
    if not chave:
        raise HTTPException(status_code=503, detail="TAREFAS_CHAVE não configurada")
    import hmac
    if not hmac.compare_digest(request.headers.get("X-Tarefa-Chave", ""), chave):
        raise HTTPException(status_code=401, detail="Chave inválida")
    from datetime import datetime as _dt
    from zoneinfo import ZoneInfo as _Zone
    hoje = _dt.now(_Zone("America/Sao_Paulo")).date()
    conn = _pg()
    try:
        cur = conn.cursor()
        # Reserva os celulares que ainda não receberam o resumo de hoje, num passo só: se a tarefa
        # for chamada de novo (tentativa repetida, disparo manual), ninguém recebe duas vezes.
        cur.execute("UPDATE push_tokens SET ultimo_resumo = %s "
                    "WHERE ultimo_resumo IS NULL OR ultimo_resumo < %s RETURNING usuario_id, token", (hoje, hoje))
        por_conta = {}
        for uid, token in cur.fetchall():
            por_conta.setdefault(uid, []).append(token)
        conn.commit()
    finally:
        conn.close()
    contas = list(por_conta.items())
    mensagens, sem_nada, erros, devolver = [], 0, 0, []
    for uid, tokens in contas:
        try:
            if _em_modo_consulta(uid):
                continue
            resumo = _resumo_do_dia(_montar_inicio(uid))
        except Exception as e:
            erros += 1
            devolver.extend(tokens)  # deu erro: uma nova chamada hoje pode tentar de novo
            print(f"[push] erro ao montar o dia de {uid}: {e}")
            continue
        if not resumo:
            sem_nada += 1
            continue
        titulo, texto = resumo
        for t in tokens:
            mensagens.append({"to": t, "title": titulo, "body": texto, "sound": "default",
                              "channelId": "planner",
                              # ao tocar, o app abre o Início, onde o Para fazer tem as ações (WhatsApp, Feito)
                              "data": {"tipo": "resumo_dia", "tela": "/"}})
    mortos = _enviar_expo(mensagens) if mensagens else []
    if mortos or devolver:
        conn = _pg()
        try:
            cur = conn.cursor()
            if mortos:
                cur.execute("DELETE FROM push_tokens WHERE token = ANY(%s)", (mortos,))
            if devolver:
                cur.execute("UPDATE push_tokens SET ultimo_resumo = NULL WHERE token = ANY(%s)", (devolver,))
            conn.commit()
        finally:
            conn.close()
    print(f"[push] contas={len(contas)} enviados={len(mensagens)} sem_nada={sem_nada} erros={erros} removidos={len(mortos)}")
    return {"contas": len(contas), "enviados": len(mensagens), "sem_nada": sem_nada, "erros": erros, "removidos": len(mortos)}
