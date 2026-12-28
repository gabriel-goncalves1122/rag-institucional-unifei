from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from ia.mcp_ferramentas_estruturadas import (
    _RE_LISTA_CURSOS,
    _TERMOS_NOTAS_CORTE,
    _TERMOS_RANKING_NOTAS,
    _curso_para_trecho,
    _extrair_area_cursos,
    _extrair_filtros_nota_corte,
    _formatar_lista_cursos_para_trecho,
    _formatar_notas_corte_para_trecho,
    _formatar_ranking_para_trecho,
)
from indexacao.consulta_expansao import (
    contextualizar_consulta,
    decompor_consulta_composta,
    detectar_campi_na_consulta,
    expandir_consulta,
    filtrar_trechos_relevantes,
    houve_troca_de_assunto_semantica,
    selecionar_trechos_diversos,
    tem_anafora_explicita,
)
from indexacao.repositorio_duckdb import RepositorioOuroDuckDB, ResultadoBuscaOuro
from indexacao.reranker import reordenar_por_reranker


def resolver_contexto_conversa(
    pergunta: str,
    historico: list[dict[str, str]] | None,
    modelo_embedding: str,
    gerador_embedding: Callable[[str, str], list[float]],
) -> tuple[str, list[dict[str, str]] | None]:
    """Filtra histórico quando há troca de assunto, preservando anáforas explícitas."""
    limpa = pergunta.strip()
    if not historico:
        return limpa, None

    pergunta_ctx = contextualizar_consulta(limpa, historico)
    if pergunta_ctx == limpa and not tem_anafora_explicita(limpa):
        return limpa, None

    if not tem_anafora_explicita(limpa):
        ultimas_usuario = [
            m["content"].strip()
            for m in historico
            if m.get("role") == "user" and m.get("content", "").strip()
        ]
        if ultimas_usuario:
            emb_atual = gerador_embedding(limpa, modelo_embedding)
            emb_ant = gerador_embedding(ultimas_usuario[-1], modelo_embedding)
            if houve_troca_de_assunto_semantica(emb_atual, emb_ant, limiar=0.28):
                return limpa, None

    if pergunta_ctx == limpa and tem_anafora_explicita(limpa):
        ultimas_usuario = [
            m["content"].strip()
            for m in historico
            if m.get("role") == "user" and m.get("content", "").strip()
        ]
        if ultimas_usuario:
            pergunta_ctx = f"{ultimas_usuario[-1]} — {limpa}"

    return pergunta_ctx, historico[-4:]


