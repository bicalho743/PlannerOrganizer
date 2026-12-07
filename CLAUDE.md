# Planner Organiza: API (FastAPI) e sistema web (Streamlit)

Trabalho no PC: ver bicalho743/meu-enxoval-em-dia/docs/CLAUDE-NO-PC.md

Responda em português, passo a passo e sem jargão. O README.md tem arquitetura, rotas e variáveis em detalhe.

## Identificação
- Tipo: **site** (Streamlit) + **API** (FastAPI) do Planner Organiza. O app de celular é outro repositório
  (bicalho743/planner-app, Expo: bundle `com.plannerorganiza.app`, App Store Connect `6832855561`); a landing é
  bicalho743/LandingPage_Planner.
- Render (workspace `tea-cvupfb7diees73e9o96g`): site `srv-cvv6jpre5dus73eapt9g` (serviço PlannerOrganizer,
  app.plannerorganiza.com.br), API `srv-d85ns40js32c73akof7g` (plannerorganiza-api.onrender.com), Postgres
  `dpg-cvv936juibrs73ad3sh0-a`. Health Check Path recomendado para o site: `/_stcore/health` (a dona põe no painel).
- Login das contas: Firebase (projeto `planner-organizer-68a23`). Pagamento no site: Stripe (conta "Coruja Labs").
  Lojas: RevenueCat projeto `proj1aebd2c2`. Sem Supabase, sem Codemagic aqui.
- Materiais: protótipos aprovados do site em `docs/prototipos/` (BRIEFING.md explica), PDFs de exemplo em
  `docs/pdfs-exemplo/`, telas do onboarding em `docs/onboarding-site/`, telas reais em `docs/telas-reais-web/`,
  pesquisa de concorrente em `docs/pesquisa/`, planilha de serviços e custos da Candeia Tec em `docs/candeia-tec/`.

## Publicação (Render)
- API `plannerorganiza-api.onrender.com` (`api/router.py`): publica sozinha a cada push na `main`.
- Web `app.plannerorganiza.com.br` (`app.py`, `pages/`): serviço `PlannerOrganizer`, também **publica sozinha**
  a cada push na `main` (conferido no Render em 16/11/2026, autoDeploy ligado). Avise a usuária sempre que mudar
  algo da web, pois vai ao ar na hora.
- Trabalhe na branch da sessão e leve para a `main` com os testes passando.

## Testes
- `DATABASE_URL=postgresql://postgres@127.0.0.1:5499/sinal_teste python -m pytest -q tests`
- O Postgres de teste precisa de SSL ligado e do schema criado por `utils.database.Base.metadata.create_all`.
- Dependências: `requirements.txt` (o pacote `sib-api-v3-sdk` falha no pip; instale sem ele).

## Assinatura: um plano por conta, três canais
- `perfis.plano` + `perfis.assinatura_origem` (`stripe` | `google` | `apple`) + `assinatura_expira_em`.
  Um canal só derruba o plano que ele mesmo deu (`utils/assinatura.py`).
- Stripe (site): desde 23/11/2026, links de pagamento mensal R$ 59,90, trimestral R$ 149,90 e anual R$ 479,90 (`pages/perfil.py`;
  quem assinou antes segue no preço antigo, e os links antigos de R$ 39,90 e R$ 199,90 foram desativados em 03/12/2026), **sem códigos promocionais**; o código
  ORGANIZA está inativo (cupom 49hDR0oH mantido). Conta Stripe "Coruja Labs".
- Lojas pelo RevenueCat (projeto `proj1aebd2c2`, acesso `pro`):
  - `POST /webhook/revenuecat`: confere o Authorization com `REVENUECAT_WEBHOOK_AUTH` (aceita com ou sem
    "Bearer "). O evento TEST responde `{"status":"teste"}`.
  - `POST /assinatura/sincronizar`: consulta o RevenueCat (API v1) com `REVENUECAT_SECRET_KEY`.
  - Google: notificações em tempo real ligadas pelo tópico `projects/planner-organizer-68a23/topics/play-notificacoes`.
- Web: topo do menu mostra o e-mail conectado e o selo do plano; em Plano e cobrança o botão de gerenciar mostra o
  símbolo da loja (`pages/plano.py`).

