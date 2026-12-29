import hashlib
from html.parser import HTMLParser
from pathlib import Path
import re
import unicodedata

from ingestao.comum.download_documentos import (  # noqa: F401
    _eh_pagina_login,
    detectar_extensao,
    normalizar_url_download,
    salvar_documentos_bronze,
)

_DOMINIOS_DOCUMENTOS = (
    "owncloud.unifei.edu.br",
    "drive.unifei.edu.br",
    "drive.google.com/file/",
    "docs.google.com/document/",
    "atosnormativos.unifei.edu.br",
)

_TERMOS_EXCLUIDOS = (
    "resultado",
    "gabarito",
    "caderno de prova",
    "prova",
    "local de prova",
    "convocad",
    "homologacao",
    "inscricoes",
    "isencao",
    "relatorio anual",
    "pesquisa de egresso",
)


def _normalizar_texto(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", sem_acento).strip().lower()


def _gerar_slug(texto: str, url: str) -> str:
    base = _normalizar_texto(texto) or _normalizar_texto(url.rstrip("/").split("/")[-1])
    slug = re.sub(r"[^a-z0-9]+", "-", base).strip("-")
    return slug[:70] or hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]


class _ColetorLinks(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._href_atual: str | None = None
        self._texto_atual: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self._href_atual = href
                self._texto_atual = []

    def handle_data(self, data: str) -> None:
        if self._href_atual is not None:
            self._texto_atual.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._href_atual is not None:
            self.links.append(("".join(self._texto_atual).strip(), self._href_atual.strip()))
            self._href_atual = None
            self._texto_atual = []


def extrair_links_documentos_filtrados(html: str) -> dict[str, str]:
    """Extrai links de documentos estáticos de um HTML, excluindo resultados/provas/gabaritos."""
    parser = _ColetorLinks()
    parser.feed(html)

    encontrados: dict[str, str] = {}
    urls_vistas: set[str] = set()

    for texto, url in parser.links:
        url_limpa = url.strip()
        if not url_limpa.startswith("http") or url_limpa in urls_vistas:
            continue

        url_lower = url_limpa.lower()
        if "accounts.google.com" in url_lower:
            continue
        eh_documento = any(dom in url_lower for dom in _DOMINIOS_DOCUMENTOS) or url_lower.endswith((".pdf", ".docx", ".doc"))
        if not eh_documento:
            continue

        texto_norm = _normalizar_texto(f"{texto} {url_limpa}")
        if any(termo in texto_norm for termo in _TERMOS_EXCLUIDOS):
            continue

        urls_vistas.add(url_limpa)
        slug = _gerar_slug(texto, url_limpa)
        while slug in encontrados:
            slug = f"{slug[:62]}-{hashlib.sha1(url_limpa.encode('utf-8')).hexdigest()[:6]}"
        encontrados[slug] = url_limpa

    return encontrados


def descobrir_documentos_do_diretorio(diretorio_contexto: Path) -> dict[str, str]:
    """Lê todos os HTMLs salvos de um contexto e extrai links de documentos filtrados."""
    links: dict[str, str] = {}
    for arquivo_html in sorted(diretorio_contexto.glob("*.html")):
        html = arquivo_html.read_text(encoding="utf-8", errors="ignore")
        links.update(extrair_links_documentos_filtrados(html))
    return links