def buscar_trechos_diversos(
    pergunta: str,
    *,
    caminho_banco: object,
    dimensao_embedding: int,
    modelo_embedding: str,
    reranker_ativo: bool,
    gerador_embedding: Callable[[str, str], list[float]],
    contexto: str | None = None,
    historico: list[dict[str, str]] | None = None,
) -> list[ResultadoBuscaOuro]:
    """Orquestra roteamento SQL (cursos/notas de corte), busca híbrida, reranker e diversificação."""
    pergunta_ctx, _ = resolver_contexto_conversa(
        pergunta,
        historico,
        modelo_embedding=modelo_embedding,
        gerador_embedding=gerador_embedding,
    )
    pergunta_lower = pergunta_ctx.lower()
    campi_detectados = detectar_campi_na_consulta(pergunta_ctx)
    campus_filtro = campi_detectados[0] if len(campi_detectados) == 1 else None
    subconsultas = decompor_consulta_composta(pergunta_ctx, max_subconsultas=3)

    quer_nota_corte = any(t in pergunta_lower for t in _TERMOS_NOTAS_CORTE)
    quer_ranking = any(t in pergunta_lower for t in _TERMOS_RANKING_NOTAS)
    quer_lista_cursos = bool(_RE_LISTA_CURSOS.search(pergunta_ctx))
    ano_nota, mod_nota = (
        _extrair_filtros_nota_corte(pergunta_ctx) if (quer_nota_corte or quer_ranking) else (None, None)
    )
    trechos_extras: list[ResultadoBuscaOuro] = []
    candidatos_por_id: dict[str, ResultadoBuscaOuro] = {}

    with RepositorioOuroDuckDB(caminho_banco, dimensao=dimensao_embedding, read_only=True) as repo:
        cursos_match = repo.buscar_cursos_por_texto(
            pergunta_ctx,
            campus=campus_filtro,
            incluir_cops=(quer_nota_corte or quer_ranking),
        )
        curso_outro_campus = False
        if not cursos_match and campus_filtro:
            cursos_match = repo.buscar_cursos_por_texto(
                pergunta_ctx,
                campus=None,
                incluir_cops=(quer_nota_corte or quer_ranking),
            )
            curso_outro_campus = bool(cursos_match)

        if quer_nota_corte and cursos_match:
            campi_notas: list[str | None] = (
                list(campi_detectados) if len(campi_detectados) > 1 else [campus_filtro or cursos_match[0].campus]
            )
            for curso_m in cursos_match[:2]:
                for camp in campi_notas:
                    notas = repo.consultar_notas_corte(
                        curso_m.nome,
                        ano=ano_nota,
                        modalidade=mod_nota,
                        campus=camp,
                        limite=15,
                    )
                    if notas:
                        trechos_extras.append(_formatar_notas_corte_para_trecho(notas, f"{curso_m.nome} ({camp})"))
        elif quer_ranking and not cursos_match:
            ordenar_por = "concorrencia" if "concorrid" in pergunta_lower else "nota_corte"
            ordem_desc = not any(k in pergunta_lower for k in ("menor", "menores", "menos"))
            ranking = repo.consultar_ranking_notas_corte(
                ano=ano_nota,
                campus=campus_filtro,
                modalidade=mod_nota or "AC",
                ordenar_por=ordenar_por,
                ordem_desc=ordem_desc,
                limite=8,
            )
            if ranking:
                trechos_extras.append(
                    _formatar_ranking_para_trecho(ranking, "Ranking de Notas de Corte e Concorrência")
                )

        if quer_lista_cursos and not cursos_match:
            area = _extrair_area_cursos(pergunta_ctx)
            lista = repo.listar_cursos(campus=campus_filtro, area_ou_unidade=area)
            if lista:
                trechos_extras.append(_formatar_lista_cursos_para_trecho(lista, campus_filtro))

        top_k_sub = (10 if reranker_ativo else 5) if len(subconsultas) == 1 else (6 if reranker_ativo else 4)
        for sub in subconsultas:
            consulta_exp = expandir_consulta(sub)
            emb = gerador_embedding(consulta_exp, modelo_embedding)
            for item in repo.buscar_hibrido(consulta_exp, emb, top_k=top_k_sub, contexto=contexto, campus=campus_filtro):
                existente = candidatos_por_id.get(item.chunk_id)
                if existente is None or item.score > existente.score:
                    candidatos_por_id[item.chunk_id] = item

    candidatos_ordenados = sorted(candidatos_por_id.values(), key=lambda c: c.score, reverse=True)
    if reranker_ativo and candidatos_ordenados:
        candidatos_ordenados = reordenar_por_reranker(
            pergunta_ctx,
            candidatos_ordenados[:12],
            top_k=8,
        )
    candidatos_relevantes = filtrar_trechos_relevantes(candidatos_ordenados, minimo=1, pergunta=pergunta_ctx)
    trechos_cursos = [_curso_para_trecho(c) for c in cursos_match if not c.slug.startswith("cops-")]
    if curso_outro_campus:
        trechos_cursos = [
            replace(t, titulo=f"{t.titulo} [Disponível apenas em outro campus: {t.campus}]")
            for t in trechos_cursos
        ]
    limite_rag = 1 if (quer_lista_cursos and trechos_extras) else (4 if len(subconsultas) > 1 else 3)
    trechos_rag = selecionar_trechos_diversos(candidatos_relevantes, limite=limite_rag)
    limite_total = 5 if len(subconsultas) > 1 else 4
    return [*trechos_extras, *trechos_cursos, *trechos_rag][:limite_total]
