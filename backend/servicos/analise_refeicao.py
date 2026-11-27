"""
Análise comparativa de uma refeição (passos 5 e 6 do fluxo):

  refeição com foto+peso da ENTREGA e da DEVOLUÇÃO
    → dieta prescrita em vigor na entrega
    → Gemini (duas fotos + pesos + dieta)
    → validação/ajuste do peso servido (mesma regra da análise de prato)
    → comparação prescrito × servido × consumido + alertas
    → tabela `resultado` (uma linha por refeição) e status 'analisada'

Chamado automaticamente após a devolução (POST /capturas) e manualmente por
POST /refeicoes/{id}/analisar (reprocessamento).
"""

import logging
import time
from datetime import datetime, timezone

from supabase import Client

from backend.config import (GEMINI_MAX_TENTATIVAS, GEMINI_MODELO, PESOS_NAO_ALIMENTARES_G,
                            TOLERANCIA_PESO_PERCENTUAL)
from backend.llm.cliente_gemini import analisar_refeicao_comparativa
from backend.llm.excecoes import ErroAnalisePrato, ErroDistribuicaoPeso, ErroNenhumAlimento, ErroParsingLLM
from backend.llm.schemas_llm import AnalisePratoLLM, ItemAlimentarLLM
from backend.llm.validacao_peso import validar_distribuicao_peso
from backend.servicos import dieta as svc_dieta
from backend.servicos.comparacao import calcular_desconto_nao_alimentar, comparar, descrever_desconto
from backend.storage import baixar_objeto

logger = logging.getLogger(__name__)

_CAMPOS_ITEM = set(ItemAlimentarLLM.model_fields)


class ErroRefeicaoIncompleta(ErroAnalisePrato):
    """Faltam fotos ou pesos para analisar a refeição."""


def _foto(imagens: list[dict], momento: str) -> dict:
    for img in imagens:
        if img["momento"] == momento:
            if img.get("peso_balanca") is None:
                raise ErroRefeicaoIncompleta(f"A foto '{momento}' não tem peso registrado.")
            return img
    raise ErroRefeicaoIncompleta(f"A refeição não tem a foto '{momento}'.")


def _mime(img: dict) -> str:
    formato = (img.get("formato") or "image/jpeg").lower()
    return "image/jpeg" if formato in ("image/jpg", "jpg", "jpeg") else formato


def _chamar_ia(foto_pre, bytes_pre, foto_pos, bytes_pos, peso_pre, peso_pos, esperado, tipo):
    """
    Gemini + desconto dos descartáveis + validação de peso, com novas tentativas
    para erros corrigíveis pela LLM.

    peso_pre / peso_pos são os pesos da BALANÇA (comida + descartáveis, sem o prato).
    O peso de COMIDA é: balança − (itens não alimentares contados pela IA × peso unitário).
    """
    feedback, ultimo_erro = None, None
    for tentativa in range(1, max(1, GEMINI_MAX_TENTATIVAS) + 1):
        try:
            analise = analisar_refeicao_comparativa(
                bytes_pre, _mime(foto_pre), bytes_pos, _mime(foto_pos),
                peso_pre, peso_pos, esperado, tipo, feedback,
            )
            nao_alimentares = [i.model_dump() for i in analise.itens_nao_alimentares]
            desconto_saida = calcular_desconto_nao_alimentar(nao_alimentares, "saida", PESOS_NAO_ALIMENTARES_G)
            desconto_retorno = calcular_desconto_nao_alimentar(nao_alimentares, "retorno", PESOS_NAO_ALIMENTARES_G)
            comida_saida = round(peso_pre - desconto_saida["gramas"], 1)
            comida_retorno = round(max(0.0, peso_pos - desconto_retorno["gramas"]), 1)
            if comida_saida <= 0:
                raise ErroNenhumAlimento("Descontados os descartáveis, não sobra peso de comida na saída.")

            # Reaproveita a validação original (soma = peso de comida, ajuste proporcional)
            base = AnalisePratoLLM(
                itens=[ItemAlimentarLLM(**i.model_dump(include=_CAMPOS_ITEM)) for i in analise.itens],
                soma_pesos_g=analise.soma_pesos_g,
                observacoes=analise.observacoes,
            )
            validacao = validar_distribuicao_peso(base, comida_saida, TOLERANCIA_PESO_PERCENTUAL)
            itens = [
                {**final.model_dump(), "grupo": original.grupo, "percentual_restante": original.percentual_restante}
                for final, original in zip(validacao.itens, analise.itens)
            ]
            pesos = {
                "comida_saida": comida_saida, "comida_retorno": comida_retorno,
                "desconto_saida": desconto_saida, "desconto_retorno": desconto_retorno,
            }
            return analise, validacao, itens, pesos, tentativa
        except (ErroParsingLLM, ErroDistribuicaoPeso) as e:
            logger.warning("Tentativa %d rejeitada: %s", tentativa, e.mensagem)
            feedback, ultimo_erro = e.mensagem, e
    raise ultimo_erro


