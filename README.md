# Monitoramento Nutricional Hospitalar

Os passos de instalação, configuração e execução estão descritos neste README.

Backend do projeto de monitoramento do consumo alimentar de pacientes internados. A aplicação recebe dados de pacientes, refeições, dispositivos IoT e imagens de pratos, além de disponibilizar análise nutricional por meio de uma LLM multimodal.

## Arquitetura

O projeto é dividido em três partes principais atualmente:

- **API:** FastAPI, com validação de payloads usando Pydantic.
- **Banco de dados:** PostgreSQL gerenciado pelo Supabase e acessado pelo cliente PostgREST, sem ORM.
- **Armazenamento de imagens:** Cloudflare R2, compatível com a API S3. O banco guarda somente os metadados e a chave do objeto.

O fluxo geral é:

```text
1. Nutricionista registra a dieta      → página /nutricionista → POST /prescricoes
2. Dieta gravada no banco              → prescricao (+ dieta_padrao / porcao_padrao)
3. Raspberry na cozinha: peso + foto  → botão SAÍDA (prato pronto) e, horas depois,
                                         botão RETORNO (prato com sobras); QR code identifica o paciente
4. Envio ao banco                      → POST /capturas (momento 'pre' = saída, 'pos' = retorno)
5. IA compara saída × retorno × dieta  (Gemini, duas fotos + pesos + dieta prescrita)
6. Resultado gravado                   → resultado (ingestão, adequação, grupos, alertas)
7. Dashboard                           → Power BI lendo as views vw_dashboard_*
```

## Estrutura do projeto

```text
backend/
	main.py                 # Aplicação FastAPI e registro das rotas
	config.py               # Configurações carregadas do ambiente
	storage.py              # Upload, URLs temporárias e remoção no R2
	static/
		nutricionista.html    # Página da nutricionista (servida em /nutricionista)
	api/
		schemas.py            # Contratos de entrada e saída da API
		rotas_*.py            # Endpoints por domínio
		rotas_prescricao.py   # Prescrição dietética
		rotas_captura.py      # Captura do Raspberry (foto + peso + QR)
	servicos/
		dieta.py              # Prescrição vigente e dieta esperada por refeição
		comparacao.py         # Cálculos prescrito × servido × consumido + alertas
		analise_refeicao.py   # Orquestra a análise comparativa (Gemini → resultado)
		tempo.py              # Fuso do hospital e refeição pelo horário
	llm/
		cliente_gemini.py     # Integração com o Google Gemini
		prompt.py             # Prompt da análise de prato
		prompt_comparativo.py # Prompt da análise entrega × devolução × dieta
		schemas_llm.py        # Contratos da resposta da LLM
		validacao_peso.py     # Validação e ajuste dos pesos
	preprocessing/          # Pré-processamento de imagens
database/
	__init__.py             # Cliente Supabase compartilhado
	models/modelos.py       # Valores válidos dos enums do domínio
	sql/
		Banco inicial.sql              # Schema-base de referência (não executar diretamente)
		migracao_002_prescricao.sql    # Prescrição, ajustes e views do Power BI
raspberry/
	fluxoSemEnvioPI.py      # Versão original (só captura local)
	fluxoComEnvioPI.py      # Captura + QR code + tara + envio para a API
	calibrar_hx711.py       # Calibração da balança + tara do prato
	tcc-captura.service     # Inicialização automática (systemd)
```

## Requisitos

- Python 3.11 ou superior
- Projeto Supabase configurado
- Bucket Cloudflare R2 configurado
- Chave da API do Google Gemini

## Instalação

Na raiz do projeto:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Crie um arquivo `.env` na raiz. O cliente do banco utiliza `SUPABASE_URL` e `SUPABASE_KEY`. A chave usada no backend deve ter permissão de serviço e não deve ser exposta em aplicações frontend.

```env
SUPABASE_URL=https://seu-projeto.supabase.co
SUPABASE_KEY=sua_service_role_key

SUPABASE_JWT_SECRET=seu_jwt_secret

GEMINI_API_KEY=sua_chave_gemini
GEMINI_MODELO=gemini-3.5-flash-lite
GEMINI_MAX_TENTATIVAS=2
IMAGEM_TAMANHO_MAX_MB=10
TOLERANCIA_PESO_PERCENTUAL=5

# Nomes atualmente lidos por backend/config.py
URL=https://seu-account-id.r2.cloudflarestorage.com
<ACCESS_KEY_ID>=sua_access_key
<SECRET_ACCESS_KEY>=sua_secret_key
R2_BUCKET=tcc
```

As credenciais e chaves reais não devem ser versionadas. Os nomes `URL`, `<ACCESS_KEY_ID>` e `<SECRET_ACCESS_KEY>` refletem a implementação atual de `backend/config.py`; se forem padronizados, o código de configuração e este exemplo devem ser atualizados em conjunto.

## Banco de dados