## Programa de afiliadas (24/11/2026)
- `utils/afiliados.py` + `pages/afiliadas.py` (menu "Indique e ganhe"). 25% do valor líquido de cada pagamento da
  indicada por 12 meses (Stripe, App Store e Google Play), liberado 30 dias depois, Pix mensal manual a partir de R$ 50
  (era 30% até 24/11/2026). A indicada ganha 10% no anual: site com o link Stripe `STRIPE_CHECKOUT_ANUAL_INDICADA`
  (R$ 429,90, price_1UfL8zIrr8YI3Ljjd7DzXHCl) em Plano e cobrança; nos apps, pendente para a 1.0.20 (produto/oferta
  própria + RevenueCat). Um CPF e uma chave Pix por inscrição. Página pública e termos: plannerorganiza.com.br/indique e /indique/termos.
- Funil de vendas (`utils/funil.py`, `pages/funil.py`, menu só para ADMIN_EMAILS): eventos conta_criada, primeiro_pdf e
  planos_vistos em `eventos_funil`; o resto vem das tabelas. Conta do app ganha perfil na API (`garantir_perfil`).
- Vínculo: link `plannerorganiza.com.br/?ref=CODIGO` (a landing guarda o `ref`, o site liga ao criar a conta) ou o código
  em "Tenho um convite" (`/convites/resgatar` aceita código de afiliada; o teste continua de 7 dias). Sem autoindicação.
- Comissão: Stripe `invoice.paid` (estorno em `charge.refunded`); lojas em `utils/assinatura._comissao_loja`
  (INITIAL_PURCHASE/RENEWAL em BRL; CANCELLATION por reembolso estorna).
- Administração (aprovar, Pix do mês, marcar pago) aparece para os e-mails em `ADMIN_EMAILS` (variável no Render).

## Onboarding igual no site e no app (30/11/2026)
- Contas e gravação em `utils/onboarding_conta.py` (sem Streamlit): o site (`utils/onboarding_novo.py`) e o app usam as
  mesmas. API: `GET /onboarding/opcoes` e `POST /onboarding/calcular` (públicas, sem gravar) e `POST /onboarding/concluir`
  (com login; conta que já tem proposta não muda). Tela final nos dois: "Parabéns! Sua primeira proposta foi criada".
- Imagem da proposta de verdade: `POST /onboarding/previa` (pública, PNG, 40/min por IP; `onboarding_conta.previa_png`) no
  passo da cor, antes da conta; `GET /propostas/{id}/imagem` (com login) na tela de parabéns. PDF → PNG por `utils/pdf_imagem.py`
  (pacote `pypdfium2`). A imagem fica fora de /pdf/ para não contar como "primeiro PDF" no funil.
- Mensagem do WhatsApp da proposta sem o preço (`utils/nova_proposta.mensagem_whatsapp`).
- Revisão de UX do site (30/11): dourado de texto `#80631A` no lugar de `#9C7A22` (contraste); botões com no mínimo 44 px
  (`.streamlit/style.css` e as regras de cada página); abas/filtros (`stButtonGroup`) com 40 px no celular.
- "Já tenho o meu preço" (personal experiente): no passo 2 ela escolhe por hora ou por diária e o valor só tocando
  (`onboarding_conta.PRECOS_RAPIDOS`/`PRECO_LIMITES`, sem erro de digitação). A renda do mês é calculada ao contrário para a
  hora sugerida da Precificação ser a hora dela; quem cobra por diária recebe diária × dias inteiros + assistentes.

## Login e downloads do site (25/11/2026)
- Login guardado num cookie assinado `po_sessao` (`utils/sessao_cookie.py`, HMAC com SESSAO_SEGREDO ou derivado da
  DATABASE_URL, 30 dias): recarregar e publicar não desconectam. Sair chama `sessao_cookie.sair()` (limpa usuario_id e o cookie).
- PDFs do site: `utils/ui.baixar_pdf` / `baixar_pdf_pronto` publicam em `static/_pdf/<código>/<nome>.pdf` (link que não
  expira com a tela, apagado após 2 h). Não usar `st.download_button` para PDF (dava 404 e nome em código).
- Telas reais e vídeo da landing: `scripts/telas_reais/LEIAME.md` (conta demo_landing, app Expo no navegador).

## Avisos no celular
- `/tarefas/lembretes-diarios` (GitHub Actions `lembretes-diarios.yml`, 08h07 Brasília, segredo `TAREFAS_CHAVE`):
  um resumo por celular por dia (`push_tokens.ultimo_resumo`), abre o Início ao tocar.

