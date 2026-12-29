import hashlib
import json
import logging
from pathlib import Path
import time

from rapidocr_onnxruntime import RapidOCR

from core.config import VERSAO_PARSER_DOCS
from core.modelos import ChunkPrata, MetadadosBronze, RegistroNotaCorte
from ingestao.comum.escritor_bronze import escrever_atomico_texto
from processamento.extrator_notas_corte import (
    gerar_chunks_resumo_notas_corte,
    salvar_notas_corte_parquet,
)
from processamento.limpeza_documentos import (
    detectar_formato_por_magic_bytes,
    eh_conteudo_valido,
    extrair_ano_vigencia,
    limpar_texto_documento,
    resolver_titulo_documento,
    segmentar_por_estrutura_normativa,
)
from processamento.limpeza_html import (
    extrair_texto_principal,
    inferir_campus,
    inferir_prioridade_fonte,
)
from processamento.prata_documentos_io import (
    _DESTINOS_POR_CONTEXTO,
    _carregar_cache_prata,
    _carregar_registros_arquivos_bronze,
    _gravar_jsonl_atomico,
)
from processamento.prata_extratores_arquivo import extrair_texto_docx, processar_conteudo_pdf

logger = logging.getLogger(__name__)


def _adicionar_chunk_se_valido(
    destino_lista: list[ChunkPrata],
    hashes_vistos: set[str],
    *,
    chunk_id: str,
    contexto: str,
    slug: str,
    tipo_conteudo: str,
    titulo: str,
    secao: str,
    trecho: str,
    url_fonte: str,
    links: list[str],
    ano_vigencia: int | None = None,
) -> bool:
    if not eh_conteudo_valido(trecho):
        return False
    hash_texto = hashlib.sha256(trecho.encode("utf-8")).hexdigest()
    if hash_texto in hashes_vistos:
        return False
    hashes_vistos.add(hash_texto)
    destino_lista.append(
        ChunkPrata(
            chunk_id=chunk_id,
            contexto=contexto,
            slug=slug,
            tipo_conteudo=tipo_conteudo,
            titulo=titulo,
            secao=secao,
            campus=inferir_campus(slug, titulo, contexto),
            prioridade_fonte=inferir_prioridade_fonte(contexto, tipo_conteudo, slug),
            texto=trecho,
            url_fonte=url_fonte,
            links_referenciados=links,
            hash_conteudo=hash_texto,
            versao_parser=VERSAO_PARSER_DOCS,
            ano_vigencia=ano_vigencia,
        )
    )
    return True


def _segmentar_e_adicionar(
    grupo: list[ChunkPrata],
    hashes: set[str],
    meta: MetadadosBronze,
    *,
    texto: str,
    tipo_conteudo: str,
    prefixo_id: str,
    links: list[str],
) -> tuple[int, int]:
    titulo = resolver_titulo_documento(meta.slug, texto)
    ano_vigencia = extrair_ano_vigencia(meta.slug, titulo, texto)
    adicionados = 0
    descartados = 0
    for idx, (secao, trecho) in enumerate(
        segmentar_por_estrutura_normativa(texto, secao_inicial=titulo),
        start=1,
    ):
        ok = _adicionar_chunk_se_valido(
            grupo,
            hashes,
            chunk_id=f"{meta.contexto}__{meta.slug}__{prefixo_id}_{idx:03d}",
            contexto=meta.contexto,
            slug=meta.slug,
            tipo_conteudo=tipo_conteudo,
            titulo=titulo,
            secao=secao,
            trecho=trecho,
            url_fonte=str(meta.url),
            links=links,
            ano_vigencia=ano_vigencia,
        )
        if ok:
            adicionados += 1
        else:
            descartados += 1
    return adicionados, descartados


