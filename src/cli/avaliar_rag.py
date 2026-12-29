import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import math
import time

from core.config import (
    CAMINHO_BANCO_OURO,
    DIMENSAO_EMBEDDING,
    MODELO_EMBEDDING,
    RAIZ_PROJETO,
    RERANKER_ATIVO,
)
from core.logging_config import configurar_logging
from ia.mcp_servidor import (
    _buscar_trechos_diversos,
    _resolver_contexto_conversa,
    responder_duvida_prg,
)
from indexacao.consulta_expansao import detectar_campus_na_consulta, expandir_consulta
from indexacao.embedder import gerar_embedding_consulta
from indexacao.repositorio_duckdb import RepositorioOuroDuckDB
from indexacao.reranker import reordenar_por_reranker

logger = logging.getLogger(__name__)

_CASOS_CONSTELACAO_SQL: tuple[tuple[str, str, str], ...] = (
    (
        "Qual foi a nota de corte de Ciência da Computação no SISU 2026 em Itajubá?",
        "fato_notas_corte",
        "782.33",
    ),
    (
        "Quais cursos existem no campus de Pouso Alegre?",
        "lista_cursos",
        "Engenharia de Software",
    ),
    (
        "Quais são os cursos mais concorridos da UNIFEI em 2026?",
        "fato_notas_corte",
        "cand/vaga",
    ),
    (
        "Qual foi a nota de corte de Física Bacharelado em 2024 na cota LB_EP?",
        "fato_notas_corte",
        "LB_EP=",
    ),
)


def _avaliar_retrieval_hibrido(casos: list[dict[str, object]]) -> None:
    inicio = time.perf_counter()
    acertos_top1 = 0
    acertos_top3 = 0
    acertos_top5 = 0
    soma_rr = 0.0
    total_ctx = 0
    acertos_ctx = 0
    por_categoria: dict[str, dict[str, float]] = defaultdict(
        lambda: {"total": 0, "top1": 0, "top3": 0, "top5": 0, "rr": 0.0, "ctx_total": 0, "ctx_ok": 0}
    )
    falhas_url: list[tuple[str, str, list[str], list[str]]] = []
    falhas_ctx: list[tuple[str, str, list[str]]] = []

    with RepositorioOuroDuckDB(CAMINHO_BANCO_OURO, dimensao=DIMENSAO_EMBEDDING, read_only=True) as repo:
        for caso in casos:
            pergunta = str(caso["pergunta"])
            categoria = str(caso.get("categoria", "geral"))
            urls_aceitas = [str(u) for u in (caso.get("urls_aceitas") or [caso["url_esperada"]])]
            palavras_esperadas = [str(p).lower() for p in (caso.get("palavras_esperadas") or [])]

            consulta_expandida = expandir_consulta(pergunta)
            campus = detectar_campus_na_consulta(pergunta)
            emb = gerar_embedding_consulta(consulta_expandida, MODELO_EMBEDDING)
            top_k_busca = 12 if RERANKER_ATIVO else 5
            candidatos = repo.buscar_hibrido(consulta_expandida, emb, top_k=top_k_busca, campus=campus)
            resultados = (
                reordenar_por_reranker(pergunta, candidatos, top_k=5)
                if RERANKER_ATIVO
                else candidatos[:5]
            )
            urls = [r.url_fonte for r in resultados]

            rank = next((i + 1 for i, u in enumerate(urls) if any(esp in u for esp in urls_aceitas)), None)
            stats = por_categoria[categoria]
            stats["total"] += 1

            if rank is not None:
                rr = 1.0 / rank
                soma_rr += rr
                stats["rr"] += rr
                if rank == 1:
                    acertos_top1 += 1
                    stats["top1"] += 1
                if rank <= 3:
                    acertos_top3 += 1
                    stats["top3"] += 1
                if rank <= 5:
                    acertos_top5 += 1
                    stats["top5"] += 1
            else:
                falhas_url.append((categoria, pergunta, urls_aceitas, urls[:3]))

            if palavras_esperadas:
                total_ctx += 1
                stats["ctx_total"] += 1
                texto_top5 = " ".join(f"{r.titulo} {r.secao} {r.texto}".lower() for r in resultados)
                faltantes = [p for p in palavras_esperadas if p not in texto_top5]
                if not faltantes:
                    acertos_ctx += 1
                    stats["ctx_ok"] += 1
                else:
                    falhas_ctx.append((categoria, pergunta, faltantes))

    total = len(casos)
    ctx_pct = (100.0 * acertos_ctx / total_ctx) if total_ctx else 0.0
    logger.info(
        "[eval:rag] %d perguntas | Hit@1=%.1f%% (%d/%d) | Hit@3=%.1f%% (%d/%d) | Hit@5=%.1f%% (%d/%d) | "
        "MRR=%.3f | ContextRecall@5=%.1f%% (%d/%d) | %.2fs",
        total,
        100.0 * acertos_top1 / total,
        acertos_top1,
        total,
        100.0 * acertos_top3 / total,
        acertos_top3,
        total,
        100.0 * acertos_top5 / total,
        acertos_top5,
        total,
        soma_rr / total,
        ctx_pct,
        acertos_ctx,
        total_ctx,
        time.perf_counter() - inicio,
    )
    for cat, st in sorted(por_categoria.items()):
        n = int(st["total"])
        ctx_n = int(st["ctx_total"])
        ctx_str = f"{100.0 * st['ctx_ok'] / ctx_n:5.1f}%" if ctx_n else "  n/a "
        logger.info(
            "  [eval:%-13s] n=%2d | Hit@1=%5.1f%% | Hit@3=%5.1f%% | Hit@5=%5.1f%% | MRR=%.3f | Ctx@5=%s",
            cat,
            n,
            100.0 * st["top1"] / n,
            100.0 * st["top3"] / n,
            100.0 * st["top5"] / n,
            st["rr"] / n,
            ctx_str,
        )
    for cat, pergunta, esperadas, obtidas in falhas_url:
        logger.warning("[eval:miss:url:%s] '%s' | esperada=%s | top3=%s", cat, pergunta, esperadas, obtidas)
    for cat, pergunta, faltantes in falhas_ctx:
        logger.warning("[eval:miss:ctx:%s] '%s' | palavras_faltantes=%s", cat, pergunta, faltantes)