O Supabase fornece o PostgreSQL e o acesso REST utilizado pelo backend. As consultas são feitas com `db.table(...).select/insert/update/delete`, por meio da dependência `get_supabase`.

As entidades principais são:

| Tabela | Responsabilidade |
| --- | --- |
| `paciente` | Cadastro e situação de internação do paciente. |
| `refeicao` | Refeição do paciente, data, horários e status do fluxo. |
| `dispositivo_iot` | Raspberry Pi/câmera responsável pela captura. |
| `imagem` | Metadados das imagens pré e pós-refeição; o binário fica no R2. |
| `resultado` | Resultado nutricional associado à refeição. |
| `dieta_padrao` | Dietas do manual (Geral, Branda, Pastosa, Líquida completa, Líquida restrita). |
| `porcao_padrao` | Porção padrão por dieta × refeição × grupo de alimento (g ou ml). |
| `prescricao` | Dieta do paciente: vigência, situação, modificações, alergias, ajustes de porção, refeições suspensas, metas. |

### Status e relacionamentos

Os tipos de refeição aceitos são `cafe_da_manha`, `lanche_manha`, `almoco`, `lanche_tarde`, `jantar` e `ceia`.

O status de uma refeição percorre normalmente:

```text
aguardando_imagem_pre -> aguardando_imagem_pos -> aguardando_analise -> analisada
```

O status `erro` pode ser usado para indicar falha no processamento. Cada refeição pode ter uma imagem para cada momento (`pre` e `pos`) e no máximo um registro em `resultado`.

### Schema inicial e análise de prato

`database/sql/Banco inicial.sql` descreve tabelas-base como referência.

### Migração 002 — prescrição dietética e dashboard

Execute `database/sql/migracao_002_prescricao.sql` no SQL Editor do Supabase (depois das
tabelas-base). Ela pode ser executada mais de uma vez e:

- cria `dieta_padrao`, `porcao_padrao` (com 5 dietas e 77 porções de referência) e `prescricao`;
- adiciona `refeicao.prescricao_id` (a dieta em vigor no momento da entrega fica registrada);
- garante uma refeição por paciente/dia/tipo e uma imagem `pre` e uma `pos` por refeição;
- adiciona em `resultado` os campos da comparação (peso servido/sobra/prescrito, adequação,
  comparação por grupo, alertas);
- cria as views `vw_dashboard_*` usadas pelo Power BI.

Se já existirem refeições duplicadas (mesmo paciente, dia e tipo) ou duas imagens do mesmo
momento, remova-as antes, senão as restrições `UNIQUE` não são criadas.

> Os valores das dietas e porções são **ilustrativos** (modelo de referência) e podem ser
> editados direto nas tabelas `dieta_padrao` e `porcao_padrao`.

## Executando a API

```bash
uvicorn backend.main:app --reload
```

Por padrão, a API fica disponível em `http://127.0.0.1:8000`.

- Documentação Swagger: `http://127.0.0.1:8000/docs`
- Documentação ReDoc: `http://127.0.0.1:8000/redoc`
- Health check: `GET /`

## Endpoints

| Prefixo | Recursos |
| --- | --- |
| `/pacientes` | CRUD de pacientes e histórico de refeições. |
| `/refeicoes` | CRUD de refeições e fila de refeições pendentes. |
| `/imagens` | Upload, consulta de metadados e URL temporária do R2. |
| `/resultados` | Registro, consulta e atualização do resultado da IA. |
| `/dispositivos` | CRUD dos dispositivos IoT. |
| `/analises-prato` | Análise direta de imagem e peso com o Gemini. |
| `/prescricoes` | Configuração das dietas, registro de prescrição, prescrição vigente e dieta esperada. |
| `/capturas` | Rota única do Raspberry: foto + peso + código do QR. |
| `/refeicoes/{id}/analisar` | Reprocessa a análise comparativa de uma refeição. |
| `/pacientes/codigo/{codigo}/qrcode` | PNG do QR code para colar na bandeja. |
| `/nutricionista` | Página da nutricionista. |

### Análise direta de prato

O endpoint `POST /analises-prato/` recebe multipart form com:

- `imagem`: JPEG, PNG ou WEBP;
- `peso_total_balanca`: peso líquido da comida em gramas;
- `refeicao_id`: opcional;
- `dispositivo_iot_id`: opcional.

A resposta da LLM é validada com Pydantic. A soma dos pesos dos alimentos precisa respeitar a tolerância configurada; quando necessário, os pesos e valores nutricionais são ajustados proporcionalmente para fechar com o peso da balança. Falhas na gravação do Supabase removem a imagem do R2 para evitar objetos órfãos.


### Captura pelo Raspberry (`POST /capturas/`)

As duas fotos de cada prato são tiradas **na cozinha, em momentos diferentes**: quando o prato
sai pronto (saída) e quando volta com as sobras (retorno), normalmente horas depois.