def processar_documentos_para_prata(diretorio_bronze: Path, diretorio_prata: Path) -> list[ChunkPrata]:
    """Processa documentos da Bronze para a Prata com cache incremental por SHA-256."""
    inicio = time.perf_counter()
    registros = _carregar_registros_arquivos_bronze(diretorio_bronze)

    manifesto_path = diretorio_prata / ".manifesto_documentos.json"
    manifesto_ant, chunks_cache, notas_cache = _carregar_cache_prata(diretorio_prata, manifesto_path)
    novo_manifesto: dict[str, dict[str, str]] = {}

    chunks_por_grupo: dict[str, list[ChunkPrata]] = {ctx: [] for ctx in _DESTINOS_POR_CONTEXTO}
    hashes_por_grupo: dict[str, set[str]] = {ctx: set() for ctx in _DESTINOS_POR_CONTEXTO}
    registros_notas_corte: list[RegistroNotaCorte] = []
    pdfs_sem_texto: list[str] = []
    docs_legados: list[str] = []
    motor_ocr: RapidOCR | None = None
    extraidos = 0
    reaproveitados = 0
    descartados = 0

    for meta in registros:
        if meta.contexto not in chunks_por_grupo:
            continue
        caminho = Path(meta.caminho_html)
        if not caminho.exists():
            continue

        chave_doc = f"{meta.contexto}__{meta.slug}"
        assinatura = {"sha256": meta.sha256, "versao_parser": VERSAO_PARSER_DOCS}
        grupo = chunks_por_grupo[meta.contexto]
        hashes = hashes_por_grupo[meta.contexto]

        if manifesto_ant.get(chave_doc) == assinatura:
            chunks_ant = chunks_cache.get((meta.contexto, meta.slug), [])
            notas_ant = notas_cache.get(meta.slug, []) if meta.contexto == "cops_arquivos" else []
            if chunks_ant or notas_ant:
                for c in chunks_ant:
                    if c.hash_conteudo not in hashes:
                        hashes.add(c.hash_conteudo)
                        grupo.append(c)
                registros_notas_corte.extend(notas_ant)
                novo_manifesto[chave_doc] = assinatura
                reaproveitados += 1
                extraidos += 1
                continue

        formato = detectar_formato_por_magic_bytes(caminho.read_bytes()[:32], caminho.suffix)
        if formato == "doc_legado":
            docs_legados.append(caminho.name)
            continue

        if formato == "pdf":
            texto_doc, notas_pdf, motor_ocr, sem_texto = processar_conteudo_pdf(caminho, meta, motor_ocr)
            if sem_texto:
                pdfs_sem_texto.append(caminho.name)
                continue
            if notas_pdf:
                extraidos += 1
                registros_notas_corte.extend(notas_pdf)
                novo_manifesto[chave_doc] = assinatura
            elif texto_doc:
                _, desc = _segmentar_e_adicionar(
                    grupo, hashes, meta, texto=texto_doc, tipo_conteudo="documento_pdf", prefixo_id="n", links=[]
                )
                extraidos += 1
                descartados += desc
                novo_manifesto[chave_doc] = assinatura

        elif formato == "docx":
            texto = limpar_texto_documento(extrair_texto_docx(caminho))
            if not texto:
                continue
            extraidos += 1
            _, desc = _segmentar_e_adicionar(
                grupo, hashes, meta, texto=texto, tipo_conteudo="documento_docx", prefixo_id="p", links=[]
            )
            descartados += desc
            novo_manifesto[chave_doc] = assinatura

        elif formato == "html":
            texto, links = extrair_texto_principal(caminho.read_text(encoding="utf-8", errors="ignore"))
            if not texto:
                continue
            extraidos += 1
            _, desc = _segmentar_e_adicionar(
                grupo, hashes, meta, texto=texto, tipo_conteudo="documento_html", prefixo_id="p", links=links
            )
            descartados += desc
            novo_manifesto[chave_doc] = assinatura

    if registros_notas_corte:
        destino_parquet = diretorio_prata / "cops" / "notas_corte.parquet"
        salvar_notas_corte_parquet(registros_notas_corte, destino_parquet)
        for chunk_resumo in gerar_chunks_resumo_notas_corte(registros_notas_corte):
            if chunk_resumo.hash_conteudo not in hashes_por_grupo["cops_arquivos"]:
                hashes_por_grupo["cops_arquivos"].add(chunk_resumo.hash_conteudo)
                chunks_por_grupo["cops_arquivos"].append(chunk_resumo)

    todos_chunks: list[ChunkPrata] = []
    for ctx, (pasta, nome_arquivo) in _DESTINOS_POR_CONTEXTO.items():
        destino = diretorio_prata / pasta / nome_arquivo
        lista = chunks_por_grupo[ctx]
        _gravar_jsonl_atomico(destino, lista)
        todos_chunks.extend(lista)
        logger.info("[prata:%s] %d chunks -> %s", pasta, len(lista), destino)

    escrever_atomico_texto(manifesto_path, json.dumps(novo_manifesto, ensure_ascii=False, indent=2))
    if pdfs_sem_texto:
        logger.warning("[prata:docs] %d PDFs sem texto (escaneados/imagem)", len(pdfs_sem_texto))
    if docs_legados:
        logger.warning("[prata:docs] %d arquivos .doc legados ignorados", len(docs_legados))

    logger.info(
        "[prata:docs] %d/%d documentos (%d em cache) -> %d chunks válidos (%d descartados) em %.2fs",
        extraidos,
        len(registros),
        reaproveitados,
        len(todos_chunks),
        descartados,
        time.perf_counter() - inicio,
    )
    return todos_chunks
