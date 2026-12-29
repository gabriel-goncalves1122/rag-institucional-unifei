from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Iterator
import json
import logging
from pathlib import Path

from fastmcp import FastMCP
import httpx
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response, StreamingResponse

from ia.cliente_ollama import gerar_resposta_ollama_stream
from ia.controle_requisicoes import (
    ControladorFilaLLM,
    ControladorTaxaIP,
    FilaLotadaErro,
    validar_payload_chat,
)
from ia.mcp_cache_seguranca import (
    CACHE_RESPOSTAS,
    RESPOSTA_BLOQUEIO_PROMPT,
    chave_cache_consulta,
    eh_tentativa_vazamento_prompt,
    salvar_no_cache,
)
from ia.mcp_contratos import RespostaRAG
from ia.prompt_rag import montar_mensagens_rag
from indexacao.repositorio_duckdb import ResultadoBuscaOuro

logger = logging.getLogger(__name__)


def montar_bundle_widget_js(pasta_widget: Path) -> str:
    """Compõe widget.js único injetando widget-markdown.js e widget-styles.css no Shadow DOM."""
    template = (pasta_widget / "widget.js").read_text(encoding="utf-8")
    markdown_js = (pasta_widget / "widget-markdown.js").read_text(encoding="utf-8")
    estilos_css = (pasta_widget / "widget-styles.css").read_text(encoding="utf-8")
    estilos_escapados = estilos_css.replace("\\", "\\\\").replace("`", "\\`").replace("${", "\\${")
    return (
        template.replace("/*__PRG_WIDGET_MARKDOWN__*/", markdown_js)
        .replace("/*__PRG_WIDGET_CSS__*/", estilos_escapados)
    )


def registrar_rotas_http(
    mcp: FastMCP,
    *,
    controlador_taxa: ControladorTaxaIP,
    fila_llm: ControladorFilaLLM,
    raiz_projeto: Path,
    ollama_base_url: str,
    ollama_model: str,
    resolver_contexto: Callable[[str, list[dict[str, str]] | None], tuple[str, list[dict[str, str]] | None]],
    buscar_trechos: Callable[..., list[ResultadoBuscaOuro]],
    obter_cliente_ollama: Callable[[], httpx.Client],
) -> None:
    """Registra rotas HTTP (/health, /widget*, /chat/stream) no servidor FastMCP com DIP."""
    pasta_widget = raiz_projeto / "src" / "ui" / "widget"

    @mcp.custom_route("/health", methods=["GET"])
    async def health_check(_request: Request) -> JSONResponse:
        """Endpoint de saúde usado pelo healthcheck do Docker Compose."""
        return JSONResponse({"status": "ok", "fila_llm": fila_llm.status()})

    @mcp.custom_route("/widget.js", methods=["GET"])
    async def servir_widget_js(_request: Request) -> Response:
        """Serve o Web Component Shadow DOM embutível em sites institucionais."""
        conteudo = montar_bundle_widget_js(pasta_widget)
        return Response(conteudo, media_type="application/javascript; charset=utf-8")

    @mcp.custom_route("/widget/demo", methods=["GET"])
    async def servir_widget_demo(_request: Request) -> HTMLResponse:
        """Serve página HTML de demonstração do widget flutuante da PRG."""
        conteudo = (pasta_widget / "demo.html").read_text(encoding="utf-8")
        return HTMLResponse(conteudo)

    @mcp.custom_route("/chat/stream", methods=["POST"])
    async def chat_stream(request: Request) -> StreamingResponse | JSONResponse:
        """Rota HTTP de streaming NDJSON com rate limit por IP, validação, cache e fila de GPU."""
        ip = request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (
            request.client.host if request.client else "local"
        )
        permitido, espera = controlador_taxa.permitir(ip)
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
        _, historico_filtrado = resolver_contexto(pergunta, historico)
        chave_cache = chave_cache_consulta(pergunta, contexto)
        if not historico_filtrado and chave_cache in CACHE_RESPOSTAS:
            cached = CACHE_RESPOSTAS[chave_cache]

            def _iter_cache() -> Iterator[str]:
                yield json.dumps({"token": cached.resposta}, ensure_ascii=False) + "\n"
                yield json.dumps({"done": True, "fontes": cached.fontes}, ensure_ascii=False) + "\n"

            return StreamingResponse(_iter_cache(), media_type="application/x-ndjson")

        slot_cm = fila_llm.slot(timeout_espera=15.0)
        try:
            await slot_cm.__aenter__()
        except FilaLotadaErro as erro:
            return JSONResponse({"erro": str(erro)}, status_code=503)

        async def _iter_stream() -> AsyncIterator[str]:
            partes: list[str] = []
            try:
                trechos = await asyncio.to_thread(
                    buscar_trechos,
                    pergunta,
                    contexto=contexto,
                    historico=historico_filtrado,
                )
                mensagens = montar_mensagens_rag(pergunta, trechos, historico=historico_filtrado)
                fontes = list(dict.fromkeys(t.url_fonte for t in trechos))
                for token in gerar_resposta_ollama_stream(
                    mensagens=mensagens,
                    base_url=ollama_base_url,
                    modelo=ollama_model,
                    cliente=obter_cliente_ollama(),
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
