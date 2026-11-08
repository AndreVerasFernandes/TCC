"""
Pacote de integração com LLM multimodal (Google Gemini).

Módulos:
  - excecoes.py        → exceções de domínio (API, parsing, validação de peso)
  - schemas_llm.py     → contrato Pydantic da resposta estruturada da LLM
  - prompt.py          → system prompt do "nutricionista digital"
  - cliente_gemini.py  → chamada à Interactions API com Structured Outputs
  - validacao_peso.py  → validação/convergência da distribuição de peso
"""
