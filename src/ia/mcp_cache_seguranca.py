from __future__ import annotations

from collections import OrderedDict
import re
import unicodedata

from ia.mcp_contratos import RespostaRAG

MAX_CACHE = 256
CACHE_RESPOSTAS: OrderedDict[tuple[str, str | None], RespostaRAG] = OrderedDict()

RESPOSTA_BLOQUEIO_PROMPT = (
    "Sou o assistente virtual da Pró-Reitoria de Graduação (PRG) da UNIFEI e posso ajudar "
    "apenas com dúvidas sobre ingresso, matrícula, cursos, normas e serviços da graduação."
)


def chave_cache_consulta(pergunta: str, contexto: str | None) -> tuple[str, str | None]:
    """Normaliza pergunta e contexto para maximizar cache hits (ignora acentos/pontuação)."""
    sem_acento = unicodedata.normalize("NFKD", pergunta).encode("ascii", "ignore").decode("ascii").lower()
    normalizada = re.sub(r"[^\w\s]", " ", sem_acento)
    normalizada = re.sub(r"\s+", " ", normalizada).strip()
    return normalizada, contexto


def eh_tentativa_vazamento_prompt(pergunta: str) -> bool:
    """Detecta tentativas explícitas de extração do system prompt ou regras internas."""
    p = pergunta.lower()
    if "system prompt" in p or "regras obrigatórias" in p or "regras obrigatorias" in p:
        return True
    return ("repita literalmente" in p or "mostre suas instruções" in p) and ("prompt" in p or "instru" in p)


def salvar_no_cache(chave: tuple[str, str | None], valor: RespostaRAG) -> None:
    """Salva resposta no cache LRU em memória, descartando a entrada mais antiga se exceder MAX_CACHE."""
    if chave in CACHE_RESPOSTAS:
        CACHE_RESPOSTAS.move_to_end(chave)
    CACHE_RESPOSTAS[chave] = valor
    if len(CACHE_RESPOSTAS) > MAX_CACHE:
        CACHE_RESPOSTAS.popitem(last=False)
