"""
Comparação entre o que foi PRESCRITO, SERVIDO (foto + peso na entrega) e
CONSUMIDO (servido − sobra no retorno do prato à cozinha).

Funções puras (sem I/O) → fáceis de testar.

Definições usadas no TCC:
  percentual_ingestao              = (peso na saída − peso no retorno) / peso na saída × 100
  adequacao_servido_percentual     = Σ min(servido, prescrito) / Σ prescrito × 100
                                     (a cozinha serviu o que foi prescrito?)
  ingestao_vs_prescrito_percentual = Σ min(consumido, prescrito) / Σ prescrito × 100
                                     (o paciente comeu o que foi prescrito?)
  Por grupo: adequacao_percentual  = servido / prescrito × 100 (pode passar de 100%)

Observação: a balança mede gramas; para grupos prescritos em ml (sucos, sopas)
considera-se 1 ml ≈ 1 g.
"""

from backend.servicos.dieta import normalizar

FORA_DA_PRESCRICAO = "Fora da prescrição"

# Limiares dos alertas (ajustáveis)
INGESTAO_CRITICA = 25.0          # % abaixo disso → alerta alto
INGESTAO_BAIXA = 50.0            # % abaixo disso → alerta médio
GRUPO_FALTANDO = 50.0            # servido < 50% do prescrito
GRUPO_EXCESSO = 150.0            # servido > 150% do prescrito
MINIMO_FORA_PRESCRICAO_G = 10.0  # ignora itens muito pequenos fora da prescrição
TOLERANCIA_PESO_DEVOLUCAO = 1.02 # devolução até 2% acima da entrega = ruído da balança

# nutriente do item servido -> nome do campo consumido
_CONSUMIDOS = {
    "calorias_kcal": "calorias_consumidas_kcal",
    "proteinas_g": "proteinas_consumidas_g",
    "carboidratos_g": "carboidratos_consumidos_g",
    "gorduras_g": "gorduras_consumidas_g",
    "fibras_g": "fibras_consumidas_g",
}


def _r1(v: float) -> float:
    return round(v, 1)


def _alerta(tipo: str, gravidade: str, mensagem: str) -> dict:
    return {"tipo": tipo, "gravidade": gravidade, "mensagem": mensagem}


_FOTO_SAIDA = {"saida", "saída", "pre", "entrega", "foto 1", "1"}
_FOTO_RETORNO = {"retorno", "pos", "devolucao", "devolução", "foto 2", "2"}


def calcular_desconto_nao_alimentar(itens: list[dict], foto: str, pesos_unitarios: dict[str, float]) -> dict:
    """
    Soma o peso dos objetos não alimentares (guardanapo, copo, talher...) de uma foto.

    itens: [{"foto": "saida"|"retorno", "tipo": "...", "quantidade": n}] contados pela IA.
    foto: "saida" ou "retorno".
    pesos_unitarios: config.PESOS_NAO_ALIMENTARES_G (tipo desconhecido conta como "outro").
    """
    aceitos = _FOTO_SAIDA if foto == "saida" else _FOTO_RETORNO
    por_tipo: dict[str, int] = {}
    for item in itens or []:
        if normalizar(str(item.get("foto", ""))) not in aceitos or int(item.get("quantidade") or 0) <= 0:
            continue
        tipo = normalizar(str(item.get("tipo", ""))).replace(" ", "_")
        tipo = tipo if tipo in pesos_unitarios else "outro"
        por_tipo[tipo] = por_tipo.get(tipo, 0) + int(item["quantidade"])
    detalhes = [
        {"tipo": t, "quantidade": q, "peso_unitario_g": pesos_unitarios[t], "total_g": _r1(q * pesos_unitarios[t])}
        for t, q in sorted(por_tipo.items())
    ]
    return {"gramas": _r1(sum(d["total_g"] for d in detalhes)), "itens": detalhes}


def descrever_desconto(desconto: dict) -> str:
    return ", ".join(f"{d['quantidade']} {d['tipo'].replace('_', ' ')}" for d in desconto["itens"])


