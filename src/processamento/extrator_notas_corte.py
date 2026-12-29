from __future__ import annotations

from pathlib import Path
import re
import unicodedata

import pymupdf

from core.modelos import RegistroNotaCorte
from processamento.notas_corte_persistencia import (  # noqa: F401
    gerar_chunks_resumo_notas_corte,
    salvar_notas_corte_parquet,
)

_MODALIDADES_RE = re.compile(r"\b(AC|LB_[A-Z]+|LI_[A-Z]+|L\d{1,2})\b")
_ANO_RE = re.compile(r"\b(20[1-3]\d)\b")

_SLUGS_NOTAS_CORTE_CONHECIDOS: dict[str, tuple[int, str]] = {
    "69edfwut8deej7v": (2026, "sisu"),
    "dxnrfheumrtldoq": (2025, "sisu"),
    "9qapm8ouhmeiuyz": (2024, "sisu"),
    "srr4shar8wiydxj": (2023, "sisu"),
}


def _normalizar_sem_acento(texto: str) -> str:
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii").lower()


def _limpar_numero_br(valor: str | None) -> float | None:
    if not valor:
        return None
    limpo = re.sub(r"[^\d,.\-]", "", valor.strip())
    if not limpo or limpo in {"-", ".", ","}:
        return None
    if "," in limpo and "." in limpo:
        limpo = limpo.replace(".", "").replace(",", ".")
    elif "," in limpo:
        limpo = limpo.replace(",", ".")
    try:
        return float(limpo)
    except ValueError:
        return None


def _limpar_inteiro(valor: str | None) -> int | None:
    num = _limpar_numero_br(valor)
    return int(round(num)) if num is not None else None


def _detectar_campus_linha(texto: str) -> str | None:
    norm = _normalizar_sem_acento(texto)
    if "campus itajuba" in norm:
        return "itajuba"
    if "campus itabira" in norm:
        return "itabira"
    if "campus pouso alegre" in norm:
        return "pouso_alegre"
    if "polo" in norm or "uab" in norm or "ead" in norm or "distancia" in norm:
        return "ead"
    if "semipresencial" in norm:
        return "semipresencial"
    return None


def _detectar_ano_e_processo(texto: str, slug: str) -> tuple[int | None, str]:
    chave = slug.lower().strip()
    if chave in _SLUGS_NOTAS_CORTE_CONHECIDOS:
        return _SLUGS_NOTAS_CORTE_CONHECIDOS[chave]

    norm = _normalizar_sem_acento(f"{slug} {texto}")
    processo = "sisu"
    if "vestibular" in norm:
        processo = "vestibular"
    elif "seriado" in norm:
        processo = "seriado"

    m = _ANO_RE.search(norm)
    ano = int(m.group(1)) if m else None
    return ano, processo


def eh_documento_notas_corte(slug: str, texto_amostra: str) -> bool:
    """Identifica PDFs tabulares de Relação Candidato/Vaga e Nota de Corte."""
    if slug.lower().strip() in _SLUGS_NOTAS_CORTE_CONHECIDOS:
        return True
    norm = _normalizar_sem_acento(texto_amostra)
    return "nota de corte" in norm and ("candidato" in norm or "modalidade" in norm or "lb_ep" in norm)


