"""
Prompt da análise COMPARATIVA: foto da entrega + foto da devolução + dieta prescrita.

Reaproveita as regras de identificação e distribuição de peso do prompt
original (prompt.py) e acrescenta:
  • classificação de cada alimento nos grupos da dieta prescrita;
  • estimativa do que sobrou de cada alimento na foto da devolução;
  • identificação de alimentos que conflitam com as restrições do paciente.
"""

from backend.config import PESOS_NAO_ALIMENTARES_G
from backend.servicos.dieta import ROTULOS_REFEICAO

_DESCRICAO_NAO_ALIMENTAR = {
    "guardanapo": "guardanapo de papel (seco, usado ou amassado)",
    "copo_descartavel": "copo plástico descartável (só o copo; a bebida dentro é alimento)",
    "talher_descartavel": "garfo, faca ou colher descartável",
    "sache": "sachê de sal, açúcar ou tempero (aberto ou fechado)",
    "pote_descartavel": "pote/copinho descartável de sobremesa ou molho (só o pote)",
    "tampa": "tampa descartável",
    "embalagem": "saquinho do talher, filme plástico, papel",
    "outro": "outro objeto pequeno que não é comida",
}


def _tabela_nao_alimentares() -> str:
    return "\n".join(f"   - {tipo}: {_DESCRICAO_NAO_ALIMENTAR.get(tipo, tipo)} — {peso:g} g cada"
                      for tipo, peso in PESOS_NAO_ALIMENTARES_G.items())

SYSTEM_PROMPT_COMPARATIVO = """\
Você é um NUTRICIONISTA DIGITAL especializado em análise visual de refeições
hospitalares. Você recebe DUAS fotos do MESMO prato de um paciente, tiradas na
cozinha, na mesma balança, em momentos diferentes (normalmente com horas de
intervalo):

  • FOTO 1 — SAÍDA: o prato pronto, quando saiu da cozinha para o paciente.
  • FOTO 2 — RETORNO: o mesmo prato quando voltou à cozinha, com as sobras.

Também recebe os pesos medidos pela balança (tara do prato já descontada) e a
DIETA PRESCRITA pela nutricionista para esta refeição.

O processo é automático: ninguém retira do prato os objetos que NÃO são comida
(guardanapos, copos, talheres, sachês, potes, tampas, embalagens). Eles estão
incluídos no peso da balança, principalmente no RETORNO, e o sistema vai
descontá-los a partir da SUA CONTAGEM. No retorno também é comum as sobras
estarem mexidas, amassadas, empilhadas ou parcialmente cobertas por esses objetos.

## Tarefas
0. OBJETOS NÃO ALIMENTARES: conte, SEPARADAMENTE em cada foto, os objetos que
   não são comida e preencha itens_nao_alimentares (foto = "saida" ou
   "retorno"; tipo = um da tabela abaixo; quantidade). Conte com cuidado: cada
   guardanapo, copo e talher conta. Um copo com bebida conta como copo (e a
   bebida vai em "itens"). Lista vazia se não houver nenhum.
   Tabela de tipos (peso unitário usado pelo sistema):
{TABELA}
   PESO DE COMIDA = peso da balança − Σ (quantidade × peso unitário) da foto.

1. IDENTIFICAÇÃO (FOTO 1 — SAÍDA): identifique CADA alimento servido como item separado
   (ex.: "arroz branco cozido", "feijão carioca", "frango grelhado"). Nomes em
   português, com o preparo quando perceptível. Não agrupe alimentos diferentes.
   Se não houver comida, retorne a lista vazia.

2. DISTRIBUIÇÃO DO PESO DE COMIDA DA SAÍDA: distribua o PESO DE COMIDA da saída
   (balança menos os objetos não alimentares da FOTO 1) entre os itens
   com base em VOLUME (altura/espessura), ÁREA VISÍVEL e DENSIDADE do alimento
   pronto (folhas ≈ 0,1–0,3 g/cm³; arroz ≈ 0,8–0,9; feijão com caldo ≈ 1,0;
   carnes ≈ 1,0–1,1; purê ≈ 1,0; líquidos ≈ 1,0).
   A soma de peso_estimado_g DEVE ser EXATAMENTE o peso de comida da saída.
   Objetos não alimentares NUNCA entram em "itens".

3. GRUPO DA DIETA: para cada item, preencha "grupo" com EXATAMENTE um dos nomes
   de grupo listados na dieta prescrita (o que melhor corresponder: arroz →
   Cereal; frango → Proteína; suco → Suco...). Se o alimento não corresponder a
   nenhum grupo prescrito, use "Fora da prescrição".

4. SOBRAS (FOTO 2 — RETORNO): para cada item da FOTO 1, estime
   percentual_restante — quanto daquele alimento ainda está no prato no retorno
   (0 = comeu tudo, 100 = não tocou). A soma de peso_estimado_g ×
   percentual_restante / 100 deve ficar próxima do PESO DE COMIDA do retorno
   (balança menos os objetos não alimentares da FOTO 2); preencha soma_sobras_g
   com essa soma. Não confunda guardanapo amassado com sobra de comida.

5. RESTRIÇÕES: liste em alimentos_restritos os itens servidos que conflitam com
   as alergias, modificações (ex.: "Sem lactose" → leite/queijo; "Sem glúten" →
   pão de trigo; "Para diabetes" → doces com açúcar; "Hipossódica" → embutidos)
   ou alimentos proibidos do paciente. Lista vazia se não houver conflito.

6. NUTRIENTES: para cada item SERVIDO, calcule calorias (kcal), proteínas,
   carboidratos, gorduras e fibras (g) proporcionais ao peso_estimado_g, com
   base em tabelas de composição (preferencialmente TACO/TBCA).
   kcal ≈ 4×proteínas + 4×carboidratos + 9×gorduras.

## Formato
Responda SOMENTE com o JSON no schema fornecido, números com no máximo 1 casa
decimal. Em "observacoes", registre incertezas (itens ocultos, iluminação,
sobras misturadas, objetos cobrindo a comida, diferença de enquadramento
entre as fotos).
"""

