"""
Prescrição dietética: busca da prescrição vigente e cálculo da dieta esperada
para uma refeição (porções padrão da dieta + ajustes do paciente).
"""

from datetime import date

from supabase import Client

TIPOS_REFEICAO = ["cafe_da_manha", "lanche_manha", "almoco", "lanche_tarde", "jantar", "ceia"]

ROTULOS_REFEICAO = {
    "cafe_da_manha": "Café da manhã",
    "lanche_manha": "Lanche da manhã",
    "almoco": "Almoço",
    "lanche_tarde": "Lanche da tarde",
    "jantar": "Jantar",
    "ceia": "Ceia",
}

SITUACOES = ["liberada", "jejum", "suspensa", "alta"]
VIAS = ["Oral", "Oral + suplemento", "Enteral", "Parenteral", "Mista"]
MODIFICACOES = [
    "Hipossódica", "Para diabetes (sem sacarose)", "Sem lactose", "Sem glúten",
    "Hiperproteica", "Hipolipídica", "Laxativa", "Obstipante", "Restrita em potássio",
]
ALERGIAS = ["Leite", "Ovo", "Glúten/trigo", "Peixes", "Frutos do mar", "Amendoim", "Castanhas", "Soja"]


def normalizar(texto: str) -> str:
    """Comparação de nomes de grupo sem diferenciar maiúsculas/espaços."""
    return " ".join((texto or "").lower().split())


# ─── Funções puras ───────────────────────────────────────────────────

def calcular_porcoes_esperadas(porcoes_padrao: list[dict], ajustes: list[dict], tipo_refeicao: str) -> list[dict]:
    """
    Aplica os ajustes do paciente sobre as porções padrão de uma refeição.

    porcoes_padrao: linhas de porcao_padrao já filtradas pela dieta e refeição.
    ajustes: prescricao.ajustes_porcao ([{"tipo_refeicao","grupo","quantidade"}]).
    """
    ajustes_da_refeicao = {
        normalizar(a["grupo"]): a for a in ajustes or [] if a.get("tipo_refeicao") == tipo_refeicao
    }
    resultado = []
    for p in sorted(porcoes_padrao, key=lambda x: x.get("ordem", 0)):
        ajuste = ajustes_da_refeicao.get(normalizar(p["grupo"]))
        resultado.append({
            "grupo": p["grupo"],
            "quantidade": float(ajuste["quantidade"]) if ajuste else float(p["quantidade"]),
            "quantidade_padrao": float(p["quantidade"]),
            "unidade": p["unidade"],
            "exemplos": p.get("exemplos"),
            "ajustado": ajuste is not None,
        })
    return resultado


def montar_dieta_esperada(prescricao: dict | None, porcoes_padrao: list[dict], tipo_refeicao: str) -> dict:
    """Resumo do que deveria ser servido nesta refeição (contexto para a IA e para a API)."""
    if not prescricao:
        return {"tem_prescricao": False, "servir": True, "porcoes": [], "situacao": None,
                "dieta": None, "alergias": [], "modificacoes": [], "alimentos_proibidos": None}
    dieta = prescricao.get("dieta_padrao") or {}
    suspensa = tipo_refeicao in (prescricao.get("refeicoes_suspensas") or [])
    servir = prescricao["situacao"] == "liberada" and not suspensa
    return {
        "tem_prescricao": True,
        "prescricao_id": prescricao["id"],
        "situacao": prescricao["situacao"],
        "refeicao_suspensa": suspensa,
        "servir": servir,
        "dieta": dieta.get("nome"),
        "consistencia": dieta.get("consistencia"),
        "via": prescricao.get("via"),
        "modificacoes": prescricao.get("modificacoes") or [],
        "alergias": prescricao.get("alergias") or [],
        "alimentos_proibidos": prescricao.get("alimentos_proibidos"),
        "suplementos": prescricao.get("suplementos"),
        "porcoes": calcular_porcoes_esperadas(porcoes_padrao, prescricao.get("ajustes_porcao") or [], tipo_refeicao)
        if servir else [],
    }


# ─── Acesso ao banco ─────────────────────────────────────────────────

def buscar_prescricao_vigente(db: Client, paciente_id: str, dia: date) -> dict | None:
    """Prescrição mais recente com vigente_desde <= dia (empate: a registrada por último)."""
    resp = (
        db.table("prescricao")
        .select("*, dieta_padrao(*)")
        .eq("paciente_id", paciente_id)
        .lte("vigente_desde", dia.isoformat())
        .order("vigente_desde", desc=True)
        .order("criado_em", desc=True)
        .limit(1)
        .execute()
    )
    return resp.data[0] if resp.data else None


def buscar_prescricao(db: Client, prescricao_id: str) -> dict | None:
    resp = db.table("prescricao").select("*, dieta_padrao(*)").eq("id", prescricao_id).execute()
    return resp.data[0] if resp.data else None


def buscar_porcoes(db: Client, dieta_padrao_id: str | None, tipo_refeicao: str) -> list[dict]:
    if not dieta_padrao_id:
        return []
    resp = (
        db.table("porcao_padrao")
        .select("*")
        .eq("dieta_padrao_id", dieta_padrao_id)
        .eq("tipo_refeicao", tipo_refeicao)
        .order("ordem")
        .execute()
    )
    return resp.data or []


def dieta_esperada_da_prescricao(db: Client, prescricao: dict | None, tipo_refeicao: str) -> dict:
    porcoes = buscar_porcoes(db, prescricao.get("dieta_padrao_id") if prescricao else None, tipo_refeicao)
    return montar_dieta_esperada(prescricao, porcoes, tipo_refeicao)
