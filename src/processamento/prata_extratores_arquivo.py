from io import BytesIO
import logging
from pathlib import Path

from docx import Document
import numpy as np
from PIL import Image
import pymupdf
import pymupdf4llm
from rapidocr_onnxruntime import RapidOCR

from core.modelos import MetadadosBronze, RegistroNotaCorte
from processamento.extrator_notas_corte import eh_documento_notas_corte, extrair_notas_corte_de_pdf
from processamento.limpeza_documentos import limpar_texto_documento, remover_cabecalhos_rodapes_repetidos

logger = logging.getLogger(__name__)


def extrair_paginas_pdf_texto(caminho: Path) -> list[str]:
    """Extrai texto nativo página a página de um PDF via PyMuPDF."""
    paginas: list[str] = []
    with pymupdf.open(caminho) as doc:
        for pagina in doc:
            paginas.append(pagina.get_text("text"))
    return paginas


def extrair_paginas_pdf_markdown(caminho: Path) -> list[str]:
    """Extrai PDF como Markdown por página (com fallback para texto nativo)."""
    try:
        paginas_md = pymupdf4llm.to_markdown(str(caminho), page_chunks=True, use_ocr=False)
        if isinstance(paginas_md, list):
            return [str(p.get("text", "")) for p in paginas_md]
    except Exception as exc:
        logger.debug("[prata:docs] Fallback para get_text em %s: %s", caminho.name, exc)
    return extrair_paginas_pdf_texto(caminho)


def extrair_paginas_pdf_ocr(caminho: Path, motor: RapidOCR, max_paginas: int = 20) -> list[str]:
    """Aplica OCR página a página em PDFs escaneados usando PyMuPDF + RapidOCR."""
    paginas: list[str] = []
    with pymupdf.open(caminho) as doc:
        for idx, pagina in enumerate(doc):
            if idx >= max_paginas:
                logger.warning("[prata:docs] OCR limitado às primeiras %d páginas de %s", max_paginas, caminho.name)
                break
            pix = pagina.get_pixmap(dpi=150)
            img = Image.open(BytesIO(pix.tobytes("png"))).convert("RGB")
            img.thumbnail((1400, 1400))
            resultado, _ = motor(np.array(img))
            linhas = [item[1].strip() for item in (resultado or []) if len(item) >= 2 and item[1].strip()]
            paginas.append("\n".join(linhas))
    return paginas


def extrair_texto_docx(caminho: Path) -> str:
    """Extrai parágrafos e tabelas de arquivos DOCX em texto estruturado."""
    doc = Document(str(caminho))
    partes = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    for tabela in doc.tables:
        for linha in tabela.rows:
            celulas = [c.text.strip() for c in linha.cells if c.text.strip()]
            if celulas:
                partes.append(" | ".join(celulas))
    return "\n".join(partes)


def processar_conteudo_pdf(
    caminho: Path,
    meta: MetadadosBronze,
    motor_ocr: RapidOCR | None,
) -> tuple[str | None, list[RegistroNotaCorte], RapidOCR | None, bool]:
    """Extrai texto limpo ou registros de notas de corte de um PDF. Retorna (texto, notas, motor_ocr, sem_texto)."""
    paginas_brutas = extrair_paginas_pdf_texto(caminho)
    amostra_texto = "\n".join(paginas_brutas[:2])

    if eh_documento_notas_corte(meta.slug, amostra_texto):
        notas_pdf = extrair_notas_corte_de_pdf(caminho, meta.slug, url_fonte=str(meta.url))
        if notas_pdf:
            logger.info("[prata:notas_corte] %d registros tabulares extraídos de %s", len(notas_pdf), caminho.name)
            return None, notas_pdf, motor_ocr, False

    if meta.contexto == "institucional_arquivos" and any(p.strip() for p in paginas_brutas):
        paginas_brutas = extrair_paginas_pdf_markdown(caminho)

    paginas_limpas = [limpar_texto_documento(p) for p in remover_cabecalhos_rodapes_repetidos(paginas_brutas)]
    if not any(paginas_limpas):
        if meta.contexto != "cursos_arquivos":
            logger.info("[prata:docs] Aplicando OCR em PDF escaneado (%s): %s", meta.contexto, caminho.name)
            motor_ocr = motor_ocr or RapidOCR()
            paginas_ocr = extrair_paginas_pdf_ocr(caminho, motor_ocr)
            paginas_limpas = [limpar_texto_documento(p) for p in remover_cabecalhos_rodapes_repetidos(paginas_ocr)]
        if not any(paginas_limpas):
            return None, [], motor_ocr, True

    return "\n".join(p for p in paginas_limpas if p), [], motor_ocr, False
