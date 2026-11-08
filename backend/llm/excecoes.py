"""
Exceções de domínio da análise de prato via LLM.

Cada exceção é mapeada para um código HTTP na rota
(backend/api/rotas_analise_prato.py), permitindo respostas de erro claras.
"""


class ErroAnalisePrato(Exception):
    """Classe base para todos os erros do fluxo de análise de prato."""

    def __init__(self, mensagem: str, detalhe: str | None = None):
        super().__init__(mensagem)
        self.mensagem = mensagem
        self.detalhe = detalhe


class ErroConfiguracaoLLM(ErroAnalisePrato):
    """GEMINI_API_KEY ausente ou configuração inválida."""


class ErroChamadaLLM(ErroAnalisePrato):
    """Falha de rede, autenticação, cota ou erro do servidor do Gemini."""

    def __init__(self, mensagem: str, detalhe: str | None = None, status_code: int | None = None):
        super().__init__(mensagem, detalhe)
        self.status_code = status_code


class ErroParsingLLM(ErroAnalisePrato):
    """A LLM respondeu, mas o JSON não respeita o contrato Pydantic."""


class ErroDistribuicaoPeso(ErroAnalisePrato):
    """A soma dos pesos dos itens não converge para o peso da balança."""

    def __init__(self, mensagem: str, soma_itens_g: float, peso_total_g: float):
        super().__init__(mensagem)
        self.soma_itens_g = soma_itens_g
        self.peso_total_g = peso_total_g


class ErroNenhumAlimento(ErroAnalisePrato):
    """A LLM não identificou nenhum alimento na imagem."""


class ErroArmazenamento(ErroAnalisePrato):
    """Falha ao enviar a imagem para o Cloudflare R2."""


class ErroBancoDados(ErroAnalisePrato):
    """Falha ao persistir a análise no Supabase/PostgreSQL."""
