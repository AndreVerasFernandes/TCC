"""
Rotas da prescrição dietética (usadas pela página da nutricionista).

Endpoints:
  GET  /prescricoes/configuracao          → dietas, porções e listas para montar o formulário
  POST /prescricoes/                      → registrar prescrição (cadastra o paciente se preciso)
  GET  /prescricoes/vigente               → prescrição em vigor de um paciente (por código)
  GET  /prescricoes/dieta-esperada        → porções que devem ser servidas numa refeição
  GET  /prescricoes/                      → histórico de prescrições de um paciente
"""

from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from supabase import Client

from backend.api.schemas import PrescricaoCriar, PrescricaoResposta
from backend.servicos import dieta as svc
from backend.servicos.tempo import hoje_local
from database import get_supabase

router = APIRouter()


@router.get("/configuracao", summary="Dados para montar o formulário de prescrição")
def obter_configuracao(db: Client = Depends(get_supabase)):
    dietas = db.table("dieta_padrao").select("*").eq("ativa", True).order("nome").execute().data or []
    porcoes = db.table("porcao_padrao").select("*").order("ordem").execute().data or []
    por_dieta: dict[str, dict[str, list]] = {}
    for p in porcoes:
        por_dieta.setdefault(p["dieta_padrao_id"], {}).setdefault(p["tipo_refeicao"], []).append({
            "grupo": p["grupo"], "quantidade": float(p["quantidade"]),
            "unidade": p["unidade"], "exemplos": p.get("exemplos"),
        })
    return {
        "dietas": [{**d, "porcoes": por_dieta.get(d["id"], {})} for d in dietas],
        "refeicoes": [{"tipo": t, "rotulo": svc.ROTULOS_REFEICAO[t]} for t in svc.TIPOS_REFEICAO],
        "situacoes": svc.SITUACOES,
        "vias": svc.VIAS,
        "modificacoes": svc.MODIFICACOES,
        "alergias": svc.ALERGIAS,
    }


@router.post("/", response_model=PrescricaoResposta, status_code=status.HTTP_201_CREATED,
             summary="Registrar prescrição")
def criar_prescricao(dados: PrescricaoCriar, db: Client = Depends(get_supabase)):
    # ── Validações de regra ──────────────────────────────────────────
    if dados.situacao == "liberada" and not dados.dieta_padrao_id:
        raise HTTPException(422, "Escolha a dieta padrão para uma prescrição liberada.")
    invalidas = set(dados.refeicoes_suspensas) - set(svc.TIPOS_REFEICAO)
    if invalidas:
        raise HTTPException(422, f"Refeições inválidas: {', '.join(sorted(invalidas))}")

    if dados.dieta_padrao_id:
        dieta = db.table("dieta_padrao").select("id").eq("id", str(dados.dieta_padrao_id)).execute()
        if not dieta.data:
            raise HTTPException(404, "Dieta padrão não encontrada.")
        if dados.ajustes_porcao:
            porcoes = (db.table("porcao_padrao").select("tipo_refeicao, grupo")
                       .eq("dieta_padrao_id", str(dados.dieta_padrao_id)).execute().data or [])
            validos = {(p["tipo_refeicao"], svc.normalizar(p["grupo"])) for p in porcoes}
            for a in dados.ajustes_porcao:
                if (a.tipo_refeicao, svc.normalizar(a.grupo)) not in validos:
                    raise HTTPException(422, f"O grupo '{a.grupo}' não existe em "
                                             f"{svc.ROTULOS_REFEICAO[a.tipo_refeicao]} desta dieta.")

    # ── Paciente: cadastra ou atualiza pelo código interno ───────────
    dados_paciente = {
        "nome": dados.nome,
        "data_nascimento": dados.data_nascimento.isoformat() if dados.data_nascimento else None,
        "leito": dados.leito,
        "ativo": dados.situacao != "alta",
        "atualizado_em": datetime.now(timezone.utc).isoformat(),
    }
    if dados.sexo:
        dados_paciente["sexo"] = dados.sexo
    existente = db.table("paciente").select("id").eq("codigo_interno", dados.codigo_interno).execute()
    if existente.data:
        paciente_id = existente.data[0]["id"]
        db.table("paciente").update(dados_paciente).eq("id", paciente_id).execute()
    else:
        novo = db.table("paciente").insert({"codigo_interno": dados.codigo_interno, **dados_paciente}).execute()
        paciente_id = novo.data[0]["id"]

    # ── Prescrição ───────────────────────────────────────────────────
    liberada = dados.situacao == "liberada"
    registro = {
        "paciente_id": paciente_id,
        "vigente_desde": (dados.vigente_desde or hoje_local()).isoformat(),
        "situacao": dados.situacao,
        "dieta_padrao_id": str(dados.dieta_padrao_id) if liberada else None,
        "via": dados.via if liberada else None,
        "modificacoes": dados.modificacoes if liberada else [],
        "alergias": dados.alergias,
        "alimentos_proibidos": dados.alimentos_proibidos,
        "refeicoes_suspensas": dados.refeicoes_suspensas if liberada else [],
        "ajustes_porcao": [a.model_dump() for a in dados.ajustes_porcao] if liberada else [],
        "suplementos": dados.suplementos if liberada else None,
        "meta_kcal": dados.meta_kcal,
        "meta_proteina_g": dados.meta_proteina_g,
        "observacoes": dados.observacoes,
        "nutricionista": dados.nutricionista,
    }
    return db.table("prescricao").insert(registro).execute().data[0]


