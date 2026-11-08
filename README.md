# Monitoramento Nutricional Hospitalar

Backend do projeto de monitoramento do consumo alimentar de pacientes internados. A aplicação recebe dados de pacientes, refeições, dispositivos IoT e imagens de pratos, além de disponibilizar análise nutricional por meio de uma LLM multimodal.

## Arquitetura

O projeto é dividido em três partes principais atualmente:

- **API:** FastAPI, com validação de payloads usando Pydantic.
- **Banco de dados:** PostgreSQL gerenciado pelo Supabase e acessado pelo cliente PostgREST, sem ORM.
- **Armazenamento de imagens:** Cloudflare R2, compatível com a API S3. O banco guarda somente os metadados e a chave do objeto.

O fluxo geral é:

1. Cadastrar o paciente e o dispositivo IoT.
2. Registrar uma refeição para o paciente.
3. Enviar as imagens pré e pós-refeição ou enviar uma imagem diretamente para análise de prato.
4. Processar a imagem com o Google Gemini e o peso informado pela balança.
5. Persistir os alimentos identificados, os pesos ajustados e os totais nutricionais no Supabase.

## Estrutura do projeto

```text
backend/
	main.py                 # Aplicação FastAPI e registro das rotas
	config.py               # Configurações carregadas do ambiente
	storage.py              # Upload, URLs temporárias e remoção no R2
	api/
		schemas.py            # Contratos de entrada e saída da API
		rotas_*.py            # Endpoints por domínio
	llm/
		cliente_gemini.py     # Integração com o Google Gemini
		prompt.py             # Prompt da análise de prato
		schemas_llm.py        # Contratos da resposta da LLM
		validacao_peso.py     # Validação e ajuste dos pesos
	preprocessing/          # Pré-processamento de imagens
database/
	__init__.py             # Cliente Supabase compartilhado
	models/modelos.py       # Valores válidos dos enums do domínio
	sql/
		migracao_001_analise_prato.sql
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
| `analise_prato` | Análise multimodal com imagem, peso da balança e itens nutricionais. |

### Status e relacionamentos

Os tipos de refeição aceitos são `cafe_da_manha`, `lanche_manha`, `almoco`, `lanche_tarde`, `jantar` e `ceia`.

O status de uma refeição percorre normalmente:

```text
aguardando_imagem_pre -> aguardando_imagem_pos -> aguardando_analise -> analisada
```

O status `erro` pode ser usado para indicar falha no processamento. Cada refeição pode ter uma imagem para cada momento (`pre` e `pos`) e no máximo um registro em `resultado`.

### Migração de análise de prato

Depois de criar as tabelas-base do sistema, execute `database/sql/migracao_001_analise_prato.sql` no SQL Editor do Supabase. Ela cria a tabela `analise_prato`, índices para refeição/data/itens e referências opcionais para `refeicao` e `dispositivo_iot`.

A tabela armazena:

- peso total medido pela balança;
- itens identificados em JSONB;
- calorias, proteínas, carboidratos, gorduras e fibras;
- soma original dos pesos retornados pela LLM, desvio e indicação de ajuste;
- alertas e observações da análise;
- versão do modelo, número de tentativas e tempo de processamento;
- referência da imagem no R2, hash, formato e tamanho.

O arquivo de schema completo das tabelas-base não está presente atualmente em `database/sql`; portanto, a migração de análise deve ser executada somente depois que `paciente`, `refeicao`, `dispositivo_iot` e `imagem` já existirem no Supabase.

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

### Análise direta de prato

O endpoint `POST /analises-prato/` recebe multipart form com:

- `imagem`: JPEG, PNG ou WEBP;
- `peso_total_balanca`: peso líquido da comida em gramas;
- `refeicao_id`: opcional;
- `dispositivo_iot_id`: opcional.

A resposta da LLM é validada com Pydantic. A soma dos pesos dos alimentos precisa respeitar a tolerância configurada; quando necessário, os pesos e valores nutricionais são ajustados proporcionalmente para fechar com o peso da balança. Falhas na gravação do Supabase removem a imagem do R2 para evitar objetos órfãos.

