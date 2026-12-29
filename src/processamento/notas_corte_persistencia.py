from __future__ import annotations

from collections import defaultdict
import hashlib
from pathlib import Path
import re
import unicodedata

import duckdb

from core.config import VERSAO_PARSER_DOCS
from core.modelos import ChunkPrata, RegistroNotaCorte


def _normalizar_ascii(texto: str) -> str:
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii").lower()


def gerar_chunks_resumo_notas_corte(registros: list[RegistroNotaCorte]) -> list[ChunkPrata]:
    """Gera chunks Markdown resumidos por curso/ano/campus para busca semântica na Ouro."""
    agrupado: dict[tuple[int, str, str, str, str], list[RegistroNotaCorte]] = defaultdict(list)
    for reg in registros:
        agrupado[(reg.ano, reg.processo, reg.campus, reg.slug_origem, reg.curso)].append(reg)

    chunks: list[ChunkPrata] = []
    ids_vistos: set[str] = set()
    for (ano, processo, campus, slug_origem, curso), itens in sorted(agrupado.items()):
        primeiro = itens[0]
        metricas = []
        if primeiro.vagas is not None:
            metricas.append(f"Vagas: {primeiro.vagas}")
        if primeiro.candidatos is not None:
            metricas.append(f"Inscritos: {primeiro.candidatos}")
        if primeiro.relacao_cand_vaga is not None:
            metricas.append(f"Candidato/vaga: {primeiro.relacao_cand_vaga:.2f}")

        notas_fmt = " | ".join(f"{item.modalidade}: {item.nota_corte:.2f}" for item in itens)
        cabecalho_metricas = f" ({', '.join(metricas)})" if metricas else ""
        texto = (
            f"Notas de Corte {processo.upper()} {ano} — {curso} (Campus {campus}){cabecalho_metricas}.\n"
            f"Modalidades: {notas_fmt}."
        )
        hash_texto = hashlib.sha256(texto.encode("utf-8")).hexdigest()
        slug_curso = re.sub(r"[^a-z0-9]+", "-", _normalizar_ascii(curso)).strip("-")[:36]
        chunk_id = f"cops_notas_corte__{processo}_{ano}_{campus}_{slug_curso}_{slug_origem[:8]}"
        if chunk_id in ids_vistos:
            chunk_id = f"{chunk_id}_{hash_texto[:6]}"
        ids_vistos.add(chunk_id)
        chunks.append(
            ChunkPrata(
                chunk_id=chunk_id,
                contexto="cops_arquivos",
                slug=primeiro.slug_origem,
                tipo_conteudo="tabela_notas_corte",
                titulo=f"Candidato/Vaga e Nota de Corte {ano} ({processo.upper()})",
                secao=f"{curso} — Campus {campus}",
                campus=campus,
                prioridade_fonte=0.90,
                texto=texto,
                url_fonte=primeiro.url_fonte or "https://prg.unifei.edu.br/cops/candidato-vaga-nota-de-corte/",
                links_referenciados=[],
                hash_conteudo=hash_texto,
                versao_parser=VERSAO_PARSER_DOCS,
                ano_vigencia=ano,
            )
        )
    return chunks


def salvar_notas_corte_parquet(registros: list[RegistroNotaCorte], destino: Path) -> None:
    """Persiste registros de notas de corte em Apache Parquet via DuckDB de forma atômica."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino_tmp = destino.with_suffix(".parquet.tmp")
    destino_tmp.unlink(missing_ok=True)

    with duckdb.connect(":memory:") as conn:
        conn.execute(
            """
            CREATE TABLE notas_corte_tmp (
                ano INTEGER NOT NULL,
                processo VARCHAR NOT NULL,
                campus VARCHAR NOT NULL,
                curso VARCHAR NOT NULL,
                vagas INTEGER,
                candidatos INTEGER,
                relacao_cand_vaga DOUBLE,
                modalidade VARCHAR NOT NULL,
                nota_corte DOUBLE NOT NULL,
                url_fonte VARCHAR NOT NULL,
                slug_origem VARCHAR NOT NULL
            )
            """
        )
        if registros:
            conn.executemany(
                "INSERT INTO notas_corte_tmp VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        r.ano,
                        r.processo,
                        r.campus,
                        r.curso,
                        r.vagas,
                        r.candidatos,
                        r.relacao_cand_vaga,
                        r.modalidade,
                        r.nota_corte,
                        r.url_fonte,
                        r.slug_origem,
                    )
                    for r in registros
                ],
            )
        caminho_sql = str(destino_tmp).replace("'", "''")
        conn.execute(f"COPY notas_corte_tmp TO '{caminho_sql}' (FORMAT PARQUET, COMPRESSION ZSTD)")

    destino_tmp.replace(destino)
