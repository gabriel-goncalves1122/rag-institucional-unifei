from processamento.limpeza_documentos import (
    eh_conteudo_valido,
    limpar_texto_documento,
    segmentar_por_estrutura_normativa,
)


def test_limpar_texto_documento_remove_rodape_institucional_e_sipac() -> None:
    bruto = (
        "12/05/2026, 10:15\n"
        "https://sipac.unifei.edu.br/public/documento\n"
        "Art. 1º A curricularização da extensão corresponde a no mínimo 10% da carga horária.\n"
        "Av. BPS, 1303 - Pinheirinho - Itajubá - MG\n"
        "CEP 37500-903 - Caixa Postal 50\n"
        "Tel.: (35) 3629-1100\n"
    )
    limpo = limpar_texto_documento(bruto)
    assert "10% da carga horária" in limpo
    assert "Av. BPS, 1303" not in limpo
    assert "sipac.unifei.edu.br" not in limpo
    assert "CEP 37500-903" not in limpo
    assert "(35) 3629-1100" not in limpo


def test_eh_conteudo_valido_filtra_formularios_e_curtos() -> None:
    assert eh_conteudo_valido("Curto demais") is False
    assert eh_conteudo_valido("Nome: ________ CPF: ________ Matrícula: ________ Assinatura: ________ " * 2) is False
    assert (
        eh_conteudo_valido(
            "A solicitação de regime de exercícios domiciliares deve ser feita via SIGAA com atestado médico."
        )
        is True
    )


def test_segmentar_por_estrutura_normativa_preserva_artigos() -> None:
    texto = (
        "CAPÍTULO I\n"
        "Das Disposições Gerais\n"
        + "Art. 1º " + ("Texto normativo detalhado sobre o estágio obrigatório na UNIFEI. " * 10)
        + "\nArt. 2º " + ("O termo de compromisso deve ser assinado antes do início das atividades. " * 10)
    )
    chunks = segmentar_por_estrutura_normativa(texto, max_chars=450, secao_inicial="Norma")
    assert len(chunks) >= 2
    assert any("Art. 1º" in c[1] for c in chunks)
    assert any("Art. 2º" in c[1] for c in chunks)


def test_processar_documentos_para_prata_e_cache_incremental(tmp_path) -> None:
    import json
    from processamento.prata_documentos import processar_documentos_para_prata

    bronze = tmp_path / "bronze"
    prata = tmp_path / "prata"
    bronze.mkdir()

    doc_html = bronze / "documentos_doc__norma-teste.html"
    doc_html.write_text(
        "<html><body><main><h1>Norma de Teste</h1>"
        "<p>Art. 1º Esta norma regulamenta o programa acadêmico de graduação da UNIFEI em todos os campi.</p>"
        "</main></body></html>",
        encoding="utf-8",
    )
    prov = bronze / "documentos_arquivos__proveniencia.json"
    prov.write_text(
        json.dumps(
            [
                {
                    "contexto": "documentos_arquivos",
                    "slug": "norma-teste",
                    "url": "https://prg.unifei.edu.br/documentos/norma-teste/",
                    "status_code": 200,
                    "sha256": "b" * 64,
                    "coletado_em_utc": "2026-01-01T00:00:00Z",
                    "caminho_html": doc_html.as_posix(),
                }
            ]
        ),
        encoding="utf-8",
    )

    chunks_1 = processar_documentos_para_prata(bronze, prata)
    assert len(chunks_1) == 1
    assert (prata / ".manifesto_documentos.json").exists()

    chunks_2 = processar_documentos_para_prata(bronze, prata)
    assert len(chunks_2) == 1
    assert chunks_2[0].hash_conteudo == chunks_1[0].hash_conteudo