def analisar_refeicao(db: Client, refeicao_id: str) -> dict:
    """Executa a análise comparativa e grava em `resultado`. Retorna a linha gravada."""
    resp = db.table("refeicao").select("*, imagem(*)").eq("id", refeicao_id).execute()
    if not resp.data:
        raise ErroRefeicaoIncompleta("Refeição não encontrada.")
    refeicao = resp.data[0]
    foto_pre, foto_pos = _foto(refeicao["imagem"], "pre"), _foto(refeicao["imagem"], "pos")
    peso_pre, peso_pos = float(foto_pre["peso_balanca"]), float(foto_pos["peso_balanca"])
    if peso_pre <= 0:
        raise ErroNenhumAlimento("Peso da entrega igual a zero: não há o que analisar.")

    # Dieta em vigor no momento da entrega (gravada na refeição)
    prescricao = svc_dieta.buscar_prescricao(db, refeicao["prescricao_id"]) if refeicao.get("prescricao_id") else None
    esperado = svc_dieta.dieta_esperada_da_prescricao(db, prescricao, refeicao["tipo"])

    inicio = time.perf_counter()
    bytes_pre = baixar_objeto(foto_pre["r2_object_key"])
    bytes_pos = baixar_objeto(foto_pos["r2_object_key"])
    analise, validacao, itens, pesos, tentativas = _chamar_ia(
        foto_pre, bytes_pre, foto_pos, bytes_pos, peso_pre, peso_pos, esperado, refeicao["tipo"])
    tempo_ms = int((time.perf_counter() - inicio) * 1000)

    calculo = comparar(
        itens, pesos["comida_saida"], pesos["comida_retorno"], esperado,
        alimentos_restritos=[r.model_dump() for r in analise.alimentos_restritos],
        alertas_qualidade=validacao.alertas,
    )
    for foto, chave in (("saída", "desconto_saida"), ("retorno", "desconto_retorno")):
        d = pesos[chave]
        if d["gramas"] > 0:
            calculo["alertas"].append({
                "tipo": "descartaveis_descontados", "gravidade": "baixa",
                "mensagem": f"Descontados {d['gramas']:.0f} g de itens não alimentares na {foto} "
                            f"({descrever_desconto(d)}).",
            })
    registro = {
        **calculo,
        "peso_bruto_saida_g": peso_pre,
        "peso_bruto_retorno_g": peso_pos,
        "desconto_nao_alimentar_saida_g": pesos["desconto_saida"]["gramas"],
        "desconto_nao_alimentar_retorno_g": pesos["desconto_retorno"]["gramas"],
        "itens_nao_alimentares": {"saida": pesos["desconto_saida"]["itens"],
                                  "retorno": pesos["desconto_retorno"]["itens"]},
        "refeicao_id": refeicao_id,
        "prescricao_id": prescricao["id"] if prescricao else None,
        "observacoes_llm": analise.observacoes,
        "modelo_versao": GEMINI_MODELO,
        "tempo_processamento_ms": tempo_ms,
        "tentativas": tentativas,
        "analisado_em": datetime.now(timezone.utc).isoformat(),
    }

    existente = db.table("resultado").select("id").eq("refeicao_id", refeicao_id).execute()
    if existente.data:
        gravado = db.table("resultado").update(registro).eq("id", existente.data[0]["id"]).execute().data[0]
    else:
        gravado = db.table("resultado").insert(registro).execute().data[0]

    db.table("refeicao").update({
        "status": "analisada", "atualizado_em": datetime.now(timezone.utc).isoformat(),
    }).eq("id", refeicao_id).execute()
    return gravado


def analisar_refeicao_em_segundo_plano(refeicao_id: str) -> None:
    """Versão para BackgroundTasks: em caso de falha marca a refeição com status 'erro'."""
    from database import supabase  # cliente compartilhado

    try:
        analisar_refeicao(supabase, refeicao_id)
        logger.info("Refeição %s analisada.", refeicao_id)
    except Exception as e:
        mensagem = getattr(e, "mensagem", None) or str(e)
        logger.exception("Falha ao analisar a refeição %s", refeicao_id)
        try:
            supabase.table("refeicao").update({
                "status": "erro",
                "observacoes": f"Falha na análise: {mensagem}"[:500],
                "atualizado_em": datetime.now(timezone.utc).isoformat(),
            }).eq("id", refeicao_id).execute()
        except Exception:
            logger.exception("Não foi possível marcar a refeição %s com erro", refeicao_id)
