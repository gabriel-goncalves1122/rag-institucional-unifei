from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from functools import lru_cache
import json
import logging

from fastmcp import FastMCP
import httpx
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
import uvicorn

from core.config import (
    CAMINHO_BANCO_OURO,
    CORS_ORIGINS,
    DIMENSAO_EMBEDDING,
    MAX_FILA_LLM,
    MCP_HOST,
    MCP_PORT,
    MODELO_EMBEDDING,
    MODELO_RERANKER,
    OLLAMA_BASE_URL,
    OLLAMA_MODEL,
    RAIZ_PROJETO,
    RATE_LIMIT_POR_HORA,
    RATE_LIMIT_POR_MINUTO,
    RERANKER_ATIVO,
)
from core.logging_config import configurar_logging
from core.modelos import CursoEstruturado
from ia.cliente_ollama import gerar_resposta_ollama, gerar_resposta_ollama_stream
from ia.controle_requisicoes import (
    ControladorFilaLLM,
    ControladorTaxaIP,
    FilaLotadaErro,
    validar_payload_chat,
)
from ia.mcp_cache_seguranca import (
    CACHE_RESPOSTAS as _CACHE_RESPOSTAS,
    RESPOSTA_BLOQUEIO_PROMPT,
    chave_cache_consulta,
    eh_tentativa_vazamento_prompt,
    salvar_no_cache,
)
from ia.mcp_contratos import RespostaRAG, TrechoEncontrado, resolver_setor_atendimento
from ia.mcp_ferramentas_estruturadas import _extrair_filtros_nota_corte
from ia.mcp_recuperacao import buscar_trechos_diversos, resolver_contexto_conversa
from ia.prompt_rag import montar_mensagens_rag
from indexacao.embedder import gerar_embedding_consulta
from indexacao.repositorio_duckdb import NotaCorteConsulta, RepositorioOuroDuckDB, ResultadoBuscaOuro
from indexacao.reranker import _obter_reranker

logger = logging.getLogger(__name__)

mcp = FastMCP("prg-unifei-rag")
_CONTROLADOR_TAXA = ControladorTaxaIP(
    limite_por_minuto=RATE_LIMIT_POR_MINUTO,
    limite_por_hora=RATE_LIMIT_POR_HORA,
)
_FILA_LLM = ControladorFilaLLM(max_concorrentes=1, max_espera=MAX_FILA_LLM)


@lru_cache(maxsize=1)
def _obter_cliente_ollama() -> httpx.Client:
    return httpx.Client(timeout=120.0)


def _resolver_contexto_conversa(
    pergunta: str,
    historico: list[dict[str, str]] | None,
) -> tuple[str, list[dict[str, str]] | None]:
    return resolver_contexto_conversa(
        pergunta,
        historico,
        modelo_embedding=MODELO_EMBEDDING,
        gerador_embedding=gerar_embedding_consulta,
    )


def _buscar_trechos_diversos(
    pergunta: str,
    contexto: str | None = None,
    historico: list[dict[str, str]] | None = None,
) -> list[ResultadoBuscaOuro]:
    return buscar_trechos_diversos(
        pergunta,
        caminho_banco=CAMINHO_BANCO_OURO,
        dimensao_embedding=DIMENSAO_EMBEDDING,
        modelo_embedding=MODELO_EMBEDDING,
        reranker_ativo=RERANKER_ATIVO,
        gerador_embedding=gerar_embedding_consulta,
        contexto=contexto,
        historico=historico,
    )


@mcp.custom_route("/health", methods=["GET"])
async def health_check(_request: Request) -> JSONResponse:
    """Endpoint de saúde usado pelo healthcheck do Docker Compose."""
    return JSONResponse({"status": "ok", "fila_llm": _FILA_LLM.status()})


@mcp.custom_route("/widget.js", methods=["GET"])
async def servir_widget_js(_request: Request) -> Response:
    """Serve o Web Component Shadow DOM embutível em sites institucionais."""
    conteudo = (RAIZ_PROJETO / "src" / "ui" / "widget" / "widget.js").read_text(encoding="utf-8")
    return Response(conteudo, media_type="application/javascript; charset=utf-8")


@mcp.custom_route("/widget/demo", methods=["GET"])
async def servir_widget_demo(_request: Request) -> HTMLResponse:
    """Serve página HTML de demonstração do widget flutuante da PRG."""
    conteudo = (RAIZ_PROJETO / "src" / "ui" / "widget" / "demo.html").read_text(encoding="utf-8")
    return HTMLResponse(conteudo)


