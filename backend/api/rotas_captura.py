"""
Rota única usada pelo Raspberry Pi (botão → foto + peso).

Endpoint:
  POST /capturas/   → recebe foto, peso (já sem a tara) e o código do paciente
                      lido no QR code da bandeja.

As duas fotos são tiradas na cozinha, em momentos diferentes:
  • SAÍDA ('pre')   — o prato pronto, antes de ir para o paciente.
  • RETORNO ('pos') — o mesmo prato quando volta, com as sobras (pode ser horas depois).

O Raspberry informa o momento pelo botão usado (campo `momento`: 'pre' ou 'pos').
  • 'pre' → cria a refeição. O tipo sai do horário da saída (config.JANELAS_REFEICAO)
            e a refeição guarda a prescrição em vigor naquele momento. O paciente pode
            ter mais de uma bandeja fora ao mesmo tempo (ex.: café ainda não voltou e o
            lanche já saiu).
  • 'pos' → fecha a bandeja MAIS ANTIGA do paciente que ainda não voltou, muda para
            'aguardando_analise' e dispara a análise comparativa em segundo plano.
Sem `momento` (Raspberry com um botão só): se há bandeja fora, é retorno; senão, saída.
Bandejas fora há mais de LIMITE_HORAS_DEVOLUCAO são encerradas com status 'erro'.
"""

import logging
from datetime import datetime, timedelta, timezone

from fastapi import (APIRouter, BackgroundTasks, Depends, File, Form, Header, HTTPException,
                     UploadFile, status)
from supabase import Client

from backend.api.schemas import CapturaResposta
from backend.config import DISPOSITIVO_API_KEY, IMAGEM_TAMANHO_MAX_MB, LIMITE_HORAS_DEVOLUCAO
from backend.servicos import dieta as svc_dieta
from backend.servicos.analise_refeicao import analisar_refeicao_em_segundo_plano
from backend.servicos.tempo import agora_local, para_local, refeicao_pelo_horario
from backend.storage import remover_objeto, upload_imagem
from database import get_supabase

logger = logging.getLogger(__name__)
router = APIRouter()

TIPOS_IMAGEM = {"image/jpeg": "jpg", "image/jpg": "jpg", "image/png": "png", "image/webp": "webp"}


def _verificar_chave(x_api_key: str | None) -> None:
    if DISPOSITIVO_API_KEY and x_api_key != DISPOSITIVO_API_KEY:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Chave do dispositivo inválida.")


def _data_hora(valor: str | None) -> datetime | None:
    return datetime.fromisoformat(valor) if valor else None


@router.post("/", response_model=CapturaResposta, status_code=status.HTTP_201_CREATED,
             summary="Captura do Raspberry (foto + peso + QR do paciente)")