def _avaliar_roteamento_sql_constelacao() -> None:
    acertos = 0
    for pergunta, tipo_esperado, texto_esperado in _CASOS_CONSTELACAO_SQL:
        trechos = _buscar_trechos_diversos(pergunta)
        encontrou = any(
            t.tipo_conteudo == tipo_esperado and texto_esperado in t.texto
            for t in trechos
        )
        if encontrou:
            acertos += 1
        else:
            logger.warning(
                "[eval:sql:miss] '%s' | esperado=(%s, %s) | obtidos=%s",
                pergunta,
                tipo_esperado,
                texto_esperado,
                [(t.tipo_conteudo, t.texto[:80]) for t in trechos],
            )
    total = len(_CASOS_CONSTELACAO_SQL)
    logger.info("[eval:sql] Constelação & Roteamento MCP: %d/%d (%.1f%%)", acertos, total, 100.0 * acertos / total)


def _avaliar_multi_turno(cenarios: list[dict[str, object]]) -> None:
    acertos = 0
    for cenario in cenarios:
        nome = str(cenario["nome"])
        historico = cenario.get("historico")
        pergunta = str(cenario["pergunta"])
        deve_manter = bool(cenario["deve_manter_historico"])
        tipo_esperado = str(cenario["tipo_esperado"])
        trechos_esperados = [str(p).lower() for p in (cenario.get("trechos_devem_conter") or [])]

        historico_ok = True
        if isinstance(historico, list) and historico:
            _, hist_filtrado = _resolver_contexto_conversa(pergunta, historico)
            historico_ok = bool(hist_filtrado) == deve_manter

        trechos = _buscar_trechos_diversos(pergunta, historico=historico if isinstance(historico, list) else None)
        tipo_ok = any(t.tipo_conteudo == tipo_esperado for t in trechos)
        texto_total = " ".join(f"{t.titulo} {t.secao} {t.texto}".lower() for t in trechos)
        faltantes = [p for p in trechos_esperados if p not in texto_total]

        if historico_ok and tipo_ok and not faltantes:
            acertos += 1
        else:
            logger.warning(
                "[eval:multi:miss:%s] historico_ok=%s (esperado manter=%s) | tipo_ok=%s (esperado=%s, obtidos=%s) | faltantes=%s",
                nome,
                historico_ok,
                deve_manter,
                tipo_ok,
                tipo_esperado,
                [t.tipo_conteudo for t in trechos],
                faltantes,
            )
    total = len(cenarios)
    logger.info("[eval:multi] Multi-turno & SQL: %d/%d (%.1f%%)", acertos, total, 100.0 * acertos / total)



from cli.avaliar_suites import _avaliar_e2e_llm, _avaliar_stress_adversarial  # noqa: E402, F401

def executar(rodar_e2e: bool = False, rodar_stress: bool = False, apenas_stress: bool = False) -> None:
    """Executa avaliação em 4 camadas: Retrieval, Multi-turno/SQL, E2E LLM (--e2e) e Stress/RedTeam (--stress)."""
    configurar_logging()
    pasta_evals = RAIZ_PROJETO / "tests" / "evals"

    if not apenas_stress:
        casos_base = json.loads((pasta_evals / "golden_dataset.json").read_text(encoding="utf-8"))
        casos_avancados = json.loads((pasta_evals / "casos_coloquiais_e_avancados.json").read_text(encoding="utf-8"))
        multi_e2e = json.loads((pasta_evals / "multi_turno_e2e.json").read_text(encoding="utf-8"))

        _avaliar_retrieval_hibrido([*casos_base, *casos_avancados])
        _avaliar_roteamento_sql_constelacao()
        _avaliar_multi_turno(multi_e2e["cenarios_multi_turno"])
        if rodar_e2e:
            _avaliar_e2e_llm(multi_e2e["casos_e2e_llm"])

    if rodar_stress or apenas_stress:
        stress_data = json.loads((pasta_evals / "stress_adversarial.json").read_text(encoding="utf-8"))
        _avaliar_stress_adversarial(stress_data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Benchmark em 4 camadas do RAG PRG-UNIFEI")
    parser.add_argument("--e2e", action="store_true", help="Executa também a Camada 3 End-to-End no LLM (Ollama)")
    parser.add_argument("--stress", action="store_true", help="Executa também a Camada 4 Stress & Red-Teaming")
    parser.add_argument("--only-stress", action="store_true", help="Executa apenas a Camada 4 Stress & Red-Teaming")
    args = parser.parse_args()
    executar(rodar_e2e=args.e2e, rodar_stress=args.stress, apenas_stress=args.only_stress)