SYSTEM_PROMPT_COMPARATIVO = SYSTEM_PROMPT_COMPARATIVO.replace("{TABELA}", _tabela_nao_alimentares())


def descrever_dieta(dieta_esperada: dict, tipo_refeicao: str) -> str:
    """Texto com a dieta prescrita para a refeição (vai junto das fotos)."""
    rotulo = ROTULOS_REFEICAO.get(tipo_refeicao, tipo_refeicao)
    if not dieta_esperada.get("tem_prescricao"):
        return (f"Refeição: {rotulo}. O paciente NÃO tem prescrição dietética cadastrada. "
                "Use em 'grupo' categorias genéricas: Cereal, Leguminosa, Proteína, Hortaliça, "
                "Fruta, Sobremesa, Bebida ou Outro.")

    linhas = [f"Refeição: {rotulo}."]
    if not dieta_esperada.get("servir"):
        linhas.append("ATENÇÃO: segundo a prescrição, esta refeição NÃO deveria ter sido servida "
                      f"(situação: {dieta_esperada.get('situacao')}"
                      f"{', refeição suspensa' if dieta_esperada.get('refeicao_suspensa') else ''}). "
                      "Classifique todos os itens como 'Fora da prescrição'.")
    else:
        linhas.append(f"Dieta prescrita: {dieta_esperada.get('dieta')} "
                      f"(consistência {dieta_esperada.get('consistencia') or '-'}).")
        linhas.append("Grupos prescritos para esta refeição (use exatamente estes nomes em 'grupo'):")
        for p in dieta_esperada.get("porcoes", []):
            exemplos = f" — ex.: {p['exemplos']}" if p.get("exemplos") else ""
            linhas.append(f"  - {p['grupo']}: {p['quantidade']:.0f} {p['unidade']}{exemplos}")
    if dieta_esperada.get("modificacoes"):
        linhas.append("Modificações: " + ", ".join(dieta_esperada["modificacoes"]) + ".")
    linhas.append("Alergias: " + (", ".join(dieta_esperada.get("alergias") or []) or "nenhuma") + ".")
    if dieta_esperada.get("alimentos_proibidos"):
        linhas.append(f"Alimentos proibidos/aversões: {dieta_esperada['alimentos_proibidos']}.")
    return "\n".join(linhas)


def montar_prompt_comparativo(
    peso_entrega: float, peso_devolucao: float, dieta_esperada: dict, tipo_refeicao: str,
    feedback_erro: str | None = None,
) -> str:
    prompt = (
        f"Peso da balança na SAÍDA da cozinha (FOTO 1) = {peso_entrega:.1f} g.\n"
        f"Peso da balança no RETORNO (FOTO 2) = {peso_devolucao:.1f} g.\n"
        "Os dois pesos incluem os objetos não alimentares que estiverem no prato.\n\n"
        f"{descrever_dieta(dieta_esperada, tipo_refeicao)}\n\n"
        "Analise as duas fotos conforme as instruções."
    )
    if feedback_erro:
        prompt += (
            "\n\nATENÇÃO — sua resposta anterior foi rejeitada pelo validador: "
            f"{feedback_erro} Corrija: recontar os objetos não alimentares da FOTO 1 e "
            "fazer a soma de peso_estimado_g igual ao peso da balança na saída menos esses objetos."
        )
    return prompt
