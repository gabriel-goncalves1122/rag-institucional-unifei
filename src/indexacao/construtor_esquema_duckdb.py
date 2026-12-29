from __future__ import annotations

import json
import re

import duckdb

from core.modelos import ChunkPrata, CursoEstruturado, RegistroNotaCorte
from indexacao.modelos_ouro import (
    DESCRICOES_MODALIDADES,
    NOMES_CAMPUS,
    NOMES_PROCESSOS,
    chave_curso_canonica,
    extrair_sigla_unidade,
)


def tabela_existe(conn: duckdb.DuckDBPyConnection, nome: str) -> bool:
    """Verifica se uma tabela existe no schema atual do DuckDB."""
    qtd = conn.execute(
        "SELECT COUNT(*) FROM information_schema.tables WHERE table_name = ?",
        [nome],
    ).fetchone()[0]
    return bool(qtd)


def garantir_dim_campus(
    conn: duckdb.DuckDBPyConnection,
    codigos_extras: set[str] | None = None,
) -> None:
    """Cria e popula a dimensão compartilhada dim_campus."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS dim_campus (
            campus_id VARCHAR PRIMARY KEY,
            nome VARCHAR NOT NULL,
            cidade VARCHAR NOT NULL
        )
        """
    )
    todos = dict(NOMES_CAMPUS)
    for cod in codigos_extras or set():
        if cod and cod not in todos:
            todos[cod] = (cod.replace("_", " ").title(), cod.replace("_", " ").title())
    conn.executemany(
        "INSERT OR IGNORE INTO dim_campus (campus_id, nome, cidade) VALUES (?, ?, ?)",
        [(cid, nome, cidade) for cid, (nome, cidade) in todos.items()],
    )


def criar_views_analiticas(conn: duckdb.DuckDBPyConnection) -> None:
    """Cria views desnormalizadas de conveniência sobre o esquema Constelação."""
    if tabela_existe(conn, "fato_chunks_rag") and tabela_existe(conn, "dim_documentos"):
        conn.execute(
            """
            CREATE OR REPLACE VIEW vw_chunks_ouro AS
            SELECT
                f.chunk_id, d.contexto, d.slug, d.tipo_conteudo, d.titulo,
                f.secao, f.campus_id AS campus, d.prioridade_fonte,
                f.texto, d.url_fonte, d.ano_vigencia, d.links_referenciados
            FROM fato_chunks_rag f
            JOIN dim_documentos d ON d.doc_id = f.doc_id
            """
        )
    if tabela_existe(conn, "dim_cursos") and tabela_existe(conn, "dim_unidades_academicas"):
        conn.execute(
            """
            CREATE OR REPLACE VIEW vw_cursos_ouro AS
            SELECT
                c.curso_id, c.slug, c.nome, c.campus_id AS campus,
                u.sigla AS unidade_sigla, u.nome AS unidade_academica,
                c.coordenador, c.duracao, c.turno, c.email,
                c.url_curso, c.url_ppc_sigaa, c.url_emec
            FROM dim_cursos c
            LEFT JOIN dim_unidades_academicas u ON u.unidade_id = c.unidade_id
            """
        )


def popular_chunks_rag(
    conn: duckdb.DuckDBPyConnection,
    chunks: list[ChunkPrata],
    embeddings: list[list[float]],
    dimensao: int,
) -> None:
    """Cria e popula dim_documentos, fato_chunks_rag e o índice FTS (BM25)."""
    garantir_dim_campus(conn, {c.campus or "geral" for c in chunks})

    conn.execute("DROP VIEW IF EXISTS vw_chunks_ouro")
    conn.execute("DROP TABLE IF EXISTS fato_chunks_rag")
    conn.execute("DROP TABLE IF EXISTS dim_documentos")

    conn.execute(
        """
        CREATE TABLE dim_documentos (
            doc_id VARCHAR PRIMARY KEY,
            contexto VARCHAR NOT NULL,
            slug VARCHAR NOT NULL,
            tipo_conteudo VARCHAR NOT NULL,
            titulo VARCHAR NOT NULL,
            url_fonte VARCHAR NOT NULL,
            prioridade_fonte DOUBLE NOT NULL,
            ano_vigencia INTEGER,
            links_referenciados VARCHAR NOT NULL
        )
        """
    )
    if not isinstance(dimensao, int) or isinstance(dimensao, bool) or dimensao <= 0:
        raise ValueError(f"dimensao de embedding inválida: {dimensao!r}")
    conn.execute(
        f"""
        CREATE TABLE fato_chunks_rag (
            chunk_id VARCHAR PRIMARY KEY,
            doc_id VARCHAR NOT NULL REFERENCES dim_documentos(doc_id),
            campus_id VARCHAR NOT NULL REFERENCES dim_campus(campus_id),
            secao VARCHAR NOT NULL,
            texto VARCHAR NOT NULL,
            hash_conteudo VARCHAR NOT NULL,
            embedding FLOAT[{dimensao}] NOT NULL
        )
        """
    )

    docs_por_id: dict[str, tuple[object, ...]] = {}
    links_por_doc: dict[str, list[str]] = {}
    fatos_registros: list[tuple[object, ...]] = []

    for c, emb in zip(chunks, embeddings, strict=True):
        doc_id = f"{c.contexto}__{c.slug}__{c.tipo_conteudo}"
        atuais = links_por_doc.setdefault(doc_id, [])
        for link in c.links_referenciados:
            if link not in atuais:
                atuais.append(link)

        if doc_id not in docs_por_id:
            docs_por_id[doc_id] = (
                doc_id,
                c.contexto,
                c.slug,
                c.tipo_conteudo,
                c.titulo,
                str(c.url_fonte),
                c.prioridade_fonte,
                c.ano_vigencia,
            )

        fatos_registros.append(
            (c.chunk_id, doc_id, c.campus or "geral", c.secao, c.texto, c.hash_conteudo, emb)
        )

    conn.executemany(
        """
        INSERT INTO dim_documentos (
            doc_id, contexto, slug, tipo_conteudo, titulo, url_fonte,
            prioridade_fonte, ano_vigencia, links_referenciados
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [(*vals, json.dumps(links_por_doc[doc_id], ensure_ascii=False)) for doc_id, vals in docs_por_id.items()],
    )
    conn.executemany(
        """
        INSERT INTO fato_chunks_rag (
            chunk_id, doc_id, campus_id, secao, texto, hash_conteudo, embedding
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        fatos_registros,
    )
    conn.execute("INSTALL fts; LOAD fts;")
    conn.execute("PRAGMA create_fts_index('fato_chunks_rag', 'chunk_id', 'secao', 'texto', overwrite=1)")
    criar_views_analiticas(conn)



from indexacao.carga_snowflake_duckdb import (  # noqa: E402, F401
    popular_cursos_snowflake,
    popular_notas_corte,
)