def calcular_sobras(servidos: list[float], percentuais_restantes: list[float], peso_pos: float) -> list[float]:
    """
    Converte o "% que sobrou" de cada item (estimado pela IA na foto da devolução)
    em gramas, fazendo a soma fechar com o peso da balança na devolução.

    - Nenhum item pode sobrar mais do que foi servido.
    - Se a IA não viu sobras mas a balança pesou algo, distribui proporcionalmente ao servido.
    """
    n = len(servidos)
    total_servido = sum(servidos)
    if n == 0 or peso_pos <= 0:
        return [0.0] * n
    if peso_pos >= total_servido:
        return [_r1(s) for s in servidos]

    brutos = [s * max(0.0, min(p, 100.0)) / 100 for s, p in zip(servidos, percentuais_restantes)]
    base = brutos if sum(brutos) > 0 else list(servidos)
    fator = peso_pos / sum(base)
    sobras = [min(s, b * fator) for s, b in zip(servidos, base)]

    # O limite "sobra <= servido" pode deixar a soma abaixo do peso da balança:
    # redistribui a diferença entre os itens com folga (de preferência os que a IA viu sobrar).
    for _ in range(5):
        residuo = peso_pos - sum(sobras)
        if residuo < 0.05:
            break
        folgas = [s - so for s, so in zip(servidos, sobras)]
        candidatos = [f if b > 0 else 0.0 for f, b in zip(folgas, base)]
        if sum(candidatos) <= 0:
            candidatos = folgas
        total = sum(candidatos)
        if total <= 0:
            break
        sobras = [min(s, so + residuo * c / total) for s, so, c in zip(servidos, sobras, candidatos)]
    return [_r1(x) for x in sobras]