@mcp.custom_route("/chat/stream", methods=["POST"])
async def chat_stream(request: Request) -> StreamingResponse | JSONResponse:
    """Rota HTTP de streaming NDJSON com rate limit por IP, validação, cache e fila de GPU."""
    ip = request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (
        request.client.host if request.client else "local"
    )
    permitido, espera = _CONTROLADOR_TAXA.permitir(ip)
    if not permitido:
        return JSONResponse(
            {"erro": f"Muitas perguntas em sequência. Aguarde {espera}s e tente novamente."},
            status_code=429,
            headers={"Retry-After": str(espera)},
        )

    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"erro": "Corpo JSON inválido."}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"erro": "O corpo da requisição deve ser um objeto JSON."}, status_code=400)

    try:
        pergunta, historico = validar_payload_chat(body.get("pergunta"), body.get("historico"))
    except ValueError as erro:
        return JSONResponse({"erro": str(erro)}, status_code=400)

    if eh_tentativa_vazamento_prompt(pergunta):
        def _iter_bloqueio() -> Iterator[str]:
            yield json.dumps({"token": RESPOSTA_BLOQUEIO_PROMPT}, ensure_ascii=False) + "\n"
            yield json.dumps({"done": True, "fontes": []}, ensure_ascii=False) + "\n"

        return StreamingResponse(_iter_bloqueio(), media_type="application/x-ndjson")

    contexto = body.get("contexto")
    _, historico_filtrado = _resolver_contexto_conversa(pergunta, historico)
    chave_cache = chave_cache_consulta(pergunta, contexto)
    if not historico_filtrado and chave_cache in _CACHE_RESPOSTAS:
        cached = _CACHE_RESPOSTAS[chave_cache]

        def _iter_cache() -> Iterator[str]:
            yield json.dumps({"token": cached.resposta}, ensure_ascii=False) + "\n"
            yield json.dumps({"done": True, "fontes": cached.fontes}, ensure_ascii=False) + "\n"

        return StreamingResponse(_iter_cache(), media_type="application/x-ndjson")

    slot_cm = _FILA_LLM.slot(timeout_espera=15.0)
    try:
        await slot_cm.__aenter__()
    except FilaLotadaErro as erro:
        return JSONResponse({"erro": str(erro)}, status_code=503)

    async def _iter_stream() -> AsyncIterator[str]:
        partes: list[str] = []
        try:
            trechos = await asyncio.to_thread(
                _buscar_trechos_diversos,
                pergunta,
                contexto=contexto,
                historico=historico_filtrado,
            )
            mensagens = montar_mensagens_rag(pergunta, trechos, historico=historico_filtrado)
            fontes = list(dict.fromkeys(t.url_fonte for t in trechos))
            for token in gerar_resposta_ollama_stream(
                mensagens=mensagens,
                base_url=OLLAMA_BASE_URL,
                modelo=OLLAMA_MODEL,
                cliente=_obter_cliente_ollama(),
            ):
                partes.append(token)
                yield json.dumps({"token": token}, ensure_ascii=False) + "\n"
                await asyncio.sleep(0)
            if not historico_filtrado and partes:
                salvar_no_cache(chave_cache, RespostaRAG(resposta="".join(partes).strip(), fontes=fontes))
            yield json.dumps({"done": True, "fontes": fontes}, ensure_ascii=False) + "\n"
        except Exception:
            logger.exception("Erro durante streaming da resposta RAG")
            yield json.dumps(
                {"erro": "Não foi possível gerar a resposta no momento. Tente novamente."},
                ensure_ascii=False,
            ) + "\n"
        finally:
            await slot_cm.__aexit__(None, None, None)

    return StreamingResponse(_iter_stream(), media_type="application/x-ndjson")


@mcp.tool()
def buscar_base_prg(
    pergunta: str,
    contexto: str | None = None,
    top_k: int = 5,
) -> list[TrechoEncontrado]:
    """Busca híbrida (Vetorial + BM25) na Camada Ouro da PRG/UNIFEI."""
    emb = gerar_embedding_consulta(pergunta, MODELO_EMBEDDING)
    with RepositorioOuroDuckDB(CAMINHO_BANCO_OURO, dimensao=DIMENSAO_EMBEDDING, read_only=True) as repo:
        resultados = repo.buscar_hibrido(pergunta, emb, top_k=top_k, contexto=contexto)
    return [
        TrechoEncontrado(
            chunk_id=r.chunk_id,
            contexto=r.contexto,
            titulo=r.titulo,
            secao=r.secao,
            texto=r.texto,
            url_fonte=r.url_fonte,
            score=r.score,
        )
        for r in resultados
    ]


