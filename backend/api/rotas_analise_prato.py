"""
Rota de análise de prato via LLM multimodal (Google Gemini).

Endpoint:
  POST /analises-prato/   → recebe imagem + peso da balança, chama o Gemini
                            (Structured Outputs), valida a distribuição de
                            peso, salva a imagem no R2 e a análise no Supabase.

Fluxo:
  1. Valida a entrada (tipo/tamanho da imagem, peso, refeição opcional).
  2. Chama o Gemini; se a resposta vier fora do contrato ou com soma de pesos
     fora da tolerância, faz nova tentativa informando o erro à LLM.
  3. Ajusta os pesos proporcionalmente para fechar no peso da balança.
  4. Upload da imagem para o R2 (no banco fica só o object key — AGENTS.md §5).
  5. Insere na tabela `analise_prato`; se falhar, remove a imagem do R2.

Mapa de erros:
  400 imagem vazia | 404 refeição/dispositivo inexistente | 413 imagem grande
  415 formato não suportado | 422 sem alimento / pesos não convergem
  429 cota do Gemini | 500 configuração | 502 erro do Gemini, parsing ou R2
  503 erro de banco
"""

import logging
import time
import uuid
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from supabase import Client

from backend.config import (
    GEMINI_MAX_TENTATIVAS,
    GEMINI_MODELO,
    IMAGEM_TAMANHO_MAX_MB,
    TOLERANCIA_PESO_PERCENTUAL,
)
from backend.llm.cliente_gemini import analisar_prato
from backend.llm.excecoes import (
    ErroAnalisePrato,
    ErroArmazenamento,
    ErroBancoDados,
    ErroChamadaLLM,
    ErroConfiguracaoLLM,
    ErroDistribuicaoPeso,
    ErroNenhumAlimento,
    ErroParsingLLM,
)
from backend.llm.schemas_llm import (
    AnalisePratoResposta,
    ResultadoValidacaoPeso,
    TotaisNutricionais,
)
from backend.llm.validacao_peso import validar_distribuicao_peso
from backend.storage import remover_objeto, upload_imagem_analise
from database import get_supabase

logger = logging.getLogger(__name__)
router = APIRouter()

TIPOS_IMAGEM_ACEITOS = {"image/jpeg", "image/png", "image/webp"}


# ─── Endpoint ────────────────────────────────────────────────────────────────