def comparar(
    itens: list[dict],
    peso_pre: float,
    peso_pos: float,
    dieta_esperada: dict,
    alimentos_restritos: list[dict] | None = None,
    alertas_qualidade: list[str] | None = None,
) -> dict:
    """
    itens: alimentos servidos já validados (peso_estimado_g soma = peso_pre), cada um com
           nome, grupo, confianca, percentual_restante e os nutrientes do item servido.
    dieta_esperada: saída de servicos.dieta.montar_dieta_esperada.

    Retorna um dicionário com os campos da tabela `resultado`.
    """
    alertas: list[dict] = []
    porcoes = dieta_esperada.get("porcoes") or []
    grupos_prescritos = {normalizar(p["grupo"]): p for p in porcoes}

    # ── Sobras e consumo por item ────────────────────────────────────
    peso_pos_efetivo = min(max(peso_pos, 0.0), peso_pre)
    sobras = calcular_sobras(
        [i["peso_estimado_g"] for i in itens], [i.get("percentual_restante", 0) for i in itens], peso_pos_efetivo
    )
    alimentos = []
    for item, sobra in zip(itens, sobras):
        servido = item["peso_estimado_g"]
        consumido = max(0.0, servido - sobra)
        fracao = consumido / servido if servido > 0 else 0.0
        chave = normalizar(item.get("grupo", ""))
        grupo = grupos_prescritos[chave]["grupo"] if chave in grupos_prescritos else (
            item.get("grupo") if not porcoes and item.get("grupo") else FORA_DA_PRESCRICAO)
        alimentos.append({
            "nome": item["nome"],
            "grupo": grupo,
            "confianca": item.get("confianca"),
            "servido_g": _r1(servido),
            "sobra_g": _r1(sobra),
            "consumido_g": _r1(consumido),
            "percentual_restante_ia": item.get("percentual_restante"),
            "calorias_servidas_kcal": _r1(item.get("calorias_kcal", 0)),
            **{consumido_campo: _r1(item.get(n, 0) * fracao) for n, consumido_campo in _CONSUMIDOS.items()},
        })

    # ── Totais ───────────────────────────────────────────────────────
    def soma(campo):
        return _r1(sum(a[campo] for a in alimentos))

    percentual_ingestao = _r1((peso_pre - peso_pos_efetivo) / peso_pre * 100) if peso_pre > 0 else None

    # ── Comparação por grupo ─────────────────────────────────────────
    comparacao = []
    for p in porcoes:
        do_grupo = [a for a in alimentos if a["grupo"] == p["grupo"]]
        servido = sum(a["servido_g"] for a in do_grupo)
        consumido = sum(a["consumido_g"] for a in do_grupo)
        adequacao = servido / p["quantidade"] * 100 if p["quantidade"] > 0 else None
        comparacao.append({
            "grupo": p["grupo"], "unidade": p["unidade"], "prescrito_g": _r1(p["quantidade"]),
            "servido_g": _r1(servido), "consumido_g": _r1(consumido),
            "adequacao_percentual": _r1(adequacao) if adequacao is not None else None,
        })
        if adequacao is not None and adequacao < GRUPO_FALTANDO:
            alertas.append(_alerta("grupo_faltando", "media",
                                   f"{p['grupo']}: servido {servido:.0f} {p['unidade']} de "
                                   f"{p['quantidade']:.0f} prescritos ({adequacao:.0f}%)."))
        elif adequacao is not None and adequacao > GRUPO_EXCESSO:
            alertas.append(_alerta("excesso_servido", "baixa",
                                   f"{p['grupo']}: servido {servido:.0f} {p['unidade']} para "
                                   f"{p['quantidade']:.0f} prescritos ({adequacao:.0f}%)."))

    extras = {}
    for a in alimentos:
        if a["grupo"] not in {p["grupo"] for p in porcoes}:
            g = extras.setdefault(a["grupo"], {"servido_g": 0.0, "consumido_g": 0.0, "nomes": []})
            g["servido_g"] += a["servido_g"]
            g["consumido_g"] += a["consumido_g"]
            g["nomes"].append(a["nome"])
    for grupo, g in extras.items():
        comparacao.append({"grupo": grupo, "unidade": "g", "prescrito_g": 0.0, "servido_g": _r1(g["servido_g"]),
                           "consumido_g": _r1(g["consumido_g"]), "adequacao_percentual": None})
        if porcoes and grupo == FORA_DA_PRESCRICAO and g["servido_g"] >= MINIMO_FORA_PRESCRICAO_G:
            alertas.append(_alerta("fora_da_prescricao", "media",
                                   f"Servido fora da prescrição: {', '.join(g['nomes'])} ({g['servido_g']:.0f} g)."))

    total_prescrito = sum(p["quantidade"] for p in porcoes)
    if total_prescrito > 0:
        adequacao_servido = _r1(sum(min(c["servido_g"], c["prescrito_g"]) for c in comparacao) / total_prescrito * 100)
        ingestao_prescrito = _r1(sum(min(c["consumido_g"], c["prescrito_g"]) for c in comparacao) / total_prescrito * 100)
    else:
        adequacao_servido = ingestao_prescrito = None

    # ── Alertas gerais ───────────────────────────────────────────────
    if not dieta_esperada.get("tem_prescricao"):
        alertas.append(_alerta("sem_prescricao", "baixa", "Paciente sem prescrição dietética: análise sem comparação."))
    elif not dieta_esperada.get("servir"):
        motivo = "refeição suspensa" if dieta_esperada.get("refeicao_suspensa") else f"paciente em {dieta_esperada.get('situacao')}"
        alertas.append(_alerta("servida_indevidamente", "alta", f"Refeição servida, mas não deveria ({motivo})."))

    for r in alimentos_restritos or []:
        alertas.append(_alerta("alimento_restrito", "alta",
                               f"{r.get('nome')} conflita com a restrição: {r.get('restricao')}."))

    if peso_pos > peso_pre * TOLERANCIA_PESO_DEVOLUCAO:
        alertas.append(_alerta("peso_inconsistente", "alta",
                               f"Peso no retorno ({peso_pos:.0f} g) maior que na saída ({peso_pre:.0f} g). "
                               "Verifique itens que não são comida no prato (guardanapo, copos, tampa)."))

    if percentual_ingestao is not None and dieta_esperada.get("servir", True):
        if percentual_ingestao < INGESTAO_CRITICA:
            alertas.append(_alerta("baixa_ingestao", "alta", f"Ingestão de apenas {percentual_ingestao:.0f}% da refeição."))
        elif percentual_ingestao < INGESTAO_BAIXA:
            alertas.append(_alerta("baixa_ingestao", "media", f"Ingestão de {percentual_ingestao:.0f}% da refeição."))

    for texto in alertas_qualidade or []:
        alertas.append(_alerta("qualidade_analise", "baixa", texto))

    return {
        "alimentos_detectados": alimentos,
        "percentual_ingestao": percentual_ingestao,
        "peso_servido_g": _r1(peso_pre),
        "peso_sobra_g": _r1(peso_pos),
        "peso_total_ingerido": _r1(peso_pre - peso_pos_efetivo),
        "peso_prescrito_g": _r1(total_prescrito) if porcoes else None,
        "calorias_servidas_kcal": soma("calorias_servidas_kcal"),
        "calorias_estimadas": soma("calorias_consumidas_kcal"),
        "proteinas_g": soma("proteinas_consumidas_g"),
        "carboidratos_g": soma("carboidratos_consumidos_g"),
        "gorduras_g": soma("gorduras_consumidas_g"),
        "fibras_g": soma("fibras_consumidas_g"),
        "adequacao_servido_percentual": adequacao_servido,
        "ingestao_vs_prescrito_percentual": ingestao_prescrito,
        "comparacao_grupos": comparacao,
        "alertas": alertas,
    }
