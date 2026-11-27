-- WARNING: This schema is for context only and is not meant to be run.
-- Table order and constraints may not be valid for execution.
-- Este é o estado atual do Banco. Pode ser alterado conforme necessidade para simplificar ou adequar.

CREATE TABLE public.dispositivo_iot (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  codigo character varying NOT NULL UNIQUE,
  descricao text,
  modelo_camera character varying,
  localizacao character varying,
  status USER-DEFINED NOT NULL DEFAULT 'ativo'::status_dispositivo,
  criado_em timestamp with time zone NOT NULL DEFAULT now(),
  atualizado_em timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT dispositivo_iot_pkey PRIMARY KEY (id)
);
CREATE TABLE public.paciente (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  codigo_interno character varying NOT NULL UNIQUE,
  nome character varying NOT NULL,
  data_nascimento date,
  sexo character CHECK (sexo = ANY (ARRAY['M'::bpchar, 'F'::bpchar, 'O'::bpchar])),
  leito character varying,
  ativo boolean NOT NULL DEFAULT true,
  criado_em timestamp with time zone NOT NULL DEFAULT now(),
  atualizado_em timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT paciente_pkey PRIMARY KEY (id)
);
CREATE TABLE public.refeicao (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  paciente_id uuid NOT NULL,
  tipo USER-DEFINED NOT NULL,
  status USER-DEFINED NOT NULL DEFAULT 'aguardando_imagem_pre'::status_refeicao,
  data_refeicao date NOT NULL DEFAULT CURRENT_DATE,
  hora_entrega timestamp with time zone,
  hora_retirada timestamp with time zone,
  observacoes text,
  criado_em timestamp with time zone NOT NULL DEFAULT now(),
  atualizado_em timestamp with time zone NOT NULL DEFAULT now(),
  CONSTRAINT refeicao_pkey PRIMARY KEY (id),
  CONSTRAINT refeicao_paciente_id_fkey FOREIGN KEY (paciente_id) REFERENCES public.paciente(id)
);
CREATE TABLE public.imagem (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  refeicao_id uuid NOT NULL,
  dispositivo_iot_id uuid NOT NULL,
  momento USER-DEFINED NOT NULL,
  r2_bucket character varying NOT NULL,
  r2_object_key character varying NOT NULL,
  formato character varying,
  tamanho_bytes bigint,
  hash_sha256 character varying,
  capturada_em timestamp with time zone NOT NULL DEFAULT now(),
  criado_em timestamp with time zone NOT NULL DEFAULT now(),
  url character varying,
  peso_balanca numeric,
  CONSTRAINT imagem_pkey PRIMARY KEY (id),
  CONSTRAINT imagem_refeicao_id_fkey FOREIGN KEY (refeicao_id) REFERENCES public.refeicao(id),
  CONSTRAINT imagem_dispositivo_iot_id_fkey FOREIGN KEY (dispositivo_iot_id) REFERENCES public.dispositivo_iot(id)
);
CREATE TABLE public.resultado (
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  refeicao_id uuid NOT NULL UNIQUE,
  alimentos_detectados jsonb NOT NULL DEFAULT '[]'::jsonb,
  percentual_ingestao numeric CHECK (percentual_ingestao >= 0::numeric AND percentual_ingestao <= 100::numeric),
  calorias_estimadas numeric,
  proteinas_g numeric,
  carboidratos_g numeric,
  gorduras_g numeric,
  fibras_g numeric,
  modelo_versao character varying,
  tempo_processamento_ms integer,
  analisado_em timestamp with time zone NOT NULL DEFAULT now(),
  criado_em timestamp with time zone NOT NULL DEFAULT now(),
  peso_total_ingerido numeric,
  CONSTRAINT resultado_pkey PRIMARY KEY (id),
  CONSTRAINT resultado_refeicao_id_fkey FOREIGN KEY (refeicao_id) REFERENCES public.refeicao(id)
);