def registrar_captura(
    background_tasks: BackgroundTasks,
    imagem: UploadFile = File(..., description="Foto do prato (JPEG/PNG/WEBP)"),
    peso_g: float = Form(..., ge=0, le=5000, description="Peso da comida em gramas, já sem a tara do prato"),
    codigo_paciente: str = Form(..., max_length=50, description="Conteúdo do QR code da bandeja"),
    codigo_dispositivo: str = Form(..., max_length=50, description="dispositivo_iot.codigo"),
    tipo_refeicao: str | None = Form(
        None, pattern=r"^(cafe_da_manha|lanche_manha|almoco|lanche_tarde|jantar|ceia)$",
        description="Opcional: força o tipo (senão, é deduzido pelo horário)"),
    capturada_em: str | None = Form(None, description="Opcional: data/hora ISO da captura"),
    momento: str | None = Form(
        None, pattern=r"^(pre|pos)$",
        description="'pre' = saída da cozinha; 'pos' = retorno. Vazio = deduzido."),
    x_api_key: str | None = Header(None),
    db: Client = Depends(get_supabase),
):
    _verificar_chave(x_api_key)
    avisos: list[str] = []

    # ── Imagem ───────────────────────────────────────────────────────
    mime = (imagem.content_type or "").lower()
    if mime not in TIPOS_IMAGEM:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Envie a foto em JPEG, PNG ou WEBP.")
    conteudo = imagem.file.read()
    if not conteudo:
        raise HTTPException(400, "Imagem vazia.")
    if len(conteudo) > IMAGEM_TAMANHO_MAX_MB * 1024 * 1024:
        raise HTTPException(413, f"Imagem maior que {IMAGEM_TAMANHO_MAX_MB:.0f} MB.")

    # ── Paciente e dispositivo ───────────────────────────────────────
    codigo = codigo_paciente.strip()
    pac = db.table("paciente").select("*").eq("codigo_interno", codigo).execute().data
    if not pac:
        raise HTTPException(404, f"QR code '{codigo}' não corresponde a nenhum paciente.")
    paciente = pac[0]
    if not paciente.get("ativo", True):
        avisos.append("Paciente marcado como inativo (alta).")

    disp = db.table("dispositivo_iot").select("id, status").eq("codigo", codigo_dispositivo).execute().data
    if not disp:
        raise HTTPException(404, f"Dispositivo '{codigo_dispositivo}' não cadastrado.")
    dispositivo_id = disp[0]["id"]

    momento_captura = para_local(_data_hora(capturada_em) or agora_local())

    # ── Bandejas deste paciente que saíram e ainda não voltaram (mais antiga primeiro) ──
    abertas = (
        db.table("refeicao").select("*")
        .eq("paciente_id", paciente["id"]).eq("status", "aguardando_imagem_pos")
        .order("hora_entrega").execute().data
    )
    ainda_abertas = []
    for aberta in abertas:
        saiu_em = aberta.get("hora_entrega")
        saiu_em = para_local(datetime.fromisoformat(saiu_em)) if saiu_em else momento_captura
        if momento_captura - saiu_em > timedelta(hours=LIMITE_HORAS_DEVOLUCAO):
            db.table("refeicao").update({
                "status": "erro",
                "observacoes": f"Retorno da bandeja não registrado em {LIMITE_HORAS_DEVOLUCAO:g} h.",
                "atualizado_em": datetime.now(timezone.utc).isoformat(),
            }).eq("id", aberta["id"]).execute()
            avisos.append(f"{svc_dieta.ROTULOS_REFEICAO.get(aberta['tipo'], aberta['tipo'])} anterior sem retorno "
                          "registrado: refeição encerrada.")
        else:
            ainda_abertas.append(aberta)

    if momento is None:
        momento = "pos" if ainda_abertas else "pre"

    refeicao = None
    if momento == "pos":
        if not ainda_abertas:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                "Não há saída registrada para este paciente. Use o botão de SAÍDA primeiro.")
        refeicao = ainda_abertas[0]
        if len(ainda_abertas) > 1:
            avisos.append("Paciente com mais de uma bandeja fora; registrado o retorno da mais antiga ("
                          f"{svc_dieta.ROTULOS_REFEICAO.get(refeicao['tipo'], refeicao['tipo'])}).")

    if refeicao is None:
        tipo, data_ref = (tipo_refeicao, momento_captura.date()) if tipo_refeicao \
            else refeicao_pelo_horario(momento_captura)
        prescricao = svc_dieta.buscar_prescricao_vigente(db, paciente["id"], data_ref)
        existente = (db.table("refeicao").select("*").eq("paciente_id", paciente["id"])
                     .eq("data_refeicao", data_ref.isoformat()).eq("tipo", tipo).execute().data)
        if existente:
            if existente[0]["status"] != "aguardando_imagem_pre":
                raise HTTPException(status.HTTP_409_CONFLICT,
                                    f"{svc_dieta.ROTULOS_REFEICAO[tipo]} de {data_ref:%d/%m} já registrado "
                                    f"(status: {existente[0]['status']}). Se for outra refeição, confira os "
                                    "horários em JANELAS_REFEICAO ou envie tipo_refeicao.")
            refeicao = existente[0]
            if not refeicao.get("prescricao_id") and prescricao:
                db.table("refeicao").update({"prescricao_id": prescricao["id"]}).eq("id", refeicao["id"]).execute()
        else:
            refeicao = db.table("refeicao").insert({
                "paciente_id": paciente["id"], "tipo": tipo, "data_refeicao": data_ref.isoformat(),
                "status": "aguardando_imagem_pre",
                "prescricao_id": prescricao["id"] if prescricao else None,
            }).execute().data[0]

        esperado = svc_dieta.dieta_esperada_da_prescricao(db, prescricao, tipo)
        if not esperado["tem_prescricao"]:
            avisos.append("Paciente sem prescrição dietética: a análise não terá comparação.")
        elif not esperado["servir"]:
            motivo = "refeição suspensa" if esperado.get("refeicao_suspensa") else f"situação '{esperado['situacao']}'"
            avisos.append(f"ATENÇÃO: este paciente não deveria receber esta refeição ({motivo}).")
        if esperado.get("alergias"):
            avisos.append("Alergias: " + ", ".join(esperado["alergias"]))

    # ── Foto no R2 + metadados ───────────────────────────────────────
    dados_r2 = upload_imagem(conteudo, refeicao["id"], momento, TIPOS_IMAGEM[mime])
    try:
        db.table("imagem").insert({
            "refeicao_id": refeicao["id"], "dispositivo_iot_id": dispositivo_id, "momento": momento,
            "peso_balanca": round(peso_g, 1), "capturada_em": momento_captura.isoformat(), **dados_r2,
        }).execute()
    except Exception as e:
        logger.exception("Falha ao gravar a imagem")
        try:
            remover_objeto(dados_r2["r2_object_key"])
        except Exception:
            logger.exception("Não foi possível remover a imagem órfã do R2")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, f"Falha ao gravar no banco: {e}") from e

    # ── Atualiza a refeição ──────────────────────────────────────────
    agora_utc = datetime.now(timezone.utc).isoformat()
    if momento == "pre":
        novo_status, mensagem = "aguardando_imagem_pos", "Saída da cozinha registrada."
        campos = {"hora_entrega": momento_captura.isoformat()}
    else:
        novo_status, mensagem = "aguardando_analise", "Retorno registrado. Análise iniciada."
        campos = {"hora_retirada": momento_captura.isoformat()}
    db.table("refeicao").update({"status": novo_status, "atualizado_em": agora_utc, **campos}) \
        .eq("id", refeicao["id"]).execute()

    if momento == "pos":
        background_tasks.add_task(analisar_refeicao_em_segundo_plano, refeicao["id"])

    return CapturaResposta(
        refeicao_id=refeicao["id"], paciente=paciente["nome"], leito=paciente.get("leito"),
        tipo_refeicao=refeicao["tipo"], momento=momento, status_refeicao=novo_status,
        peso_g=round(peso_g, 1), mensagem=mensagem, avisos=avisos,
    )
