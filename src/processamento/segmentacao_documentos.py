import re

from processamento.segmentacao_html import segmentar_texto

_RE_ANO_VIGENCIA = re.compile(r"\b(20[1-3]\d)\b")
_RE_SECAO_NORMATIVA = re.compile(
    r"^(?:#{1,4}\s+(.+)|(?:CAP[IÍ]TULO|SE[ÇC][ÃA]O|T[IÍ]TULO|ANEXO)\s+[IVXLCDM\dA-Z]+.*)$",
    re.IGNORECASE,
)
_RE_ARTIGO_OU_ITEM = re.compile(
    r"^(?:Art\.\s*\d+[º°o]?\.?|\d+\.\d+(?:\.\d+)?\s+[A-ZÁÉÍÓÚÂÊÔÃÕÇ])",
)


def extrair_ano_vigencia(slug: str, titulo: str, texto: str = "") -> int | None:
    """Extrai o ano de referência/vigência mais provável a partir do slug, título ou início do texto."""
    anos = [int(a) for a in _RE_ANO_VIGENCIA.findall(f"{slug} {titulo} {texto[:400]}")]
    return max(anos) if anos else None


def segmentar_por_estrutura_normativa(
    texto: str,
    max_chars: int = 700,
    overlap: int = 100,
    secao_inicial: str = "Documento",
) -> list[tuple[str, str]]:
    """Segmenta normas, resoluções e editais respeitando capítulos, artigos e itens numerados."""
    texto_limpo = texto.strip()
    if not texto_limpo:
        return []
    if len(texto_limpo) <= max_chars:
        return [(secao_inicial, texto_limpo)]

    unidades: list[tuple[str, str]] = []
    secao_atual = secao_inicial
    bloco_atual: list[str] = []

    for linha in texto_limpo.splitlines():
        l_strip = linha.strip()
        if not l_strip:
            continue
        if m := _RE_SECAO_NORMATIVA.match(l_strip):
            if bloco_atual:
                unidades.append((secao_atual, "\n".join(bloco_atual)))
                bloco_atual = []
            secao_atual = (m.group(1) or l_strip).strip("#* ").strip()[:120]
            bloco_atual.append(l_strip)
        elif _RE_ARTIGO_OU_ITEM.match(l_strip) and bloco_atual:
            unidades.append((secao_atual, "\n".join(bloco_atual)))
            bloco_atual = [l_strip]
        else:
            bloco_atual.append(l_strip)

    if bloco_atual:
        unidades.append((secao_atual, "\n".join(bloco_atual)))

    chunks: list[tuple[str, str]] = []
    sec_buf = secao_inicial
    textos_buf: list[str] = []

    def _flush() -> None:
        if not textos_buf:
            return
        combinado = "\n".join(textos_buf).strip()
        if len(combinado) <= max_chars:
            chunks.append((sec_buf, combinado))
            return
        prefixo = f"[{sec_buf}]\n" if sec_buf and sec_buf != secao_inicial else ""
        limite = max(300, max_chars - len(prefixo))
        for parte in segmentar_texto(combinado, max_chars=limite, overlap=overlap):
            trecho = f"{prefixo}{parte}" if prefixo and not parte.startswith(f"[{sec_buf}]") else parte
            chunks.append((sec_buf, trecho))

    for sec, unidade in unidades:
        tam_buf = sum(len(t) + 1 for t in textos_buf)
        if textos_buf and (tam_buf + len(unidade) > max_chars or (sec != sec_buf and tam_buf >= max_chars // 2)):
            _flush()
            textos_buf = []
            sec_buf = sec
        if not textos_buf:
            sec_buf = sec
        textos_buf.append(unidade)

    _flush()
    return chunks