@router.post(
    "/",
    response_model=AnalisePratoResposta,
    status_code=status.HTTP_201_CREATED,
    summary="Analisar prato (imagem + balança) com Gemini",
)
def criar_analise_prato(
    imagem: UploadFile = File(..., description="Foto do prato (JPEG, PNG ou WEBP)"),
    peso_total_balanca: float = Form(
        ..., gt=0, le=5000, description="Peso líquido da comida medido pela balança (g)",
    ),
    refeicao_id: UUID | None = Form(None, description="(Opcional) refeição associada"),
    dispositivo_iot_id: UUID | None = Form(None, description="(Opcional) dispositivo que capturou"),
    db: Client = Depends(get_supabase),
):
    """
    Recebe a imagem do prato e o peso da balança, identifica os alimentos com
    o Gemini, distribui o peso entre eles e calcula kcal/macros por item.
    """
    # ── 1. Validação da entrada ──────────────────────────────────────────────
    mime_type = (imagem.content_type or "").lower()
    if mime_type == "image/jpg":
        mime_type = "image/jpeg"
    if mime_type not in TIPOS_IMAGEM_ACEITOS:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Formato '{imagem.content_type}' não suportado. Use JPEG, PNG ou WEBP.",
        )

    conteudo = imagem.file.read()
    if not conteudo:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Imagem vazia.")
    if len(conteudo) > IMAGEM_TAMANHO_MAX_MB * 1024 * 1024:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Imagem maior que {IMAGEM_TAMANHO_MAX_MB:.0f} MB.",
        )

    try:
        _verificar_referencias(db, refeicao_id, dispositivo_iot_id)

        # ── 2/3. LLM + validação de peso (com novas tentativas) ──────────────
        inicio = time.perf_counter()
        validacao, observacoes, tentativas = _analisar_com_tentativas(
            conteudo, mime_type, peso_total_balanca
        )
        tempo_ms = int((time.perf_counter() - inicio) * 1000)

        # ── 4. Upload da imagem para o R2 ────────────────────────────────────
        analise_id = str(uuid.uuid4())
        try:
            dados_r2 = upload_imagem_analise(conteudo, analise_id, mime_type)
        except Exception as e:
            logger.exception("Falha no upload para o R2")
            raise ErroArmazenamento("Falha ao salvar a imagem no R2.", str(e)) from e

        # ── 5. Persistência no Supabase ──────────────────────────────────────
        registro = {
            "id": analise_id,
            "refeicao_id": str(refeicao_id) if refeicao_id else None,
            "dispositivo_iot_id": str(dispositivo_iot_id) if dispositivo_iot_id else None,
            "peso_total_balanca_g": validacao.peso_total_balanca_g,
            "itens": [item.model_dump() for item in validacao.itens],
            "calorias_totais_kcal": validacao.totais.calorias_kcal,
            "proteinas_g": validacao.totais.proteinas_g,
            "carboidratos_g": validacao.totais.carboidratos_g,
            "gorduras_g": validacao.totais.gorduras_g,
            "fibras_g": validacao.totais.fibras_g,
            "soma_pesos_llm_g": validacao.soma_pesos_llm_g,
            "desvio_percentual": validacao.desvio_percentual,
            "ajuste_aplicado": validacao.ajuste_aplicado,
            "alertas": validacao.alertas,
            "observacoes_llm": observacoes,
            "modelo_versao": GEMINI_MODELO,
            "tentativas": tentativas,
            "tempo_processamento_ms": tempo_ms,
            **dados_r2,
        }
        try:
            resposta_db = db.table("analise_prato").insert(registro).execute()
        except Exception as e:
            logger.exception("Falha ao gravar analise_prato no Supabase")
            _remover_imagem_orfa(dados_r2["r2_object_key"])
            raise ErroBancoDados("Falha ao salvar a análise no banco de dados.", str(e)) from e

        if not resposta_db.data:
            _remover_imagem_orfa(dados_r2["r2_object_key"])
            raise ErroBancoDados("O banco não retornou o registro inserido.")

    except ErroAnalisePrato as erro:
        raise _para_http(erro) from erro

    return _montar_resposta(resposta_db.data[0])


# ─── Funções auxiliares ──────────────────────────────────────────────────────

def _analisar_com_tentativas(
    conteudo: bytes, mime_type: str, peso_total: float
) -> tuple[ResultadoValidacaoPeso, str, int]:
    """
    Chama o Gemini até GEMINI_MAX_TENTATIVAS vezes. Repete apenas para erros
    "corrigíveis pela LLM" (parsing e convergência de peso), enviando o
    motivo da rejeição como feedback. Erros de API não são repetidos aqui.
    """
    feedback: str | None = None
    ultimo_erro: ErroAnalisePrato | None = None

    for tentativa in range(1, max(1, GEMINI_MAX_TENTATIVAS) + 1):
        try:
            analise = analisar_prato(conteudo, mime_type, peso_total, feedback)
            validacao = validar_distribuicao_peso(analise, peso_total, TOLERANCIA_PESO_PERCENTUAL)
            return validacao, analise.observacoes, tentativa
        except (ErroParsingLLM, ErroDistribuicaoPeso) as e:
            logger.warning("Tentativa %d rejeitada: %s", tentativa, e.mensagem)
            ultimo_erro = e
            feedback = e.mensagem

    assert ultimo_erro is not None
    raise ultimo_erro


