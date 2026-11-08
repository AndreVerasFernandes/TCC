"""
Validação da distribuição de peso retornada pela LLM.

Regras:
  1. Deve existir ao menos um alimento identificado.
  2. O desvio entre a soma dos pesos da LLM e o peso da balança deve ficar
     dentro da tolerância (%). Acima disso → ErroDistribuicaoPeso.
  3. Dentro da tolerância, aplica-se um AJUSTE PROPORCIONAL: cada item (peso,
     kcal e macros) é multiplicado por fator = peso_balança / soma_LLM, de
     modo que a soma final seja EXATAMENTE o peso da balança.
  4. Gera alertas de coerência nutricional (não bloqueantes).

Funções puras (sem I/O) → fáceis de testar.
"""

from backend.llm.excecoes import ErroDistribuicaoPeso, ErroNenhumAlimento
from backend.llm.schemas_llm import (
    AnalisePratoLLM,
    ItemAlimentarFinal,
    ResultadoValidacaoPeso,
    TotaisNutricionais,
)

_CAMPOS_NUTRICIONAIS = ("calorias_kcal", "proteinas_g", "carboidratos_g", "gorduras_g", "fibras_g")

# Limiares dos alertas de coerência
_DESVIO_MAX_KCAL_MACROS = 0.25   # 25% entre kcal informada e 4P + 4C + 9G
_KCAL_MINIMA_PARA_CHECAR = 20.0  # ignora itens muito pequenos (ruído)
_CONFIANCA_MINIMA = 0.5


def _r1(valor: float) -> float:
    """Arredonda para 1 casa decimal."""
    return round(valor, 1)


def validar_distribuicao_peso(
    analise: AnalisePratoLLM,
    peso_total_balanca: float,
    tolerancia_percentual: float,
) -> ResultadoValidacaoPeso:
    """
    Valida e faz convergir a distribuição de peso da LLM.

    Lança:
        ErroNenhumAlimento   — lista de itens vazia.
        ErroDistribuicaoPeso — desvio acima da tolerância.
    """
    if peso_total_balanca <= 0:
        raise ValueError("peso_total_balanca deve ser maior que zero.")

    if not analise.itens:
        raise ErroNenhumAlimento("Nenhum alimento foi identificado na imagem.")

    soma_llm = sum(item.peso_estimado_g for item in analise.itens)
    if soma_llm <= 0:
        raise ErroDistribuicaoPeso(
            "A LLM atribuiu peso zero a todos os itens.",
            soma_itens_g=soma_llm,
            peso_total_g=peso_total_balanca,
        )

    desvio_pct = abs(soma_llm - peso_total_balanca) / peso_total_balanca * 100
    if desvio_pct > tolerancia_percentual:
        raise ErroDistribuicaoPeso(
            f"A soma dos pesos dos itens ({soma_llm:.1f} g) diverge "
            f"{desvio_pct:.1f}% do peso da balança ({peso_total_balanca:.1f} g); "
            f"tolerância máxima: {tolerancia_percentual:.1f}%.",
            soma_itens_g=soma_llm,
            peso_total_g=peso_total_balanca,
        )

    # ── Ajuste proporcional ──────────────────────────────────────────────────
    fator = peso_total_balanca / soma_llm
    itens_finais: list[ItemAlimentarFinal] = []
    for item in analise.itens:
        dados = item.model_dump()
        dados["peso_original_llm_g"] = _r1(item.peso_estimado_g)
        dados["peso_estimado_g"] = _r1(item.peso_estimado_g * fator)
        for campo in _CAMPOS_NUTRICIONAIS:
            dados[campo] = _r1(dados[campo] * fator)
        itens_finais.append(ItemAlimentarFinal(**dados))

    # Corrige o resíduo de arredondamento no maior item → soma exata
    residuo = _r1(peso_total_balanca - sum(i.peso_estimado_g for i in itens_finais))
    if residuo != 0:
        maior = max(itens_finais, key=lambda i: i.peso_estimado_g)
        maior.peso_estimado_g = _r1(maior.peso_estimado_g + residuo)

    totais = TotaisNutricionais(
        **{campo: _r1(sum(getattr(i, campo) for i in itens_finais)) for campo in _CAMPOS_NUTRICIONAIS}
    )

    return ResultadoValidacaoPeso(
        itens=itens_finais,
        totais=totais,
        peso_total_balanca_g=_r1(peso_total_balanca),
        soma_pesos_llm_g=_r1(soma_llm),
        desvio_percentual=round(desvio_pct, 2),
        ajuste_aplicado=_r1(soma_llm) != _r1(peso_total_balanca),
        alertas=_gerar_alertas(itens_finais),
    )


def _gerar_alertas(itens: list[ItemAlimentarFinal]) -> list[str]:
    """Checagens de coerência nutricional (informativas, não bloqueiam)."""
    alertas: list[str] = []
    for item in itens:
        if item.confianca < _CONFIANCA_MINIMA:
            alertas.append(
                f"'{item.nome}': identificação com baixa confiança ({item.confianca:.2f})."
            )

        soma_macros = item.proteinas_g + item.carboidratos_g + item.gorduras_g + item.fibras_g
        if soma_macros > item.peso_estimado_g:
            alertas.append(
                f"'{item.nome}': soma de macronutrientes ({soma_macros:.1f} g) "
                f"excede o peso do item ({item.peso_estimado_g:.1f} g)."
            )

        if item.calorias_kcal >= _KCAL_MINIMA_PARA_CHECAR:
            kcal_macros = 4 * item.proteinas_g + 4 * item.carboidratos_g + 9 * item.gorduras_g
            desvio = abs(kcal_macros - item.calorias_kcal) / item.calorias_kcal
            if desvio > _DESVIO_MAX_KCAL_MACROS:
                alertas.append(
                    f"'{item.nome}': calorias informadas ({item.calorias_kcal:.0f} kcal) "
                    f"incoerentes com os macros ({kcal_macros:.0f} kcal)."
                )
    return alertas
