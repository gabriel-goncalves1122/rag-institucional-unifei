from __future__ import annotations

import json

import duckdb

from core.modelos import CursoEstruturado
from indexacao.construtor_esquema_duckdb import tabela_existe
from indexacao.modelos_ouro import chave_curso_canonica


def _row_para_curso(r: tuple[object, ...]) -> CursoEstruturado:
    return CursoEstruturado(
        slug=str(r[0]),
        nome=str(r[1]),
        campus=str(r[2]),
        unidade_academica=str(r[3] or ""),
        coordenador=str(r[4]),
        duracao=str(r[5]),
        turno=str(r[6]),
        email=str(r[7]),
        url_curso=str(r[8]),
        url_ppc_sigaa=str(r[9]),
        url_emec=str(r[10]),
    )


def consultar_cursos_estruturados(
    conn: duckdb.DuckDBPyConnection,
    nome_ou_termo: str,
    campus: str | None = None,
) -> list[CursoEstruturado]:
    """Consulta cursos estruturados em dim_cursos + dim_unidades_academicas."""
    if not tabela_existe(conn, "dim_cursos"):
        return []
    termo = f"%{chave_curso_canonica(nome_ou_termo)}%"
    sql = """
    SELECT c.slug, c.nome, c.campus_id, COALESCE(u.nome, ''), c.coordenador,
           c.duracao, c.turno, c.email, c.url_curso, c.url_ppc_sigaa, c.url_emec
    FROM dim_cursos c
    LEFT JOIN dim_unidades_academicas u ON u.unidade_id = c.unidade_id
    WHERE c.nome_normalizado LIKE ?
      AND c.slug NOT LIKE 'cops-%'
    """
    params: list[object] = [termo]
    if campus:
        sql += " AND lower(c.campus_id) = ?"
        params.append(campus.strip().lower())
    sql += " ORDER BY c.nome, c.campus_id"
    return [_row_para_curso(r) for r in conn.execute(sql, params).fetchall()]


def listar_cursos_por_filtro(
    conn: duckdb.DuckDBPyConnection,
    *,
    campus: str | None = None,
    area_ou_unidade: str | None = None,
    turno: str | None = None,
) -> list[CursoEstruturado]:
    """Lista cursos de graduação filtrados por campus, área/unidade acadêmica ou turno."""
    if not tabela_existe(conn, "dim_cursos"):
        return []
    sql = """
    SELECT c.slug, c.nome, c.campus_id, COALESCE(u.nome, ''), c.coordenador,
           c.duracao, c.turno, c.email, c.url_curso, c.url_ppc_sigaa, c.url_emec
    FROM dim_cursos c
    LEFT JOIN dim_unidades_academicas u ON u.unidade_id = c.unidade_id
    WHERE c.slug NOT LIKE 'cops-%'
    """
    params: list[object] = []
    if campus:
        sql += " AND lower(c.campus_id) = ?"
        params.append(campus.strip().lower())
    if area_ou_unidade:
        area_canon = chave_curso_canonica(area_ou_unidade)
        if area_canon == "computacao":
            padrao_area = r"(computacao|software|sistemas de informacao|inteligencia artificial|ciberseguranca)"
            sql += " AND regexp_matches(c.nome_normalizado, ?)"
            params.append(padrao_area)
        else:
            termo = f"%{area_canon}%"
            sql += " AND (c.nome_normalizado LIKE ? OR lower(COALESCE(u.sigla, '')) LIKE ? OR lower(COALESCE(u.nome, '')) LIKE ?)"
            params.extend([termo, f"%{area_ou_unidade.strip().lower()}%", f"%{area_ou_unidade.strip().lower()}%"])
    if turno:
        sql += " AND lower(c.turno) LIKE ?"
        params.append(f"%{turno.strip().lower()}%")
    sql += """
    ORDER BY
        CASE c.campus_id
            WHEN 'itajuba' THEN 1
            WHEN 'itabira' THEN 2
            WHEN 'pouso_alegre' THEN 3
            WHEN 'ead' THEN 4
            WHEN 'semipresencial' THEN 5
            ELSE 6
        END,
        c.nome
    """
    return [_row_para_curso(r) for r in conn.execute(sql, params).fetchall()]


def consultar_cursos_por_texto(
    conn: duckdb.DuckDBPyConnection,
    consulta: str,
    campus: str | None = None,
    *,
    incluir_cops: bool = False,
) -> list[CursoEstruturado]:
    """Encontra cursos cujo nome aparece na consulta do usuário."""
    if not tabela_existe(conn, "dim_cursos"):
        return []
    norm_consulta = chave_curso_canonica(consulta)
    sql = """
    SELECT c.slug, c.nome, c.campus_id, COALESCE(u.nome, ''), c.coordenador,
           c.duracao, c.turno, c.email, c.url_curso, c.url_ppc_sigaa, c.url_emec,
           c.nome_normalizado
    FROM dim_cursos c
    LEFT JOIN dim_unidades_academicas u ON u.unidade_id = c.unidade_id
    WHERE 1=1
    """
    params: list[object] = []
    if not incluir_cops:
        sql += " AND c.slug NOT LIKE 'cops-%'"
    if campus:
        sql += " AND lower(c.campus_id) = ?"
        params.append(campus.strip().lower())

    encontrados: list[CursoEstruturado] = []
    vistos: set[tuple[str, str]] = set()
    for r in conn.execute(sql, params).fetchall():
        chave_norm = str(r[11])
        if chave_norm and chave_norm in norm_consulta and (chave_norm, str(r[2])) not in vistos:
            vistos.add((chave_norm, str(r[2])))
            encontrados.append(_row_para_curso(r))
    return encontrados[:3]


def consultar_documentos_por_tema(
    conn: duckdb.DuckDBPyConnection,
    termo: str,
    *,
    contexto: str | None = None,
    ano: int | None = None,
    limite: int = 8,
) -> list[dict[str, object]]:
    """Lista documentos oficiais e links referenciados em dim_documentos por tema/ano."""
    if not tabela_existe(conn, "dim_documentos"):
        return []

    condicoes = ["lower(titulo || ' ' || slug) LIKE ?"]
    params: list[object] = [f"%{termo.strip().lower()}%"]
    if contexto:
        condicoes.append("contexto = ?")
        params.append(contexto)
    if ano is not None:
        condicoes.append("ano_vigencia = ?")
        params.append(ano)

    sql = f"""
    SELECT doc_id, contexto, titulo, url_fonte, ano_vigencia, links_referenciados
    FROM dim_documentos
    WHERE {' AND '.join(condicoes)}
    ORDER BY COALESCE(ano_vigencia, 0) DESC, prioridade_fonte DESC, titulo
    LIMIT ?
    """
    params.append(limite)
    rows = conn.execute(sql, params).fetchall()
    return [
        {
            "doc_id": r[0],
            "contexto": r[1],
            "titulo": r[2],
            "url_fonte": r[3],
            "ano_vigencia": r[4],
            "links_referenciados": json.loads(r[5]) if r[5] else [],
        }
        for r in rows
    ]
