"""
Contratos Pydantic v2 da análise de prato.

Dois grupos de modelos:
  1. Contrato da LLM (ItemAlimentarLLM / AnalisePratoLLM)
     → enviado ao Gemini como JSON Schema (Structured Outputs) e usado
       para validar a resposta com `model_validate_json`.
  2. Contrato da API (ItemAlimentarFinal / AnalisePratoResposta)
     → resposta do endpoint, já com pesos validados/ajustados e totais.
"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


# ═════════════════════════════════════════════════════════════════════════════
# 1. CONTRATO DA LLM (Structured Output)
# ═════════════════════════════════════════════════════════════════════════════

class ItemAlimentarLLM(BaseModel):
    """Um alimento identificado visualmente no prato."""

    nome: str = Field(
        ...,
        description="Nome do alimento em português, incluindo o preparo. Ex.: 'arroz branco cozido'.",
    )
    confianca: float = Field(
        ..., ge=0, le=1,
        description="Confiança na identificação do alimento (0 a 1).",
    )
    area_visivel_percentual: float = Field(
        ..., ge=0, le=100,
        description="Percentual aproximado da área ocupada pelo item em relação à área total de comida visível.",
    )
    densidade_estimada_g_cm3: float = Field(
        ..., ge=0.01,
        description="Densidade estimada do alimento pronto, em g/cm³.",
    )
    peso_estimado_g: float = Field(
        ..., ge=0,
        description="Parcela do peso total da balança atribuída a este item, em gramas.",
    )
    calorias_kcal: float = Field(..., ge=0, description="Calorias do item para o peso estimado (kcal).")
    proteinas_g: float = Field(..., ge=0, description="Proteínas do item para o peso estimado (g).")
    carboidratos_g: float = Field(..., ge=0, description="Carboidratos do item para o peso estimado (g).")
    gorduras_g: float = Field(..., ge=0, description="Gorduras totais do item para o peso estimado (g).")
    fibras_g: float = Field(..., ge=0, description="Fibras alimentares do item para o peso estimado (g).")


class AnalisePratoLLM(BaseModel):
    """Resposta estruturada completa da LLM."""

    itens: list[ItemAlimentarLLM] = Field(
        ...,
        description="Lista de todos os alimentos visíveis no prato. Lista vazia se não houver comida.",
    )
    soma_pesos_g: float = Field(
        ..., ge=0,
        description="Soma de peso_estimado_g de todos os itens. Deve ser igual ao peso total da balança.",
    )
    observacoes: str = Field(
        ...,
        description="Observações curtas sobre a análise (itens ocultos, molhos, incertezas). Pode ser vazio.",
    )


# ═════════════════════════════════════════════════════════════════════════════
# 2. CONTRATO DA API (resposta do endpoint)
# ═════════════════════════════════════════════════════════════════════════════

class ItemAlimentarFinal(ItemAlimentarLLM):
    """Item após validação/ajuste proporcional do peso."""

    peso_original_llm_g: float = Field(
        ..., description="Peso que a LLM havia estimado antes do ajuste de convergência.",
    )


class TotaisNutricionais(BaseModel):
    """Somatório nutricional do prato."""

    calorias_kcal: float
    proteinas_g: float
    carboidratos_g: float
    gorduras_g: float
    fibras_g: float


class ResultadoValidacaoPeso(BaseModel):
    """Saída da validação de distribuição de peso (antes de persistir)."""

    itens: list[ItemAlimentarFinal]
    totais: TotaisNutricionais
    peso_total_balanca_g: float
    soma_pesos_llm_g: float
    desvio_percentual: float = Field(..., description="|soma LLM − balança| / balança × 100")
    ajuste_aplicado: bool
    alertas: list[str] = Field(default_factory=list)


class AnalisePratoResposta(BaseModel):
    """Representação completa da análise retornada pelo endpoint."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    refeicao_id: UUID | None
    dispositivo_iot_id: UUID | None
    peso_total_balanca_g: float
    itens: list[ItemAlimentarFinal]
    totais: TotaisNutricionais
    soma_pesos_llm_g: float
    desvio_percentual: float
    ajuste_aplicado: bool
    alertas: list[str]
    observacoes_llm: str | None
    modelo_versao: str
    tentativas: int
    tempo_processamento_ms: int
    r2_object_key: str
    criado_em: datetime


# ═════════════════════════════════════════════════════════════════════════════
# 3. CONTRATO DA ANÁLISE COMPARATIVA (entrega × devolução × dieta)
# ═════════════════════════════════════════════════════════════════════════════

class ItemComparativoLLM(ItemAlimentarLLM):
    """Alimento SERVIDO (foto da entrega), com grupo da dieta e quanto sobrou."""

    grupo: str = Field(
        ...,
        description="Grupo da dieta prescrita ao qual o alimento pertence: use EXATAMENTE um dos "
                    "nomes listados no prompt, ou 'Fora da prescrição'.",
    )
    percentual_restante: float = Field(
        ..., ge=0, le=100,
        description="Quanto deste alimento SOBROU na foto da devolução, em % do que foi servido "
                    "(0 = comeu tudo; 100 = não tocou).",
    )


class AlimentoRestritoLLM(BaseModel):
    """Alimento servido que conflita com alergia, modificação ou proibição do paciente."""

    nome: str = Field(..., description="Alimento identificado no prato.")
    restricao: str = Field(..., description="Restrição violada. Ex.: 'Alergia: Ovo', 'Sem lactose'.")


class AnaliseComparativaLLM(BaseModel):
    """Resposta estruturada da análise comparativa."""

    itens: list[ItemComparativoLLM] = Field(
        ..., description="Alimentos visíveis na foto da ENTREGA. Lista vazia se não houver comida.",
    )
    soma_pesos_g: float = Field(
        ..., ge=0, description="Soma de peso_estimado_g. Deve ser igual ao peso da entrega.",
    )
    soma_sobras_g: float = Field(
        ..., ge=0,
        description="Soma de peso_estimado_g × percentual_restante / 100. Deve ficar próxima do peso da devolução.",
    )
    alimentos_restritos: list[AlimentoRestritoLLM] = Field(
        ..., description="Alimentos que conflitam com as restrições do paciente. Lista vazia se nenhum.",
    )
    itens_nao_alimentares: list["ItemNaoAlimentarLLM"] = Field(
        ...,
        description="Contagem de objetos que não são comida em CADA foto (guardanapos, copos, talheres...). "
                    "Lista vazia se não houver nenhum.",
    )
    observacoes: str = Field(..., description="Incertezas relevantes da análise. Pode ser vazio.")


class ItemNaoAlimentarLLM(BaseModel):
    """Objeto que NÃO é comida visível no prato (guardanapo, copo, talher...)."""

    foto: str = Field(..., description="Em qual foto o objeto aparece: 'saida' ou 'retorno'.")
    tipo: str = Field(
        ...,
        description="Um destes: guardanapo, copo_descartavel, talher_descartavel, sache, "
                    "pote_descartavel, tampa, embalagem, outro.",
    )
    quantidade: int = Field(..., ge=0, le=50, description="Quantos objetos deste tipo aparecem nesta foto.")


AnaliseComparativaLLM.model_rebuild()
