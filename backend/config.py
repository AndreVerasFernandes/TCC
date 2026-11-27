"""
Configurações centralizadas do backend.
Variáveis do Supabase (URL/KEY) ficam em database/__init__.py.
Aqui ficam apenas JWT e R2.
"""

import os

from dotenv import load_dotenv

load_dotenv()

# ─── Supabase Auth (JWT) ─────────────────────────────────────────────
# O JWT Secret do projeto fica em: Supabase Dashboard → Settings → API → JWT Secret
SUPABASE_JWT_SECRET: str = os.getenv("SUPABASE_JWT_SECRET", "")

# ─── Análise de prato ────────────────────────────────────────────────
GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", os.getenv("GOOGLE_API_KEY", ""))
GEMINI_MODELO: str = os.getenv("GEMINI_MODELO", "gemini-3.8-flash") #gemini-3.5-flash-lite
GEMINI_MAX_TENTATIVAS: int = int(os.getenv("GEMINI_MAX_TENTATIVAS", "2"))
IMAGEM_TAMANHO_MAX_MB: float = float(os.getenv("IMAGEM_TAMANHO_MAX_MB", "10"))
TOLERANCIA_PESO_PERCENTUAL: float = float(
    os.getenv("TOLERANCIA_PESO_PERCENTUAL", "5")
)

# ─── Cloudflare R2 (S3-compatível) ───────────────────────────────────
R2_ENDPOINT_URL: str = os.getenv("URL", os.getenv("URL", ""))
R2_ACCESS_KEY: str = os.getenv("<ACCESS_KEY_ID>", os.getenv("<ACCESS_KEY_ID>", ""))
R2_SECRET_KEY: str = os.getenv("<SECRET_ACCESS_KEY>", os.getenv("<SECRET_ACCESS_KEY>", ""))
R2_BUCKET: str = os.getenv("R2_BUCKET", "tcc")

# ─── Captura pelo Raspberry Pi ───────────────────────────────────────
# Fuso do hospital: usado para descobrir a refeição pelo horário da captura.
FUSO_HORARIO: str = os.getenv("FUSO_HORARIO", "America/Sao_Paulo")

# Chave simples para os dispositivos IoT (cabeçalho X-API-Key em POST /capturas).
# Vazia = sem verificação (apenas para desenvolvimento).
DISPOSITIVO_API_KEY: str = os.getenv("DISPOSITIVO_API_KEY", "")

# Bandeja que saiu da cozinha e não teve o retorno registrado após este tempo
# é encerrada com status 'erro'.
LIMITE_HORAS_DEVOLUCAO: float = float(os.getenv("LIMITE_HORAS_DEVOLUCAO", "4"))

# Janelas de SAÍDA DA COZINHA de cada refeição (hora local, início inclusive, fim exclusive).
# Ajuste ao horário de distribuição do hospital: a 1ª foto é tirada quando o prato sai pronto.
JANELAS_REFEICAO: list[tuple[str, int, int]] = [
    ("cafe_da_manha", 5, 9),
    ("lanche_manha", 9, 11),
    ("almoco", 11, 14),
    ("lanche_tarde", 14, 17),
    ("jantar", 17, 20),
    ("ceia", 20, 24),
]

# ─── Itens não alimentares (descartáveis) ────────────────────────────
# A IA CONTA os itens em cada foto; o sistema desconta quantidade × peso unitário
# do peso da balança. Valores iniciais APROXIMADOS: pesem os descartáveis usados
# no hospital (ex.: 10 guardanapos juntos ÷ 10) e ajustem aqui ou pela variável
# PESOS_NAO_ALIMENTARES_G em JSON, ex.: {"guardanapo": 1.6, "copo_descartavel": 2.4}
import json as _json

PESOS_NAO_ALIMENTARES_G: dict[str, float] = {
    "guardanapo": 2.0,            # guardanapo de papel (seco ou usado)
    "copo_descartavel": 3.0,      # copo plástico 180–200 ml, vazio
    "talher_descartavel": 3.0,    # garfo, faca ou colher plástica
    "sache": 3.0,                 # sachê de sal, açúcar, tempero (aberto ou fechado)
    "pote_descartavel": 6.0,      # pote/copinho de sobremesa ou molho, vazio
    "tampa": 4.0,                 # tampa descartável
    "embalagem": 1.0,             # saquinho do talher, filme plástico, papel
    "outro": 3.0,                 # outro objeto não alimentar pequeno
}
PESOS_NAO_ALIMENTARES_G.update(
    {k: float(v) for k, v in _json.loads(os.getenv("PESOS_NAO_ALIMENTARES_G", "{}")).items()}
)
