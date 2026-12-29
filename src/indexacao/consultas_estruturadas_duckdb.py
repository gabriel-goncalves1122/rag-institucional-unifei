from __future__ import annotations

import duckdb

from indexacao.construtor_esquema_duckdb import tabela_existe
from indexacao.consultas_cursos_duckdb import (  # noqa: F401
    consultar_cursos_estruturados,
    consultar_cursos_por_texto,
    consultar_documentos_por_tema,
    listar_cursos_por_filtro,
)
from indexacao.modelos_ouro import NotaCorteConsulta, chave_curso_canonica


def _rows_para_notas_corte(rows: list[tuple[object, ...]]) -> list[NotaCorteConsulta]:
    return [
        NotaCorteConsulta(
            ano=int(r[0]),
            processo=str(r[1]),
            campus=str(r[2]),
            curso=str(r[3]),
            modalidade=str(r[4]),
            descricao_modalidade=str(r[5]),
            vagas=int(r[6]) if r[6] is not None else None,
            candidatos=int(r[7]) if r[7] is not None else None,
            relacao_cand_vaga=float(r[8]) if r[8] is not None else None,
            nota_corte=float(r[9]),
        )
        for r in rows
    ]


def executar_consulta_notas_corte(
    conn: duckdb.DuckDBPyConnection,
    curso: str,
    *,
    ano: int | None = None,
    processo: str | None = None,
    modalidade: str | None = None,
    campus: str | None = None,
    limite: int = 30,
) -> list[NotaCorteConsulta]:
    """Consulta métricas exatas de notas de corte e concorrência na Constelação."""
    if not tabela_existe(conn, "fato_notas_corte"):
        return []

    termo = f"%{chave_curso_canonica(curso)}%"
    condicoes = ["c.nome_normalizado LIKE ?"]
    params: list[object] = [termo]

    if ano is not None:
        condicoes.append("f.ano = ?")
        params.append(ano)
    if processo:
        condicoes.append("lower(f.processo_id) = ?")
        params.append(processo.strip().lower())
    if modalidade:
        condicoes.append("upper(f.modalidade_id) = ?")
        params.append(modalidade.strip().upper())
    if campus:
        condicoes.append("lower(f.campus_id) = ?")
        params.append(campus.strip().lower())

    sql = f"""
    SELECT
        f.ano, f.processo_id, f.campus_id, c.nome,
        f.modalidade_id, m.descricao, f.vagas, f.candidatos,
        f.relacao_cand_vaga, f.nota_corte
    FROM fato_notas_corte f
    JOIN dim_cursos c ON c.curso_id = f.curso_id
    JOIN dim_modalidades_cota m ON m.modalidade_id = f.modalidade_id
    WHERE {' AND '.join(condicoes)}
    ORDER BY f.ano DESC, c.nome, f.campus_id,
             CASE WHEN f.modalidade_id = 'AC' THEN 0 ELSE 1 END,
             f.modalidade_id
    LIMIT ?
    """
    params.append(limite)
    return _rows_para_notas_corte(conn.execute(sql, params).fetchall())


def consultar_ranking_notas_corte(
    conn: duckdb.DuckDBPyConnection,
    *,
    ano: int | None = None,
    campus: str | None = None,
    modalidade: str = "AC",
    ordenar_por: str = "nota_corte",
    ordem_desc: bool = True,
    nota_maxima: float | None = None,
    limite: int = 10,
) -> list[NotaCorteConsulta]:
    """Consulta comparativa (ranking de maior/menor nota de corte ou concorrência) na Constelação."""
    if not tabela_existe(conn, "fato_notas_corte"):
        return []

    ano_alvo = ano or conn.execute("SELECT MAX(ano) FROM fato_notas_corte").fetchone()[0]
    if ano_alvo is None:
        return []

    condicoes = ["f.ano = ?", "upper(f.modalidade_id) = ?"]
    params: list[object] = [int(ano_alvo), modalidade.strip().upper()]

    if campus:
        condicoes.append("lower(f.campus_id) = ?")
        params.append(campus.strip().lower())
    if nota_maxima is not None:
        condicoes.append("f.nota_corte <= ?")
        params.append(float(nota_maxima))

    coluna_ordem = "f.relacao_cand_vaga" if ordenar_por == "concorrencia" else "f.nota_corte"
    direcao = "DESC" if ordem_desc else "ASC"

    sql = f"""
    SELECT
        f.ano, f.processo_id, f.campus_id, c.nome,
        f.modalidade_id, m.descricao, f.vagas, f.candidatos,
        f.relacao_cand_vaga, f.nota_corte
    FROM fato_notas_corte f
    JOIN dim_cursos c ON c.curso_id = f.curso_id
    JOIN dim_modalidades_cota m ON m.modalidade_id = f.modalidade_id
    WHERE {' AND '.join(condicoes)} AND {coluna_ordem} IS NOT NULL
    ORDER BY {coluna_ordem} {direcao}, c.nome
    LIMIT ?
    """
    params.append(limite)
    return _rows_para_notas_corte(conn.execute(sql, params).fetchall())
