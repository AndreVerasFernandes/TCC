"""Datas e horas no fuso do hospital (o servidor pode estar em UTC)."""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from backend.config import FUSO_HORARIO, JANELAS_REFEICAO

FUSO = ZoneInfo(FUSO_HORARIO)


def agora_local() -> datetime:
    return datetime.now(FUSO)


def hoje_local() -> date:
    return agora_local().date()


def para_local(momento: datetime) -> datetime:
    """Converte para o fuso do hospital (datas sem fuso são consideradas locais)."""
    if momento.tzinfo is None:
        return momento.replace(tzinfo=FUSO)
    return momento.astimezone(FUSO)


def refeicao_pelo_horario(momento: datetime) -> tuple[str, date]:
    """
    Descobre o tipo de refeição pela hora local da ENTREGA.
    Entre 0h e o início do café, considera a ceia do dia anterior.
    """
    local = para_local(momento)
    for tipo, inicio, fim in JANELAS_REFEICAO:
        if inicio <= local.hour < fim:
            return tipo, local.date()
    return "ceia", local.date() - timedelta(days=1)