## Onboarding (igual ao do app 1.0.16)
- `perfis.onboarding` (JSON: tempo, dores, formal, origem, passos ativo|fechado); API `GET/PUT /onboarding`.
- Web (`utils/onboarding_web.py`): conta nova sem resposta vê a janela de perguntas (depois vem o tutorial rápido);
  Início mostra os 5 Primeiros passos do app (o 3º é "Receba os avisos no celular", feito quando há push_tokens).
- Tutorial rápido não abre sozinho para conta que já tem proposta (`utils/tour.py`).

## PDFs (desenho novo, 25/11/2026)
- Proposta Comercial sai como "Proposta de Serviço"; todos os PDFs mostram `propostas.numero` (não o id interno) e
  o status legível (`utils/proposta_status.label_for`).
- Um só desenho, na cor da marca de cada conta (versão legível por `utils.pdf_proposta.cores_legiveis`): classe `Doc` em
  `utils/pdf_docs.py` (fechamento, interno, fornecedores, venda/produtos) e `utils/pdf_proposta.gerar_pdf_proposta`.
  `utils/pdf_generator_v2.py` só repassa (site e API usam as mesmas funções, então o app recebe o desenho novo sem build).
  Descrições antigas passam por `pdf_docs.limpar_texto` / `itens_da_descricao` (lista vira etiquetas de ambientes).
- Relatório do negócio: contas em `utils/relatorio_negocio.py` (tela Relatórios do site e API `GET /pdf/relatorio?periodo=`,
  usado pelo app desde a 1.0.20); PDF em `utils/relatorio_pdf.py`.