Multipart form com `imagem`, `peso_g` (comida, **já sem a tara**), `codigo_paciente` (lido no QR
code), `codigo_dispositivo`, `momento` (`pre` = saída, `pos` = retorno) e, opcionalmente,
`capturada_em` e `tipo_refeicao`. Cabeçalho `X-API-Key` quando `DISPOSITIVO_API_KEY` estiver definido.

- **Saída (`pre`)**: cria a refeição. O tipo sai do horário local da saída
  (`JANELAS_REFEICAO` em `backend/config.py`, ajuste ao horário de distribuição do hospital) e a
  refeição guarda a prescrição em vigor. Um paciente pode ter mais de uma bandeja fora ao mesmo
  tempo (ex.: o lanche sai antes de o café voltar).
- **Retorno (`pos`)**: fecha a bandeja **mais antiga** do paciente que ainda não voltou, muda o
  status para `aguardando_analise` e roda a análise em segundo plano (`analisada` ou `erro`).
- Sem `momento` (Raspberry com um botão só), a API deduz: se há bandeja fora, é retorno.
- Bandejas fora há mais de `LIMITE_HORAS_DEVOLUCAO` são encerradas com status `erro`.

A resposta traz avisos para o operador (ex.: paciente em jejum, alergias).

### Análise comparativa

O Gemini recebe as duas fotos (saída e retorno), os dois pesos e a dieta prescrita para a refeição, e devolve os
alimentos servidos com peso, grupo da dieta, % que sobrou e nutrientes, além dos alimentos que
conflitam com alergias/restrições. O backend reaproveita a validação de peso existente
(`validacao_peso.py`), ajusta as sobras ao peso da devolução e calcula:

- **percentual_ingestao** = (peso na saída − peso no retorno) ÷ peso na saída;
- **adequacao_servido_percentual** = quanto do prescrito foi servido;
- **ingestao_vs_prescrito_percentual** = quanto do prescrito foi consumido;
- comparação por grupo e alertas (alimento restrito, servida em jejum, grupo faltando,
  excesso, fora da prescrição, baixa ingestão, peso inconsistente, descartáveis descontados).

### Desconto dos descartáveis

A IA **conta** os objetos não alimentares em cada foto (guardanapo, copo, talher, sachê, pote,
tampa, embalagem, outro) e o backend desconta `quantidade × peso unitário` do peso da balança:

```text
peso de comida = peso da balança − Σ (quantidade × peso unitário)   (separado para saída e retorno)
```

Os pesos unitários ficam em `PESOS_NAO_ALIMENTARES_G` (`backend/config.py`), com valores
iniciais aproximados. **Pesem os descartáveis usados no hospital** (ex.: 10 guardanapos juntos
÷ 10) e ajustem a tabela ou a variável de ambiente `PESOS_NAO_ALIMENTARES_G` (JSON).

Em `resultado` ficam os pesos brutos da balança, o desconto de cada foto e a contagem por tipo
(`itens_nao_alimentares`); `peso_servido_g`, `peso_sobra_g` e todos os percentuais já usam só
o peso de comida. Cada desconto gera um alerta informativo (`descartaveis_descontados`).

## Raspberry Pi

`raspberry/fluxoComEnvioPI.py` mantém a leitura do HX711 e a foto com `fswebcam` do script
original e acrescenta:

- **dois botões**: SAÍDA (GPIO17, pino 11 — o atual) e RETORNO (GPIO27, pino 13).
  Para usar só um botão, `PINO_BOTAO_RETORNO=""` (a API deduz saída/retorno);
- **tara fixa** do prato (`TARA_PRATO_G` ou `"tara_prato_g"` no `calibracao_hx711.json`);
- leitura do **QR code** da bandeja na própria foto (OpenCV);
- envio para `POST /capturas/`, com **fila offline** (reenvio automático, na ordem das capturas,
  quando a rede volta).

Como o processo é automático, **guardanapos, copos e talheres descartáveis ficam no prato**
e entram no peso. Veja "Desconto dos descartáveis" abaixo.

```bash
sudo apt install fswebcam python3-opencv python3-requests python3-lgpio python3-gpiozero
export API_URL=http://192.168.0.10:8000
export CODIGO_DISPOSITIVO=PI-01
python3 raspberry/calibrar_hx711.py
python3 raspberry/fluxoComEnvioPI.py
```

Configure também `DISPOSITIVO_API_KEY` se a API exigir autenticação do dispositivo. Para iniciar
sozinho ao ligar, configure o serviço `raspberry/tcc-captura.service` no systemd.

Cadastre o dispositivo antes (`POST /dispositivos/` com o mesmo `codigo`). Imprima o QR code
do paciente pela página da nutricionista (cerca de 4–5 cm) e cole na borda da bandeja, de
forma que apareça na foto.

## Dashboard (Power BI)

As views `vw_dashboard_*` são criadas por `database/sql/migracao_002_prescricao.sql` e podem ser
conectadas ao Power BI.

## Testes

```bash
pytest testes/test_analise_prato.py -v
```

Os testes simulam o Gemini, o R2 e o Supabase; não exigem conexão com serviços externos.