def _paciente_por_codigo(db: Client, codigo_interno: str) -> dict:
    resp = db.table("paciente").select("*").eq("codigo_interno", codigo_interno).execute()
    if not resp.data:
        raise HTTPException(404, "Paciente não encontrado.")
    return resp.data[0]


@router.get("/vigente", summary="Prescrição em vigor de um paciente")
def obter_vigente(
    codigo_interno: str = Query(..., description="Código do paciente (o mesmo do QR code)"),
    data: date | None = Query(None, description="Default: hoje"),
    db: Client = Depends(get_supabase),
):
    paciente = _paciente_por_codigo(db, codigo_interno)
    prescricao = svc.buscar_prescricao_vigente(db, paciente["id"], data or hoje_local())
    if prescricao is None:
        # a mais recente, mesmo que comece no futuro (útil para editar)
        resp = (db.table("prescricao").select("*, dieta_padrao(*)").eq("paciente_id", paciente["id"])
                .order("vigente_desde", desc=True).order("criado_em", desc=True).limit(1).execute())
        prescricao = resp.data[0] if resp.data else None
    return {"paciente": paciente, "prescricao": prescricao}


@router.get("/dieta-esperada", summary="O que deve ser servido numa refeição")
def obter_dieta_esperada(
    codigo_interno: str = Query(...),
    tipo_refeicao: str = Query(..., pattern=r"^(cafe_da_manha|lanche_manha|almoco|lanche_tarde|jantar|ceia)$"),
    data: date | None = Query(None),
    db: Client = Depends(get_supabase),
):
    paciente = _paciente_por_codigo(db, codigo_interno)
    prescricao = svc.buscar_prescricao_vigente(db, paciente["id"], data or hoje_local())
    return {"paciente": paciente["nome"], "leito": paciente.get("leito"), "tipo_refeicao": tipo_refeicao,
            **svc.dieta_esperada_da_prescricao(db, prescricao, tipo_refeicao)}


@router.get("/", response_model=list[PrescricaoResposta], summary="Histórico de prescrições")
def listar_prescricoes(
    paciente_id: str | None = Query(None),
    codigo_interno: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    db: Client = Depends(get_supabase),
):
    query = db.table("prescricao").select("*")
    if codigo_interno:
        query = query.eq("paciente_id", _paciente_por_codigo(db, codigo_interno)["id"])
    elif paciente_id:
        query = query.eq("paciente_id", paciente_id)
    return query.order("vigente_desde", desc=True).order("criado_em", desc=True).limit(limit).execute().data