def _extrair_mapa_colunas(linha_atual: list[str | None], linha_anterior: list[str | None] | None) -> dict[str, int] | None:
    """Identifica índices das colunas de curso, métricas e modalidades em cabeçalhos de tabela."""
    mapa: dict[str, int] = {}
    num_cols = len(linha_atual)
    for idx in range(num_cols):
        cel_atual = (linha_atual[idx] or "").strip()
        cel_ant = (linha_anterior[idx] or "").strip() if linha_anterior and idx < len(linha_anterior) else ""
        combinado_upper = f"{cel_ant} {cel_atual}".upper()
        combinado_norm = _normalizar_sem_acento(combinado_upper)

        if idx == 0 and "curso" in combinado_norm:
            mapa["curso"] = idx
        elif "vagas" in combinado_norm or "v agas" in combinado_norm:
            mapa["vagas"] = idx
        elif "candidato" in combinado_norm or "an aos" in combinado_norm or "did t" in combinado_norm:
            mapa["candidatos"] = idx
        elif "c x v" in combinado_norm or "c v" in combinado_norm or ("c" in combinado_norm and "v" in combinado_norm and idx <= 3):
            mapa["relacao"] = idx

        match_mod = _MODALIDADES_RE.search(cel_atual.upper())
        if match_mod:
            mapa[f"mod:{match_mod.group(1)}"] = idx

    tem_modalidades = any(k.startswith("mod:") for k in mapa)
    return mapa if tem_modalidades else None


def extrair_notas_corte_de_pdf(caminho: Path, slug: str, url_fonte: str = "") -> list[RegistroNotaCorte]:
    """Extrai linhas estruturadas de Notas de Corte e Candidato/Vaga usando PyMuPDF find_tables()."""
    registros: list[RegistroNotaCorte] = []
    with pymupdf.open(caminho) as doc:
        texto_completo = "\n".join(p.get_text("text") for p in doc)
        ano_doc, processo = _detectar_ano_e_processo(texto_completo, slug)
        campus_atual = "itajuba"

        for pagina in doc:
            ano_pag, _ = _detectar_ano_e_processo(pagina.get_text("text"), slug)
            ano_efetivo = ano_pag or ano_doc
            if ano_efetivo is None:
                continue

            for tabela in pagina.find_tables().tables:
                linhas = tabela.extract()
                mapa_colunas: dict[str, int] | None = None
                for i, linha in enumerate(linhas):
                    texto_linha = " ".join((c or "").strip() for c in linha if c)
                    if not texto_linha:
                        continue

                    campus_detectado = _detectar_campus_linha(texto_linha)
                    if campus_detectado and (not any((c or "").strip() for c in linha[1:])):
                        campus_atual = campus_detectado
                        continue

                    if m_ano := _ANO_RE.search(texto_linha):
                        if len(texto_linha) <= 10:
                            ano_efetivo = int(m_ano.group(1))
                            continue

                    linha_ant = linhas[i - 1] if i > 0 else None
                    novo_mapa = _extrair_mapa_colunas(linha, linha_ant)
                    if novo_mapa is not None:
                        mapa_colunas = novo_mapa
                        continue

                    if not mapa_colunas:
                        continue

                    idx_curso = mapa_colunas.get("curso", 0)
                    nome_curso = re.sub(r"\s+", " ", (linha[idx_curso] or "").strip())
                    if not nome_curso or _normalizar_sem_acento(nome_curso) in {"curso", "total"}:
                        continue

                    vagas = _limpar_inteiro(linha[mapa_colunas["vagas"]]) if "vagas" in mapa_colunas else None
                    candidatos = _limpar_inteiro(linha[mapa_colunas["candidatos"]]) if "candidatos" in mapa_colunas else None
                    relacao = _limpar_numero_br(linha[mapa_colunas["relacao"]]) if "relacao" in mapa_colunas else None

                    for chave, col_idx in mapa_colunas.items():
                        if not chave.startswith("mod:") or col_idx >= len(linha):
                            continue
                        nota = _limpar_numero_br(linha[col_idx])
                        if nota is None or nota <= 0:
                            continue
                        modalidade = chave.removeprefix("mod:")
                        registros.append(
                            RegistroNotaCorte(
                                ano=ano_efetivo,
                                processo=processo,
                                campus=campus_atual,
                                curso=nome_curso,
                                vagas=vagas,
                                candidatos=candidatos,
                                relacao_cand_vaga=relacao,
                                modalidade=modalidade,
                                nota_corte=round(nota, 2),
                                url_fonte=url_fonte,
                                slug_origem=slug,
                            )
                        )
    return registros
