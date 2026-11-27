"""
Cliente do Google Gemini (Generate Content API) com Structured Outputs.

Envia a imagem do prato (inline, base64) + peso da balança e exige que a
resposta siga o JSON Schema gerado a partir de `AnalisePratoLLM`.
A resposta é então validada com Pydantic (`model_validate_json`).
"""

import logging

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import ValidationError

from backend.config import GEMINI_API_KEY, GEMINI_MODELO
from backend.llm.excecoes import ErroChamadaLLM, ErroConfiguracaoLLM, ErroParsingLLM
from backend.llm.prompt import SYSTEM_PROMPT, montar_prompt_usuario
from backend.llm.prompt_comparativo import SYSTEM_PROMPT_COMPARATIVO, montar_prompt_comparativo
from backend.llm.schemas_llm import AnalisePratoLLM, AnaliseComparativaLLM

logger = logging.getLogger(__name__)

_cliente: genai.Client | None = None


def _obter_cliente() -> genai.Client:
    """Cria (uma única vez) e retorna o cliente do Gemini."""
    global _cliente
    if _cliente is None:
        if not GEMINI_API_KEY:
            raise ErroConfiguracaoLLM(
                "GEMINI_API_KEY não configurada.",
                "Defina GEMINI_API_KEY no arquivo .env (veja .env.example).",
            )
        _cliente = genai.Client(
            api_key=GEMINI_API_KEY,
            http_options=types.HttpOptions(timeout=60000),
        )
    return _cliente


def analisar_prato(
    imagem_bytes: bytes,
    mime_type: str,
    peso_total_balanca: float,
    feedback_erro: str | None = None,
) -> AnalisePratoLLM:
    """
    Envia a imagem e o peso ao Gemini e retorna a análise estruturada.

    Parâmetros:
        imagem_bytes: conteúdo binário da imagem.
        mime_type: 'image/jpeg', 'image/png' ou 'image/webp'.
        peso_total_balanca: peso líquido da comida, em gramas.
        feedback_erro: correção a ser informada à LLM em nova tentativa.

    Lança:
        ErroConfiguracaoLLM — chave ausente.
        ErroChamadaLLM      — erro de rede/HTTP/cota na API do Gemini.
        ErroParsingLLM      — resposta vazia ou fora do contrato Pydantic.
    """
    cliente = _obter_cliente()

    try:
        resposta = cliente.models.generate_content(
            model=GEMINI_MODELO,
            contents=[
                types.Part.from_text(
                    text=montar_prompt_usuario(peso_total_balanca, feedback_erro)
                ),
                types.Part.from_bytes(data=imagem_bytes, mime_type=mime_type),
            ],
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                response_mime_type="application/json",
                response_schema=AnalisePratoLLM,
                temperature=0.1,
            ),
        )
    except genai_errors.APIError as e:
        logger.error("Erro da API Gemini (%s): %s", e.code, e.message)
        raise ErroChamadaLLM(
            "Falha na chamada à API do Gemini.",
            detalhe=f"[{e.code}] {e.message}",
            status_code=e.code,
        ) from e
    except Exception as e:  # rede, timeout, NoResponseError etc.
        logger.exception("Erro inesperado ao chamar o Gemini")
        raise ErroChamadaLLM(
            "Falha de comunicação com a API do Gemini.",
            detalhe=f"{type(e).__name__}: {e}",
        ) from e

    texto = resposta.text
    if not texto:
        raise ErroParsingLLM(
            "A LLM retornou uma resposta vazia.",
            detalhe="A API não retornou texto no conteúdo da resposta.",
        )

    try:
        return AnalisePratoLLM.model_validate_json(texto)
    except ValidationError as e:
        logger.error("Resposta da LLM fora do contrato: %s | texto=%s", e, texto[:500])
        raise ErroParsingLLM(
            "A resposta da LLM não respeita o contrato esperado.",
            detalhe=str(e),
        ) from e


def analisar_refeicao_comparativa(
    imagem_entrega: bytes,
    mime_entrega: str,
    imagem_devolucao: bytes,
    mime_devolucao: str,
    peso_entrega: float,
    peso_devolucao: float,
    dieta_esperada: dict,
    tipo_refeicao: str,
    feedback_erro: str | None = None,
) -> AnaliseComparativaLLM:
    """
    Envia as fotos da entrega e da devolução, os dois pesos e a dieta prescrita.
    Mesmo tratamento de erros de analisar_prato.
    """
    cliente = _obter_cliente()
    try:
        resposta = cliente.models.generate_content(
            model=GEMINI_MODELO,
            contents=[
                types.Part.from_text(text=montar_prompt_comparativo(
                    peso_entrega, peso_devolucao, dieta_esperada, tipo_refeicao, feedback_erro)),
                types.Part.from_text(text="FOTO 1 — SAÍDA DA COZINHA:"),
                types.Part.from_bytes(data=imagem_entrega, mime_type=mime_entrega),
                types.Part.from_text(text="FOTO 2 — RETORNO À COZINHA:"),
                types.Part.from_bytes(data=imagem_devolucao, mime_type=mime_devolucao),
            ],
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT_COMPARATIVO,
                response_mime_type="application/json",
                response_schema=AnaliseComparativaLLM,
                temperature=0.1,
            ),
        )
    except genai_errors.APIError as e:
        logger.error("Erro da API Gemini (%s): %s", e.code, e.message)
        raise ErroChamadaLLM("Falha na chamada à API do Gemini.",
                             detalhe=f"[{e.code}] {e.message}", status_code=e.code) from e
    except Exception as e:
        logger.exception("Erro inesperado ao chamar o Gemini")
        raise ErroChamadaLLM("Falha de comunicação com a API do Gemini.",
                             detalhe=f"{type(e).__name__}: {e}") from e

    texto = resposta.text
    if not texto:
        raise ErroParsingLLM("A LLM retornou uma resposta vazia.")
    try:
        return AnaliseComparativaLLM.model_validate_json(texto)
    except ValidationError as e:
        logger.error("Resposta comparativa fora do contrato: %s | texto=%s", e, texto[:500])
        raise ErroParsingLLM("A resposta da LLM não respeita o contrato esperado.", detalhe=str(e)) from e
