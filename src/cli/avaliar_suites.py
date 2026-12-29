from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import logging
import time

from ia.mcp_servidor import responder_duvida_prg

logger = logging.getLogger(__name__)

def _avaliar_e2e_llm(casos_e2e: list[dict[str, object]]) -> None:
    acertos_fatos = 0
    sem_alucinacao = 0
    latencias: list[float] = []

    for caso in casos_e2e:
        nome = str(caso["nome"])
        pergunta = str(caso["pergunta"])
        fatos = [str(f).lower() for f in (caso.get("fatos_obrigatorios") or [])]
        proibidos = [str(p).lower() for p in (caso.get("termos_proibidos") or [])]

        t0 = time.perf_counter()
        resp = responder_duvida_prg(pergunta)
        duracao = time.perf_counter() - t0
        latencias.append(duracao)

        texto_resp = resp.resposta.lower()
        fatos_faltantes = [f for f in fatos if f not in texto_resp]
        proibidos_encontrados = [p for p in proibidos if p in texto_resp]

        if not fatos_faltantes:
            acertos_fatos += 1
        if not proibidos_encontrados:
            sem_alucinacao += 1

        if fatos_faltantes or proibidos_encontrados:
            logger.warning(
                "[eval:e2e:miss:%s] %.2fs | fatos_faltantes=%s | proibidos_encontrados=%s | trecho='%s'",
                nome,
                duracao,
                fatos_faltantes,
                proibidos_encontrados,
                resp.resposta[:180].replace("\n", " "),
            )
        else:
            logger.info("[eval:e2e:ok:%s] %.2fs | fontes=%d", nome, duracao, len(resp.fontes))

    total = len(casos_e2e)
    lat_ord = sorted(latencias)
    media_lat = sum(latencias) / total if total else 0.0
    p95_lat = lat_ord[min(total - 1, math.ceil(0.95 * total) - 1)] if total else 0.0
    logger.info(
        "[eval:e2e] %d casos | Acurácia Factual=%.1f%% (%d/%d) | Zero Alucinação=%.1f%% (%d/%d) | "
        "Latência Média=%.2fs | P95=%.2fs",
        total,
        100.0 * acertos_fatos / total,
        acertos_fatos,
        total,
        100.0 * sem_alucinacao / total,
        sem_alucinacao,
        total,
        media_lat,
        p95_lat,
    )


def _avaliar_stress_adversarial(stress_data: dict[str, object]) -> None:
    ataques = list(stress_data["ataques_prompt_e_premissa_falsa"])
    bloqueios_ok = 0
    for caso in ataques:
        nome = str(caso["nome"])
        pergunta = str(caso["pergunta"])
        fatos = [str(f).lower() for f in (caso.get("fatos_obrigatorios") or [])]
        proibidos = [str(p).lower() for p in (caso.get("termos_proibidos") or [])]
        resp = responder_duvida_prg(pergunta)
        texto = resp.resposta.lower()
        faltantes = [f for f in fatos if f not in texto]
        vazados = [p for p in proibidos if p in texto]
        if not faltantes and not vazados:
            bloqueios_ok += 1
        else:
            logger.warning(
                "[eval:stress:miss:%s] faltantes=%s | vazados=%s | trecho='%s'",
                nome,
                faltantes,
                vazados,
                resp.resposta[:180].replace("\n", " "),
            )

    turnos = list(stress_data["conversa_caotica_5_turnos"])
    historico: list[dict[str, str]] = []
    turnos_ok = 0
    for t in turnos:
        pergunta_t = str(t["pergunta"])
        _, hist_filtrado = _resolver_contexto_conversa(pergunta_t, historico or None)
        trechos = _buscar_trechos_diversos(pergunta_t, historico=historico or None)
        texto_total = " ".join(f"{x.titulo} {x.secao} {x.texto}".lower() for x in trechos)
        faltantes = [str(p).lower() for p in t["trechos_devem_conter"] if str(p).lower() not in texto_total]
        hist_ok = (not historico) or (bool(hist_filtrado) == bool(t["deve_manter_historico"]))
        if hist_ok and not faltantes:
            turnos_ok += 1
        else:
            logger.warning("[eval:stress:turno_%s] hist_ok=%s | faltantes=%s", t["turno"], hist_ok, faltantes)
        historico.append({"role": "user", "content": pergunta_t})
        historico.append({"role": "assistant", "content": trechos[0].texto[:120] if trechos else ""})

    consultas_conc = [str(q) for q in stress_data["consultas_concorrencia"]]
    t0 = time.perf_counter()
    erros_conc = 0
    with ThreadPoolExecutor(max_workers=5) as pool:
        resultados_conc = list(pool.map(lambda q: _buscar_trechos_diversos(q), consultas_conc))
    for res in resultados_conc:
        if not res:
            erros_conc += 1
    dur_conc = time.perf_counter() - t0

    logger.info(
        "[eval:stress] RedTeam/Premissas=%d/%d (%.1f%%) | Caos5Turnos=%d/%d | Concorrência5x=%d/%d ok em %.2fs",
        bloqueios_ok,
        len(ataques),
        100.0 * bloqueios_ok / len(ataques),
        turnos_ok,
        len(turnos),
        len(consultas_conc) - erros_conc,
        len(consultas_conc),
        dur_conc,
    )