## Desenho novo do site (25/11/2026)
- Todas as telas seguem os protótipos aprovados (página: https://claude.ai/artifact/NeXx2Tpw2XXYVqY9CkwkUt). Peças comuns em
  `utils/visual.py`: `hoje()` (Brasília), `pilula(status)` (○ em aberto, ● aprovada, ▶ em execução, ✓ concluída), `icone()`
  (traço SVG, sem emoji), `icone_whatsapp()` (todo botão que abre o WhatsApp mostra o símbolo), `esc()`.
- Orçamento único em `utils/precificacao.orcamento_completo` (Precificação > Preço de um projeto e Nova proposta em 4 passos,
  `utils/nova_proposta.py`); materiais da organizer em `perfis.precificacao["materiais"]`. Precificação → Nova proposta pela
  chave `nova_proposta_prefill`; Clientes/Pós/Agenda escolhem a cliente com `nova_proposta_cliente_id`.
- "Colocar minha marca" saiu do Início: fica no Perfil e no passo 4 da Nova proposta. Pós-organização só marca "Enviada".
- Tarefas únicas no banco: `utils/renumerar.tarefas_unicas` (tabela `tarefas_unicas`), rodam no 1º `Database()` do processo.

## Pendências (15/11/2026)
- Recebimento da Apple: conta Itaú em BRL exige cadastro na StoneX; alternativa: conta USD da Wise no nome do titular.

## Precificação: dias de cada assistente (publicado em 28/11/2026)
- Em Precificação > Preço de um projeto > Equipe e custos e na Nova proposta (passo "Quem vai com você?"): com
  assistentes, aparece "Dias de cada assistente" (0 = todos os dias). `orcamento_completo(..., dias_assistente=N)`:
  a assistente recebe só N dias × horas_dia; as horas que sobram ficam com a organizer. O valor da hora continua só
  em Sua hora > Taxas (o campo mostra o valor como aviso). Testes: `tests/test_dias_assistente.py`.

## Cadastros no Candeia CRM (07/12/2026, sessão 00)
- Rota só leitura `GET /admin/cadastros?dias=N` (`utils/cadastros_crm.py`), cabeçalho `X-Funil-Chave` (mesma `PLANNER_FUNIL_CHAVE`).
  Sai nome, e-mail, telefone, WhatsApp aceito, canal, UTM e plano das contas novas, sem admin nem `PLANNER_FUNIL_EXCLUIR`.
- Quem chama é a função `crm-cadastros` do CRM (repo Candeia_Tec) a cada 15 min, para os cadastros aparecerem em Hub → Leads.

## Onde paramos (04/12/2026) — LER PRIMEIRO
- **PDF da proposta (publicado em 07/12, `0c9819b`):** embaixo do botão "Aprovar pelo WhatsApp" sai "Não abriu? Chame no WhatsApp (número)"
  (`Doc.rodape` em `utils/pdf_docs.py`). O Adobe no Android abre o link `wa.me` no navegador dele e não chega no WhatsApp; `whatsapp://`
  e `intent://` também não funcionam lá (testado pela dona). O link do botão está certo; a linha é só a saída para quem não consegue.
- **Relatório de teste de 07/12 (publicado em 07/12):** agenda no Plano Grátis abre o convite do Pro no toque em "Novo compromisso"
  (o bloqueio de plano nunca mais sai como "erro de banco": `database.py` sobe `ContaSomenteLeitura`, `app.py` engole); DAS vencido antes
  do cadastro fica `antes` (não atrasado) em `das_do_ano(..., desde=)` — só no site, a API `/impostos` não mudou; sinal das boas-vindas
  vai para a Precificação; "calcular meu preço" feito quando há precificação salva; "Baixar manual (PDF)". Ficaram de fora: diária
  563×564, prévia R$ 2.070, colar texto no nome. A conta de teste teste.puto@example.com segue criada (apagar só com o sim da dona).
- **Lentidão (07/12):** menu e "+" usam `on_click` (antes cada clique montava o site 2 vezes); CSS de `data-stale` mostra "Carregando…"
  após 0,4 s; cada execução grava `[tempo] <tela> total=… menu=… pagina=…` no registro do Render. Próximo passo: ler esses tempos
  e decidir entre guardar consultas repetidas ou plano maior no Render (hoje Starter, 0,5 CPU / 512 MB).
- **Funil x Plano Grátis:** `teste_terminado_sem_assinar` inclui quem está no Plano Grátis e nunca pôs o cartão (não é teste que acabou).
  Em 07/12: 22 contas novas (desde 05/12) na regra do cartão, 15 viram planos, 1 abriu o checkout, 0 assinaram.
- **Contas fora do funil (07/12):** a dona mandou a lista de e-mails de teste/da casa e ela foi gravada na `PLANNER_FUNIL_EXCLUIR` da API (substituiu o valor anterior, que não dava para ler). Vale para o funil, os cadastros do CRM e os contatos da Clara. Para incluir mais: editar a variável no Render (e-mails separados por vírgula), nunca no código.
- **E-mail de boas-vindas pelo app (07/12):** a API (plannerorganiza-api) estava com uma `BREVO_API_KEY` que não existe mais (erro 401 "Key not found"); só o site enviava. A dona colou na API a mesma chave do site em 07/12 e o envio voltou. A conta do app que ficou sem e-mail recebeu pelo Shell da API: `python -c "from utils import boas_vindas as b; print(b._enviar(EMAIL, NOME))"`. Remetente: contato@plannerorganiza.com.br (verificado na Brevo).
- **HTML do Streamlit para o Google (06/12):** `utils/index_streamlit.py`, chamado no `app.py` antes do `set_page_config`, reescreve
  `streamlit/static/index.html` uma vez por processo: título "Planner Organiza · Entrar", descrição, `noindex` (a busca pela marca deve cair na
  landing) e aviso de JavaScript em português. Antes o Google mostrava "Streamlit". Testes: `tests/test_index_streamlit.py`.
- **PDF do topo da proposta concluída (04/12):** em `finalizada`, o botão do topo é "Relatório da cliente" (fechamento); antes baixava a proposta.
  A proposta continua em Relatórios PDF ("Baixar proposta"). Nas outras situações nada mudou. O app já fazia certo. Teste: `tests/test_pdf_topo_proposta.py`.
- **Origem do anúncio no login do Google (no ar desde 04/12, 08h55, `ddc11e8`):** `salvar_rascunho` guarda UTMs, tema e `ref` na coluna `origem` de
  `onboarding_rascunhos`; `recuperar_origem` devolve à sessão na volta do Google e no `?onb=`, **antes** do cadastro (dentro de `concluir` é tarde).
  Dentro do Instagram/Facebook (`navegador_interno`, pelo User-Agent) não há botão do Google, só e-mail. Testes: `tests/test_origem_google.py` (258 no total).
  Falta: conta nova pelo Google de verdade e o link aberto no Instagram num celular real (a dona faz).
  Limite conhecido: quem toca em "Já tem conta? Entrar" e cria a conta pelo Google ali não tem rascunho e fica sem origem.
- **Parte B do pedido de medição do OpenBot** (contas de teste fora da Meta, ordem dos avisos do Stripe e outros): NÃO feita, fica para outra sessão.
- **Cartão depois da proposta LIGADO no site em 03/12** (`CARTAO_APOS_PROPOSTA=1` no Render, junto com os textos da landing). O log do site mostra
  `[checkout teste] pronto` na 1ª visita às boas-vindas de cada processo; se mostrar INDISPONÍVEL, conta nova cai nos 7 dias sem cartão.
  Para desligar: tirar a variável E voltar os textos da landing. **Cadastro de verdade com cartão feito pela dona em 04/12, 07h53**: conta, cartão e StartTrial registrados. Apps: ainda 7 dias sem cartão.
- **Plano Grátis (acertos de 03/12, do 1º cadastro de verdade da dona):** os menus abrem e mostram tudo; o convite para assinar só aparece quando tenta
  gravar (janela) ou dentro de uma janela (aviso rápido), nunca os dois. `_LIBERADAS` em `utils/somente_leitura.py` inclui os registros do sistema (funil,
  acesso, indicação, convite): tabela nova que o site grava sozinho precisa entrar ali, senão o aviso volta em qualquer clique.
- Tela "Agora é só enviar" em duas colunas no computador; clicar num menu sai dela. CSS das boas-vindas preso ao `stMain` (pintava o menu de preto).
- Conexão caída: `app.py` mostra "Sem conexão. Reconectando…" e uma linha dourada enquanto processa (a barra do Streamlit fica escondida).
- Plano e cobrança (`pages/plano.py`): planos em cards. No Plano Grátis o `st.radio` `pl_teste_plano` vira 3 cards por CSS, com o resumo da cobrança (`pl_resumo`) e o quadro `INCLUI` (benefícios, o mesmo nas duas situações).
- "Gerenciar assinatura" e "Começar 7 dias grátis" vão ao Stripe com um clique, na mesma aba (`_ir_para` em `pages/plano.py`).
- **Medição da Meta no site (03/12):** `rastreamento.assinatura_do_site` manda StartTrial (pôs o cartão) e Purchase (1º pagamento) com o valor do plano
  (`PRECOS`; mudou preço, mudar ali), uma vez por conta, só do que o webhook do Stripe gravou (`teste_cartao`, `assinou`). Pro de cortesia, estorno e compra
  pelo celular não contam. O aviso sai do navegador quando a pessoa **abre o site** depois do fato: quem pagou e não voltou ao site não aparece na Meta.
- **Stripe (03/12):** a página "Gerenciar assinatura" ganhou título, Termos, Privacidade e volta para o site. Estorno feito pela API fica parado até
  alguém aprovar no próprio Stripe (`approval_required`): **não repetir o pedido**, conferir `amount_refunded` antes. Imagem de produto não vai pelo Executor
  (a lista `images` dá HTTP 400): pôr no painel, junto com logo, cores e nome público.
- **E-mail de boas-vindas de quem cria a conta pelo app não sai**: 13 de 13 deram HTTP 401 na Brevo (pelo site, 16 de 16 saíram). A `BREVO_API_KEY` do serviço
  `plannerorganiza-api` no Render está errada; copiar a do serviço do site. Conferir em `eventos_funil` (`boas_vindas_ok` / `boas_vindas_erro`).
- **Tabelas sem uso** (03/12, todas vazias): `users` e `subscriptions` (nenhum código usa) e `usuarios` (legada, ainda citada em `utils/models.py`). As contas ficam em `perfis`.
- Cartão com 7 dias grátis: checkouts de R$ 0,00 abertos, nenhum concluído ainda. O pagamento de R$ 59,90 de 03/12 foi uma assinatura comum de conta antiga (o webhook liberou o Pro).
- Nome do PDF com acento (`ui.publicar_pdf`): a pessoa vê "Proposta_João_1.pdf"; no endereço vai sem acento.
- **Boas-vindas do site com uma informação por tela** (03/12), na ordem do app: `ordem_de` e telas `_t_*` em `utils/onboarding_novo.py`. O estilo
  vai num `<style>` só (vários seguidos vazam como texto). Cabe sem rolar em 360x640, menos a criação de conta, que passa 7 px do fim.
  Testes: `tests/test_onboarding_telas.py` (239 no total). Banco de teste vazio dá "relation perfis does not exist": rodar o `create_all`.
- Assistente cobrada **à parte** em tudo (decisão da dona): o preço da personal fica inteiro e somam as horas das assistentes × o valor
  da hora delas (R$ 30 de partida, ajustável), sem margem. Vale em Precificação, Nova proposta (`orcamento_completo`), onboarding do
  site e do app 1.0.25. Só o onboarding do app até a 1.0.24 (que não manda `assist_hora`) usa a conta antiga (`preco_projeto`).
- **Cartão depois da proposta** (`utils/plano_gratis.py`, `utils/checkout_teste.py`, tela em `pages/plano.py`): conta nova marcada com
  `cartao` em `perfis.onboarding` não ganha os 7 dias automáticos: fica no Plano Grátis (Precificação + 1ª proposta com PDF) até pôr o
  cartão, e aí tem 7 dias de Pro com cobrança no fim. Contas sem a marca não mudam; convite segue valendo sem cartão.
  - Site: ligado em 03/12 (ver acima).
  - App: liga sozinho quando a loja oferece o teste (ver o CLAUDE.md do planner-app).
- Testes no PC sem Docker: pacote npm `embedded-postgres` na porta 5499 com SSL (233 testes passando em 02/12; em banco novo, a 1ª rodada falha em
  `test_admin_funil` por falta de coluna: rodar de novo).
- **Falha de segurança corrigida (02/12)**: `PUT /propostas/{id}` com `status` usava SQL direto sem conferir a conta (outra conta podia mudar a
  situação e gerar lançamento). Agora `_exigir_proposta` em `api/router.py`; `tests/test_isolamento_contas.py` tenta todas as rotas de proposta
  com outra conta. Regra: SQL direto com id vindo do endereço sempre confere `usuario_id` (o filtro automático só vale para o ORM).
- Onboarding sem nome de empresa: `gravar` usa o nome da personal (antes a proposta saía com "Planner Organiza" no topo).
- Relatório de vendas do app (`/pdf/proposta/{id}/produtos`) e PDF da venda ligada a proposta mostravam o id interno (394); agora mostram o
  número da proposta, como o site. 
- Número das vendas (`utils/numero_venda.py`): toda venda tem `vendas.numero`, 1, 2, 3... por conta, dado pelo próprio banco ao gravar
  (gatilho `vendas_numerar`; o engine é AUTOCOMMIT, trava em Python não segura). As 11 antigas foram numeradas pela data (conferido em produção em 02/12). PDF de venda avulsa sai como "Venda Nº 001"; ligada a proposta, "Produtos" com o número da proposta. Lançamentos antigos do
  Financeiro com "Venda #id" na descrição não foram reescritos.
- Editar o valor ou o sinal de proposta finalizada não mexe nos lançamentos do Financeiro (a dona sabe; sem decisão de mudar).
- O resto do estado de 30/11 está na branch `claude/dreamy-bohr-1tib91` (o botão "Entre para baixar o Planner" já está no ar) e no
  CLAUDE.md do planner-app.

## Onde paramos antes (26/11/2026)
- `main` = o que está no ar (publicado até 25/11: PDFs novos, login por cookie, telas reais, onboarding com boas-vindas,
  Nova proposta sem retroativo e com Cliente nova completa).
- 28/11: publicados "Dias de cada assistente" e a Cléo só para a Agenda (`utils/cleo.py`: só a ferramenta
  preencher_compromisso; salvar/fechar só valem no formulário de compromisso). 181 testes.
- Render: a dona ainda vai pôr o Health Check Path `/_stcore/health` no serviço do site.
- Google Play pediu login de revisão: conta `contato+revisao@candeiatec.com.br` criada pela dona (7 dias grátis bastam).
- Redes sociais (Upload-Post): carrossel e stories das telas reais publicados em 25/11 nos perfis PlannerOrganiza e
  Tamaracavalcante; stories diários agendados até 08/12 (detalhes no CLAUDE.md do planner-app).

- Contato público do site e dos textos legais: `contato@candeiatec.com.br` (desde 19/11/2026).
- Testes na nuvem: Postgres 16 numa pasta fora do scratchpad, certificado autoassinado e `ssl=on` na porta 5499. No PC
  (Windows) use um Postgres local ou o Docker com SSL ligado.
- Na landing (LandingPage_Planner) ainda falta: remetente `contato@candeiatec.com.br` no Brevo e tirar uma senha de
  banco que ficou escrita no código (ver o CLAUDE.md de lá).
- Ainda não feito nos apps: 10% no anual para indicadas (produto/oferta própria nas lojas + RevenueCat); não entrou na 1.0.20.

## Complemento (26/11/2026, sessão do Financeiro/Candeia Tec)
- Render: ainda existe o serviço de teste `plannerorganizer-teste` (srv-dbcc6jt9fdbs73ci1d20, plano free), ligado à
  branch `claude/festive-noether-ebu73p` do histórico antigo. Não é usado: **decidir** se suspende ou apaga (só com ela).
- GitHub Actions: além de `lembretes-diarios.yml`, há `backup-banco.yml` (backup do banco).

