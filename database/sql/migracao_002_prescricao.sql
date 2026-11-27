-- =====================================================================
-- Migração 002 — Prescrição dietética, captura pelo Raspberry,
--                análise comparativa e views para o Power BI
--
-- Executar no SQL Editor do Supabase DEPOIS das tabelas-base
-- (paciente, refeicao, imagem, resultado, dispositivo_iot).
-- Pode ser executada mais de uma vez (IF NOT EXISTS / ON CONFLICT).
--
-- Valores de dietas e porções são ILUSTRATIVOS (modelo de referência).
-- Os tipos de refeição seguem o enum já existente:
--   cafe_da_manha, lanche_manha, almoco, lanche_tarde, jantar, ceia
-- =====================================================================

-- ─── 1. Manual de dietas ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.dieta_padrao (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  nome varchar NOT NULL UNIQUE,
  consistencia varchar,
  descricao text,
  kcal_referencia integer,
  ativa boolean NOT NULL DEFAULT true,
  criado_em timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.porcao_padrao (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  dieta_padrao_id uuid NOT NULL REFERENCES public.dieta_padrao(id) ON DELETE CASCADE,
  tipo_refeicao varchar NOT NULL CHECK (tipo_refeicao IN
    ('cafe_da_manha','lanche_manha','almoco','lanche_tarde','jantar','ceia')),
  grupo varchar NOT NULL,                       -- ex.: Cereal, Proteína, Suco
  quantidade numeric NOT NULL CHECK (quantidade > 0),
  unidade varchar NOT NULL DEFAULT 'g' CHECK (unidade IN ('g','ml')),
  exemplos text,                                -- ex.: Arroz, macarrão
  ordem integer NOT NULL DEFAULT 0,
  CONSTRAINT porcao_padrao_unica UNIQUE (dieta_padrao_id, tipo_refeicao, grupo)
);

-- ─── 2. Prescrição do paciente ───────────────────────────────────────
-- Vale a partir de vigente_desde até ser substituída por outra mais recente.
CREATE TABLE IF NOT EXISTS public.prescricao (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  paciente_id uuid NOT NULL REFERENCES public.paciente(id) ON DELETE CASCADE,
  vigente_desde date NOT NULL DEFAULT CURRENT_DATE,
  situacao varchar NOT NULL DEFAULT 'liberada'
    CHECK (situacao IN ('liberada','jejum','suspensa','alta')),
  dieta_padrao_id uuid REFERENCES public.dieta_padrao(id),   -- obrigatória se liberada
  via varchar,                                               -- Oral, Enteral...
  modificacoes text[] NOT NULL DEFAULT '{}',                 -- Hipossódica, Sem lactose...
  alergias text[] NOT NULL DEFAULT '{}',
  alimentos_proibidos text,                                  -- aversões / proibidos (texto livre)
  refeicoes_suspensas text[] NOT NULL DEFAULT '{}',          -- ex.: {ceia}
  -- porções diferentes do padrão: [{"tipo_refeicao":"almoco","grupo":"Proteína","quantidade":150}]
  ajustes_porcao jsonb NOT NULL DEFAULT '[]'::jsonb,
  suplementos text,
  meta_kcal integer,
  meta_proteina_g integer,
  observacoes text,
  nutricionista varchar,                                     -- nome ou e-mail de quem prescreveu
  criado_em timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT prescricao_dieta_se_liberada CHECK (situacao <> 'liberada' OR dieta_padrao_id IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_prescricao_paciente_vigencia
  ON public.prescricao (paciente_id, vigente_desde DESC, criado_em DESC);

-- ─── 3. Refeição guarda a prescrição em vigor no momento da entrega ──
ALTER TABLE public.refeicao
  ADD COLUMN IF NOT EXISTS prescricao_id uuid REFERENCES public.prescricao(id);

-- Uma refeição por paciente/dia/tipo (a API do Raspberry depende disso)
DO $$ BEGIN
  ALTER TABLE public.refeicao
    ADD CONSTRAINT refeicao_unica_por_dia UNIQUE (paciente_id, data_refeicao, tipo);
EXCEPTION WHEN duplicate_object OR duplicate_table THEN NULL; END $$;

-- ─── 4. Imagem: no máximo uma 'pre' e uma 'pos' por refeição ─────────
DO $$ BEGIN
  ALTER TABLE public.imagem
    ADD CONSTRAINT imagem_unica_por_momento UNIQUE (refeicao_id, momento);
EXCEPTION WHEN duplicate_object OR duplicate_table THEN NULL; END $$;
COMMENT ON COLUMN public.imagem.peso_balanca IS
  'Peso da comida em gramas, já descontada a tara do prato (feito no Raspberry).';

-- ─── 5. Resultado da análise comparativa ─────────────────────────────
-- Colunas nutricionais existentes (calorias_estimadas, proteinas_g...) = o que foi INGERIDO.
ALTER TABLE public.resultado
  ADD COLUMN IF NOT EXISTS prescricao_id uuid REFERENCES public.prescricao(id),
  ADD COLUMN IF NOT EXISTS peso_servido_g numeric,
  ADD COLUMN IF NOT EXISTS peso_sobra_g numeric,
  ADD COLUMN IF NOT EXISTS calorias_servidas_kcal numeric,
  ADD COLUMN IF NOT EXISTS peso_prescrito_g numeric,
  -- quanto do prescrito foi servido (por grupo, limitado a 100% cada) — avalia a cozinha
  ADD COLUMN IF NOT EXISTS adequacao_servido_percentual numeric,
  -- quanto do prescrito o paciente realmente comeu — avalia o paciente
  ADD COLUMN IF NOT EXISTS ingestao_vs_prescrito_percentual numeric,
  -- [{"grupo","unidade","prescrito_g","servido_g","consumido_g","adequacao_percentual"}]
  ADD COLUMN IF NOT EXISTS comparacao_grupos jsonb NOT NULL DEFAULT '[]'::jsonb,
  -- [{"tipo","gravidade","mensagem"}]
  ADD COLUMN IF NOT EXISTS alertas jsonb NOT NULL DEFAULT '[]'::jsonb,
  ADD COLUMN IF NOT EXISTS observacoes_llm text,
  ADD COLUMN IF NOT EXISTS tentativas integer,
  -- Descartáveis (guardanapo, copo, talher...) contados pela IA e descontados do peso.
  -- peso_servido_g / peso_sobra_g já são SÓ comida; os brutos são os da balança.
  ADD COLUMN IF NOT EXISTS peso_bruto_saida_g numeric,
  ADD COLUMN IF NOT EXISTS peso_bruto_retorno_g numeric,
  ADD COLUMN IF NOT EXISTS desconto_nao_alimentar_saida_g numeric,
  ADD COLUMN IF NOT EXISTS desconto_nao_alimentar_retorno_g numeric,
  -- {"saida":[{"tipo","quantidade","peso_unitario_g","total_g"}], "retorno":[...]}
  ADD COLUMN IF NOT EXISTS itens_nao_alimentares jsonb NOT NULL DEFAULT '{}'::jsonb;

-- ─── 6. Dados de referência (dietas e porções) ───────────────────────
INSERT INTO public.dieta_padrao (nome, consistencia, descricao, kcal_referencia) VALUES
  ('Geral', 'Normal', 'Sem restrição de consistência. Para pacientes com mastigação e digestão preservadas.', 1800),
  ('Branda', 'Branda', 'Alimentos abrandados por cocção; sem frituras e sem vegetais crus.', 1800),
  ('Pastosa', 'Pastosa', 'Alimentos amassados, moídos ou em purê. Para dificuldade de mastigação.', 1600),
  ('Líquida completa', 'Líquida', 'Alimentos líquidos ou que se liquefazem na boca. Pós-operatório, disfagia.', 1300),
  ('Líquida restrita', 'Líquida restrita', 'Líquidos claros, sem resíduos, por curto período (preparo de exames, pós-operatório imediato).', 600)
ON CONFLICT (nome) DO NOTHING;

INSERT INTO public.porcao_padrao (dieta_padrao_id, tipo_refeicao, grupo, quantidade, unidade, exemplos, ordem)
SELECT d.id, v.tipo_refeicao, v.grupo, v.quantidade, v.unidade, v.exemplos, v.ordem
FROM (VALUES
  ('Geral', 'cafe_da_manha', 'Bebida láctea', 200, 'ml', 'Café com leite, leite', 1),
  ('Geral', 'cafe_da_manha', 'Pão ou cereal', 50, 'g', 'Pão francês, pão de forma', 2),
  ('Geral', 'cafe_da_manha', 'Acompanhamento', 20, 'g', 'Margarina, queijo, requeijão', 3),
  ('Geral', 'cafe_da_manha', 'Fruta', 100, 'g', 'Mamão, banana, melão', 4),
  ('Geral', 'lanche_manha', 'Fruta', 100, 'g', 'Maçã, laranja, banana', 5),
  ('Geral', 'almoco', 'Cereal', 120, 'g', 'Arroz, macarrão', 6),
  ('Geral', 'almoco', 'Leguminosa', 80, 'g', 'Feijão, lentilha', 7),
  ('Geral', 'almoco', 'Proteína', 100, 'g', 'Frango, carne, peixe, ovo', 8),
  ('Geral', 'almoco', 'Guarnição', 80, 'g', 'Legumes refogados, farofa', 9),
  ('Geral', 'almoco', 'Salada', 50, 'g', 'Alface, tomate, cenoura ralada', 10),
  ('Geral', 'almoco', 'Sobremesa', 80, 'g', 'Fruta ou doce', 11),
  ('Geral', 'almoco', 'Suco', 200, 'ml', 'Suco natural', 12),
  ('Geral', 'lanche_tarde', 'Bebida láctea', 200, 'ml', 'Café com leite, iogurte', 13),
  ('Geral', 'lanche_tarde', 'Pão ou biscoito', 40, 'g', 'Pão, biscoito', 14),
  ('Geral', 'lanche_tarde', 'Fruta', 100, 'g', 'Fruta da época', 15),
  ('Geral', 'jantar', 'Cereal', 120, 'g', 'Arroz, macarrão', 16),
  ('Geral', 'jantar', 'Leguminosa', 80, 'g', 'Feijão', 17),
  ('Geral', 'jantar', 'Proteína', 100, 'g', 'Frango, carne, peixe', 18),
  ('Geral', 'jantar', 'Guarnição', 80, 'g', 'Legumes', 19),
  ('Geral', 'jantar', 'Salada', 50, 'g', 'Folhas, legumes crus', 20),
  ('Geral', 'jantar', 'Sobremesa', 80, 'g', 'Fruta ou doce', 21),
  ('Geral', 'jantar', 'Suco', 200, 'ml', 'Suco natural', 22),
  ('Geral', 'ceia', 'Bebida', 150, 'ml', 'Chá, leite', 23),
  ('Geral', 'ceia', 'Biscoito', 20, 'g', 'Biscoito de água e sal', 24),
  ('Branda', 'cafe_da_manha', 'Bebida láctea', 200, 'ml', 'Café com leite', 25),
  ('Branda', 'cafe_da_manha', 'Pão', 50, 'g', 'Pão de forma, pão francês sem casca', 26),
  ('Branda', 'cafe_da_manha', 'Acompanhamento', 20, 'g', 'Margarina, queijo branco', 27),
  ('Branda', 'cafe_da_manha', 'Fruta macia', 100, 'g', 'Mamão, banana', 28),
  ('Branda', 'lanche_manha', 'Fruta macia ou cozida', 100, 'g', 'Banana, maçã cozida', 29),
  ('Branda', 'almoco', 'Cereal', 120, 'g', 'Arroz bem cozido, macarrão', 30),
  ('Branda', 'almoco', 'Leguminosa (caldo)', 80, 'g', 'Caldo de feijão', 31),
  ('Branda', 'almoco', 'Proteína cozida', 100, 'g', 'Frango cozido/desfiado, carne moída, peixe', 32),
  ('Branda', 'almoco', 'Legume cozido', 80, 'g', 'Cenoura, chuchu, abobrinha', 33),
  ('Branda', 'almoco', 'Sobremesa', 80, 'g', 'Fruta cozida, gelatina', 34),
  ('Branda', 'almoco', 'Suco', 200, 'ml', 'Suco natural coado', 35),
  ('Branda', 'lanche_tarde', 'Bebida láctea', 200, 'ml', 'Leite, iogurte', 36),
  ('Branda', 'lanche_tarde', 'Pão ou biscoito', 40, 'g', 'Biscoito de maisena', 37),
  ('Branda', 'lanche_tarde', 'Fruta macia', 100, 'g', 'Mamão', 38),
  ('Branda', 'jantar', 'Cereal', 120, 'g', 'Arroz bem cozido', 39),
  ('Branda', 'jantar', 'Leguminosa (caldo)', 80, 'g', 'Caldo de feijão', 40),
  ('Branda', 'jantar', 'Proteína cozida', 100, 'g', 'Frango, peixe', 41),
  ('Branda', 'jantar', 'Legume cozido', 80, 'g', 'Abóbora, chuchu', 42),
  ('Branda', 'jantar', 'Sobremesa', 80, 'g', 'Fruta cozida', 43),
  ('Branda', 'jantar', 'Suco', 200, 'ml', 'Suco coado', 44),
  ('Branda', 'ceia', 'Bebida', 150, 'ml', 'Chá, leite', 45),
  ('Branda', 'ceia', 'Biscoito', 20, 'g', 'Biscoito de maisena', 46),
  ('Pastosa', 'cafe_da_manha', 'Mingau ou bebida láctea', 250, 'ml', 'Mingau de aveia, leite', 47),
  ('Pastosa', 'cafe_da_manha', 'Pão macio umedecido', 30, 'g', 'Pão de forma sem casca', 48),
  ('Pastosa', 'cafe_da_manha', 'Fruta amassada', 100, 'g', 'Mamão, banana amassada', 49),
  ('Pastosa', 'lanche_manha', 'Fruta em purê', 100, 'g', 'Purê de maçã, vitamina', 50),
  ('Pastosa', 'almoco', 'Cereal pastoso', 120, 'g', 'Arroz papa', 51),
  ('Pastosa', 'almoco', 'Leguminosa liquidificada', 100, 'ml', 'Caldo de feijão batido', 52),
  ('Pastosa', 'almoco', 'Proteína moída', 80, 'g', 'Carne moída, frango desfiado fino', 53),
  ('Pastosa', 'almoco', 'Purê', 100, 'g', 'Purê de batata, abóbora', 54),
  ('Pastosa', 'almoco', 'Sobremesa pastosa', 80, 'g', 'Pudim, mingau, fruta amassada', 55),
  ('Pastosa', 'almoco', 'Suco', 200, 'ml', 'Suco natural', 56),
  ('Pastosa', 'lanche_tarde', 'Vitamina ou iogurte', 200, 'ml', 'Vitamina de fruta, iogurte', 57),
  ('Pastosa', 'jantar', 'Sopa cremosa', 350, 'ml', 'Creme de legumes com carne', 58),
  ('Pastosa', 'jantar', 'Sobremesa pastosa', 80, 'g', 'Gelatina, pudim', 59),
  ('Pastosa', 'ceia', 'Mingau ou leite', 200, 'ml', 'Mingau ralo, leite', 60),
  ('Líquida completa', 'cafe_da_manha', 'Bebida láctea', 250, 'ml', 'Leite, mingau ralo', 61),
  ('Líquida completa', 'lanche_manha', 'Suco', 200, 'ml', 'Suco de fruta', 62),
  ('Líquida completa', 'almoco', 'Sopa liquidificada', 400, 'ml', 'Sopa de legumes com carne batida', 63),
  ('Líquida completa', 'almoco', 'Suco', 200, 'ml', 'Suco de fruta', 64),
  ('Líquida completa', 'almoco', 'Sobremesa', 100, 'g', 'Gelatina, sorvete', 65),
  ('Líquida completa', 'lanche_tarde', 'Vitamina', 250, 'ml', 'Vitamina de fruta, iogurte batido', 66),
  ('Líquida completa', 'jantar', 'Sopa liquidificada', 400, 'ml', 'Sopa batida', 67),
  ('Líquida completa', 'jantar', 'Sobremesa', 100, 'g', 'Gelatina', 68),
  ('Líquida completa', 'ceia', 'Bebida láctea', 200, 'ml', 'Leite, mingau ralo', 69),
  ('Líquida restrita', 'cafe_da_manha', 'Chá', 200, 'ml', 'Chá de camomila, erva-doce', 70),
  ('Líquida restrita', 'lanche_manha', 'Água de coco', 200, 'ml', 'Água de coco', 71),
  ('Líquida restrita', 'almoco', 'Caldo coado', 300, 'ml', 'Caldo de legumes coado', 72),
  ('Líquida restrita', 'almoco', 'Gelatina', 100, 'g', 'Gelatina', 73),
  ('Líquida restrita', 'lanche_tarde', 'Suco coado', 200, 'ml', 'Suco de fruta coado', 74),
  ('Líquida restrita', 'jantar', 'Caldo coado', 300, 'ml', 'Caldo de legumes coado', 75),
  ('Líquida restrita', 'jantar', 'Gelatina', 100, 'g', 'Gelatina', 76),
  ('Líquida restrita', 'ceia', 'Chá', 200, 'ml', 'Chá', 77)
) AS v(dieta, tipo_refeicao, grupo, quantidade, unidade, exemplos, ordem)
JOIN public.dieta_padrao d ON d.nome = v.dieta
ON CONFLICT (dieta_padrao_id, tipo_refeicao, grupo) DO NOTHING;

-- ─── 7. Views para o Power BI ────────────────────────────────────────
-- Uma linha por refeição (analisada ou não)
CREATE OR REPLACE VIEW public.vw_dashboard_refeicoes
  WITH (security_invoker = on) AS
SELECT
  r.id                          AS refeicao_id,
  r.data_refeicao,
  r.tipo::text                  AS tipo_refeicao,
  CASE r.tipo::text
    WHEN 'cafe_da_manha' THEN 1 WHEN 'lanche_manha' THEN 2 WHEN 'almoco' THEN 3
    WHEN 'lanche_tarde' THEN 4 WHEN 'jantar' THEN 5 WHEN 'ceia' THEN 6 END AS ordem_refeicao,
  r.status::text                AS status_refeicao,
  r.hora_entrega,
  r.hora_retirada,
  EXTRACT(EPOCH FROM (r.hora_retirada - r.hora_entrega)) / 60 AS minutos_com_paciente,
  p.id                          AS paciente_id,
  p.codigo_interno,
  p.nome                        AS paciente,
  p.leito,
  pr.situacao,
  d.nome                        AS dieta,
  pr.via,
  array_to_string(pr.modificacoes, ', ') AS modificacoes,
  pr.meta_kcal,
  pr.meta_proteina_g,
  res.peso_prescrito_g,
  res.peso_servido_g,
  res.peso_sobra_g,
  res.peso_total_ingerido       AS peso_ingerido_g,
  res.percentual_ingestao,
  res.adequacao_servido_percentual,
  res.ingestao_vs_prescrito_percentual,
  res.calorias_servidas_kcal,
  res.calorias_estimadas        AS calorias_ingeridas_kcal,
  res.proteinas_g               AS proteinas_ingeridas_g,
  res.carboidratos_g            AS carboidratos_ingeridos_g,
  res.gorduras_g                AS gorduras_ingeridas_g,
  res.fibras_g                  AS fibras_ingeridas_g,
  COALESCE(jsonb_array_length(res.alertas), 0) AS qtd_alertas,
  res.modelo_versao,
  res.analisado_em,
  res.peso_bruto_saida_g,
  res.peso_bruto_retorno_g,
  res.desconto_nao_alimentar_saida_g,
  res.desconto_nao_alimentar_retorno_g
FROM public.refeicao r
JOIN public.paciente p          ON p.id = r.paciente_id
LEFT JOIN public.prescricao pr  ON pr.id = r.prescricao_id
LEFT JOIN public.dieta_padrao d ON d.id = pr.dieta_padrao_id
LEFT JOIN public.resultado res  ON res.refeicao_id = r.id;

-- Uma linha por refeição × grupo de alimento (prescrito × servido × consumido)
CREATE OR REPLACE VIEW public.vw_dashboard_grupos
  WITH (security_invoker = on) AS
SELECT
  res.refeicao_id,
  r.data_refeicao,
  r.tipo::text AS tipo_refeicao,
  r.paciente_id,
  p.nome       AS paciente,
  g.grupo,
  g.unidade,
  g.prescrito_g,
  g.servido_g,
  g.consumido_g,
  g.adequacao_percentual,
  CASE WHEN g.servido_g > 0 THEN round(g.consumido_g / g.servido_g * 100, 1) END AS aceitacao_percentual
FROM public.resultado res
JOIN public.refeicao r ON r.id = res.refeicao_id
JOIN public.paciente p ON p.id = r.paciente_id
CROSS JOIN LATERAL jsonb_to_recordset(res.comparacao_grupos) AS g(
  grupo text, unidade text, prescrito_g numeric, servido_g numeric,
  consumido_g numeric, adequacao_percentual numeric);

-- Uma linha por alimento identificado pela IA
CREATE OR REPLACE VIEW public.vw_dashboard_alimentos
  WITH (security_invoker = on) AS
SELECT
  res.refeicao_id,
  r.data_refeicao,
  r.tipo::text AS tipo_refeicao,
  r.paciente_id,
  p.nome       AS paciente,
  a.nome       AS alimento,
  a.grupo,
  a.servido_g,
  a.sobra_g,
  a.consumido_g,
  a.calorias_consumidas_kcal
FROM public.resultado res
JOIN public.refeicao r ON r.id = res.refeicao_id
JOIN public.paciente p ON p.id = r.paciente_id
CROSS JOIN LATERAL jsonb_to_recordset(res.alimentos_detectados) AS a(
  nome text, grupo text, servido_g numeric, sobra_g numeric,
  consumido_g numeric, calorias_consumidas_kcal numeric);

-- Uma linha por alerta
CREATE OR REPLACE VIEW public.vw_dashboard_alertas
  WITH (security_invoker = on) AS
SELECT
  res.refeicao_id,
  r.data_refeicao,
  r.tipo::text AS tipo_refeicao,
  r.paciente_id,
  p.nome       AS paciente,
  p.leito,
  al.tipo      AS tipo_alerta,
  al.gravidade,
  al.mensagem
FROM public.resultado res
JOIN public.refeicao r ON r.id = res.refeicao_id
JOIN public.paciente p ON p.id = r.paciente_id
CROSS JOIN LATERAL jsonb_to_recordset(res.alertas) AS al(tipo text, gravidade text, mensagem text);

-- Uma linha por paciente × dia: consumo total frente à meta
CREATE OR REPLACE VIEW public.vw_dashboard_consumo_diario
  WITH (security_invoker = on) AS
SELECT
  v.paciente_id,
  v.paciente,
  v.leito,
  v.data_refeicao,
  max(v.dieta)                                     AS dieta,
  count(*) FILTER (WHERE v.analisado_em IS NOT NULL) AS refeicoes_analisadas,
  round(sum(v.calorias_ingeridas_kcal), 0)         AS calorias_ingeridas_kcal,
  round(sum(v.proteinas_ingeridas_g), 1)           AS proteinas_ingeridas_g,
  round(avg(v.percentual_ingestao), 1)             AS media_percentual_ingestao,
  COALESCE(max(v.meta_kcal), max(d.kcal_referencia)) AS meta_kcal,
  round(sum(v.calorias_ingeridas_kcal)
        / NULLIF(COALESCE(max(v.meta_kcal), max(d.kcal_referencia)), 0) * 100, 1) AS percentual_meta_kcal,
  max(v.meta_proteina_g)                           AS meta_proteina_g
FROM public.vw_dashboard_refeicoes v
LEFT JOIN public.dieta_padrao d ON d.nome = v.dieta
GROUP BY v.paciente_id, v.paciente, v.leito, v.data_refeicao;
