"""
Número das vendas: 1, 2, 3... em cada conta, como o das propostas. O id do banco nunca aparece para a personal.

- Venda nova ganha o número ao ser gravada, por um gatilho do próprio banco: vale para site, app, proposta ou SQL direto, e
  duas vendas ao mesmo tempo não repetem (o engine é AUTOCOMMIT, então uma trava no Python seria solta antes do INSERT).
- Vendas antigas são numeradas uma vez, pela data da venda (preparar, chamado na migração do banco).
- Apagar uma venda não muda o número das outras.
- No PDF, a venda ligada a uma proposta mostra o número da proposta; a avulsa mostra o dela, com o título "Venda".
"""
import time

from sqlalchemy import text

_FUNCAO = """
CREATE OR REPLACE FUNCTION numerar_venda() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.numero IS NULL AND NEW.usuario_id IS NOT NULL THEN
    PERFORM pg_advisory_xact_lock(hashtext('venda:' || NEW.usuario_id));
    SELECT COALESCE(MAX(numero), 0) + 1 INTO NEW.numero FROM vendas WHERE usuario_id = NEW.usuario_id;
  END IF;
  RETURN NEW;
END $$"""


def preparar(engine, tentativas=6):
    """Cria a coluna e o gatilho, numera as vendas que ainda não têm número e impede número repetido na mesma conta.
    Cada tentativa é uma transação de verdade com espera curta: nunca prende o site, e se falhar o banco fica como estava."""
    for i in range(tentativas):
        try:
            return _preparar(engine)
        except Exception as e:
            print(f"[migração] número das vendas, tentativa {i + 1}: {e}", flush=True)
            if i == tentativas - 1:
                raise
            time.sleep(1 + i)


def _preparar(engine):
    with engine.connect().execution_options(isolation_level="READ COMMITTED") as c, c.begin():
        c.execute(text("SET LOCAL lock_timeout = '5s'"))
        pronto = c.execute(text("SELECT 1 FROM pg_trigger WHERE tgname = 'vendas_numerar' AND tgrelid = 'vendas'::regclass")).first() and \
            c.execute(text("SELECT 1 FROM pg_indexes WHERE indexname = 'idx_venda_usuario_numero'")).first()
        if pronto and not c.execute(text("SELECT 1 FROM vendas WHERE numero IS NULL AND usuario_id IS NOT NULL LIMIT 1")).first():
            return
        # site e API sobem juntos: um espera o outro, e nenhuma venda nova entra no meio da contagem
        c.execute(text("SELECT pg_advisory_xact_lock(hashtext('migracao:numero_venda'))"))
        c.execute(text("ALTER TABLE vendas ADD COLUMN IF NOT EXISTS numero INTEGER"))
        c.execute(text("LOCK TABLE vendas IN SHARE ROW EXCLUSIVE MODE"))
        n = c.execute(text(
            "UPDATE vendas v SET numero = r.n FROM ("
            " SELECT s.id, COALESCE((SELECT MAX(m.numero) FROM vendas m WHERE m.usuario_id = s.usuario_id), 0)"
            "  + row_number() OVER (PARTITION BY s.usuario_id ORDER BY s.data_venda NULLS LAST, s.id) AS n"
            " FROM vendas s WHERE s.numero IS NULL AND s.usuario_id IS NOT NULL) r WHERE v.id = r.id")).rowcount
        c.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS idx_venda_usuario_numero ON vendas (usuario_id, numero)"))
        c.exec_driver_sql(_FUNCAO)
        c.execute(text("DROP TRIGGER IF EXISTS vendas_numerar ON vendas"))
        c.execute(text("CREATE TRIGGER vendas_numerar BEFORE INSERT ON vendas FOR EACH ROW EXECUTE PROCEDURE numerar_venda()"))
    print(f"[migração] {n} venda(s) numerada(s)", flush=True)


def _inteiro(v):
    try:
        return int(v) if v is not None and v == v else None   # v != v: NaN do pandas
    except (TypeError, ValueError):
        return None


def da_venda(linha):
    """Número da venda nas telas. linha: registro de db.get_vendas()."""
    return _inteiro(linha.get("numero")) or _inteiro(linha.get("id")) or ""


def no_pdf(linha):
    """(número, é avulsa?) para o PDF da venda."""
    proposta = _inteiro(linha.get("proposta_numero"))
    return (proposta, False) if proposta else (da_venda(linha), True)