@mcp.tool()
def responder_duvida_prg(
    pergunta: str,
    contexto: str | None = None,
    historico: list[dict[str, str]] | None = None,
) -> RespostaRAG:
    """Executa o fluxo RAG completo: busca na Camada Ouro e sintetiza resposta com o Ollama."""
    if eh_tentativa_vazamento_prompt(pergunta):
        return RespostaRAG(resposta=RESPOSTA_BLOQUEIO_PROMPT, fontes=[])

    _, historico_filtrado = _resolver_contexto_conversa(pergunta, historico)
    chave_cache = chave_cache_consulta(pergunta, contexto)
    if not historico_filtrado and chave_cache in _CACHE_RESPOSTAS:
        return _CACHE_RESPOSTAS[chave_cache]

    trechos = _buscar_trechos_diversos(pergunta, contexto=contexto, historico=historico_filtrado)
    mensagens = montar_mensagens_rag(pergunta, trechos, historico=historico_filtrado)
    texto_resposta = gerar_resposta_ollama(
        mensagens=mensagens,
        base_url=OLLAMA_BASE_URL,
        modelo=OLLAMA_MODEL,
        cliente=_obter_cliente_ollama(),
    )
    fontes = list(dict.fromkeys(t.url_fonte for t in trechos))
    resultado = RespostaRAG(resposta=texto_resposta, fontes=fontes)
    if not historico_filtrado:
        salvar_no_cache(chave_cache, resultado)
    return resultado


@mcp.tool()
def consultar_curso(nome: str, campus: str | None = None) -> list[CursoEstruturado]:
    """Consulta dados estruturados de um curso de graduação na tabela dim_cursos."""
    with RepositorioOuroDuckDB(CAMINHO_BANCO_OURO, dimensao=DIMENSAO_EMBEDDING, read_only=True) as repo:
        return repo.buscar_cursos(nome, campus=campus)


@mcp.tool()
def consultar_notas_corte(
    curso: str,
    ano: int | None = None,
    modalidade: str | None = None,
    campus: str | None = None,
) -> list[NotaCorteConsulta]:
    """Consulta notas de corte oficiais e relação candidato/vaga na fato_notas_corte."""
    with RepositorioOuroDuckDB(CAMINHO_BANCO_OURO, dimensao=DIMENSAO_EMBEDDING, read_only=True) as repo:
        return repo.consultar_notas_corte(curso, ano=ano, modalidade=modalidade, campus=campus)


@mcp.tool()
def listar_cursos_unifei(
    campus: str | None = None,
    area_ou_unidade: str | None = None,
) -> list[CursoEstruturado]:
    """Lista cursos da UNIFEI filtrados por campus ou área/unidade acadêmica."""
    with RepositorioOuroDuckDB(CAMINHO_BANCO_OURO, dimensao=DIMENSAO_EMBEDDING, read_only=True) as repo:
        return repo.listar_cursos(campus=campus, area_ou_unidade=area_ou_unidade)


@mcp.tool()
def consultar_ranking_notas_corte(
    ano: int | None = None,
    campus: str | None = None,
    modalidade: str = "AC",
    ordenar_por: str = "concorrencia",
    limite: int = 8,
) -> list[NotaCorteConsulta]:
    """Retorna ranking de cursos por relação candidato/vaga ou nota de corte."""
    with RepositorioOuroDuckDB(CAMINHO_BANCO_OURO, dimensao=DIMENSAO_EMBEDDING, read_only=True) as repo:
        return repo.consultar_ranking_notas_corte(
            ano=ano,
            campus=campus,
            modalidade=modalidade,
            ordenar_por=ordenar_por,
            limite=limite,
        )


@mcp.tool()
def indicar_setor_atendimento(assunto: str, campus: str = "itajuba") -> dict[str, str]:
    """Indica o setor, e-mail e telefone da PRG para atendimento humano."""
    return resolver_setor_atendimento(assunto, campus=campus)


def executar() -> None:
    """Inicia o servidor FastMCP/Starlette via HTTP após pré-aquecer embeddings e reranker."""
    configurar_logging()
    gerar_embedding_consulta("warmup", MODELO_EMBEDDING)
    if RERANKER_ATIVO:
        _obter_reranker(MODELO_RERANKER)
    logger.info(
        "Iniciando FastMCP em http://%s:%d (modelo=%s, reranker=%s)",
        MCP_HOST,
        MCP_PORT,
        OLLAMA_MODEL,
        RERANKER_ATIVO,
    )
    app = mcp.http_app(
        middleware=[
            Middleware(
                CORSMiddleware,
                allow_origins=CORS_ORIGINS,
                allow_methods=["GET", "POST", "OPTIONS"],
                allow_headers=["Content-Type"],
            )
        ]
    )
    uvicorn.run(app, host=MCP_HOST, port=MCP_PORT)


if __name__ == "__main__":
    executar()