def _verificar_referencias(db: Client, refeicao_id: UUID | None, dispositivo_id: UUID | None) -> None:
    """Confere se refeição/dispositivo opcionais existem (antes de gastar a LLM)."""
    try:
        if refeicao_id:
            r = db.table("refeicao").select("id").eq("id", str(refeicao_id)).execute()
            if not r.data:
                raise HTTPException(status_code=404, detail="Refeição não encontrada.")
        if dispositivo_id:
            r = db.table("dispositivo_iot").select("id").eq("id", str(dispositivo_id)).execute()
            if not r.data:
                raise HTTPException(status_code=404, detail="Dispositivo IoT não encontrado.")
    except HTTPException:
        raise
    except Exception as e:
        raise ErroBancoDados("Falha ao consultar o banco de dados.", str(e)) from e


def _remover_imagem_orfa(object_key: str) -> None:
    """Compensação: apaga do R2 a imagem cuja análise não foi gravada."""
    try:
        remover_objeto(object_key)
    except Exception:
        logger.exception("Não foi possível remover a imagem órfã %s do R2", object_key)


def _para_http(erro: ErroAnalisePrato) -> HTTPException:
    """Converte exceções de domínio em respostas HTTP padronizadas."""
    corpo: dict = {"erro": erro.mensagem, "tipo": type(erro).__name__}
    if erro.detalhe:
        corpo["detalhe"] = erro.detalhe

    if isinstance(erro, ErroConfiguracaoLLM):
        codigo = status.HTTP_500_INTERNAL_SERVER_ERROR
    elif isinstance(erro, ErroChamadaLLM):
        codigo = (
            status.HTTP_429_TOO_MANY_REQUESTS if erro.status_code == 429
            else status.HTTP_502_BAD_GATEWAY
        )
    elif isinstance(erro, ErroDistribuicaoPeso):
        codigo = status.HTTP_422_UNPROCESSABLE_ENTITY
        corpo["soma_itens_g"] = round(erro.soma_itens_g, 1)
        corpo["peso_total_balanca_g"] = round(erro.peso_total_g, 1)
    elif isinstance(erro, ErroNenhumAlimento):
        codigo = status.HTTP_422_UNPROCESSABLE_ENTITY
    elif isinstance(erro, (ErroParsingLLM, ErroArmazenamento)):
        codigo = status.HTTP_502_BAD_GATEWAY
    elif isinstance(erro, ErroBancoDados):
        codigo = status.HTTP_503_SERVICE_UNAVAILABLE
    else:
        codigo = status.HTTP_500_INTERNAL_SERVER_ERROR

    return HTTPException(status_code=codigo, detail=corpo)


def _montar_resposta(linha: dict) -> AnalisePratoResposta:
    """Converte a linha do banco no contrato de resposta da API."""
    return AnalisePratoResposta(
        id=linha["id"],
        refeicao_id=linha.get("refeicao_id"),
        dispositivo_iot_id=linha.get("dispositivo_iot_id"),
        peso_total_balanca_g=linha["peso_total_balanca_g"],
        itens=linha["itens"],
        totais=TotaisNutricionais(
            calorias_kcal=linha["calorias_totais_kcal"],
            proteinas_g=linha["proteinas_g"],
            carboidratos_g=linha["carboidratos_g"],
            gorduras_g=linha["gorduras_g"],
            fibras_g=linha["fibras_g"],
        ),
        soma_pesos_llm_g=linha["soma_pesos_llm_g"],
        desvio_percentual=linha["desvio_percentual"],
        ajuste_aplicado=linha["ajuste_aplicado"],
        alertas=linha.get("alertas") or [],
        observacoes_llm=linha.get("observacoes_llm"),
        modelo_versao=linha["modelo_versao"],
        tentativas=linha["tentativas"],
        tempo_processamento_ms=linha["tempo_processamento_ms"],
        r2_object_key=linha["r2_object_key"],
        criado_em=linha["criado_em"],
    )
