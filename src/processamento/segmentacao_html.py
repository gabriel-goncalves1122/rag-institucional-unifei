import re

_RE_HEADING_MD = re.compile(r"^(#{1,4})\s+(.+)$")
_RE_CTA_ISOLADO = re.compile(r"^(?:clique aqui|acesse aqui|saiba mais|leia mais)\.?$", re.I)


def segmentar_texto(texto: str, max_chars: int = 700, overlap: int = 100) -> list[str]:
    """Segmenta texto longo em blocos respeitando quebras de linha e sobreposição."""
    texto_limpo = texto.strip()
    if not texto_limpo:
        return []
    if len(texto_limpo) <= max_chars:
        return [texto_limpo]

    chunks: list[str] = []
    inicio = 0
    tamanho = len(texto_limpo)

    while inicio < tamanho:
        fim = min(inicio + max_chars, tamanho)
        if fim < tamanho:
            quebra = texto_limpo.rfind("\n", inicio, fim)
            if quebra > inicio + max_chars // 2:
                fim = quebra
        trecho = texto_limpo[inicio:fim].strip()
        if trecho:
            chunks.append(trecho)
        if fim >= tamanho:
            break
        inicio = max(fim - overlap, inicio + 1)

    return chunks


def _eh_apenas_heading(bloco: str) -> bool:
    linhas = [l.strip() for l in bloco.splitlines() if l.strip()]
    return bool(linhas) and all(_RE_HEADING_MD.match(l) for l in linhas)


def segmentar_por_secoes(
    texto: str,
    max_chars: int = 700,
    overlap: int = 100,
    secao_padrao: str = "Conteúdo Geral",
) -> list[tuple[str, str]]:
    """Segmenta texto Markdown por cabeçalhos, injetando o contexto da seção em cada chunk."""
    texto_limpo = texto.strip()
    if not texto_limpo:
        return []

    blocos: list[tuple[str, str]] = []
    secao_atual = secao_padrao
    linhas_atuais: list[str] = []

    for linha in texto_limpo.splitlines():
        l_strip = linha.strip()
        if _RE_CTA_ISOLADO.match(l_strip):
            continue
        if m := _RE_HEADING_MD.match(l_strip):
            corpo = "\n".join(linhas_atuais).strip()
            if corpo:
                blocos.append((secao_atual, corpo))
                linhas_atuais = []
            secao_atual = m.group(2).strip("* ").strip() or secao_atual
            linhas_atuais.append(linha)
        else:
            linhas_atuais.append(linha)

    corpo_final = "\n".join(linhas_atuais).strip()
    if corpo_final:
        blocos.append((secao_atual, corpo_final))

    resultado: list[tuple[str, str]] = []
    buffer_secao = ""
    buffer_textos: list[str] = []

    def _descarregar_buffer() -> None:
        if not buffer_textos:
            return
        combinado = "\n\n".join(buffer_textos).strip()
        if _eh_apenas_heading(combinado):
            return
        if len(combinado) <= max_chars:
            resultado.append((buffer_secao or secao_padrao, combinado))
            return
        prefixo = f"[{buffer_secao}]\n" if buffer_secao and buffer_secao != secao_padrao else ""
        limite_corpo = max(300, max_chars - len(prefixo))
        for parte in segmentar_texto(combinado, max_chars=limite_corpo, overlap=overlap):
            if _eh_apenas_heading(parte):
                continue
            conteudo = f"{prefixo}{parte}" if prefixo and not parte.startswith(f"[{buffer_secao}]") and not parte.startswith("#") else parte
            resultado.append((buffer_secao or secao_padrao, conteudo))

    for sec, corpo in blocos:
        if _eh_apenas_heading(corpo):
            continue
        tamanho_atual = sum(len(t) + 2 for t in buffer_textos)
        if buffer_textos and tamanho_atual + len(corpo) > max_chars:
            _descarregar_buffer()
            buffer_textos = []
            buffer_secao = sec
        if not buffer_textos:
            buffer_secao = sec
        buffer_textos.append(corpo)

    _descarregar_buffer()
    return resultado
