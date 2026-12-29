# Assistente Virtual PRG / UNIFEI (RAG + FastMCP)

Chatbot baseado em **RAG (*Retrieval-Augmented Generation*)** para auxiliar **alunos ingressantes** e **futuros alunos** da Universidade Federal de Itajubá (UNIFEI) com dúvidas sobre processos seletivos (SISU, Vestibular, Seriado, Transferências), matrícula digital, SIGAA, normas acadêmicas, notas de corte, estágios e cursos de graduação.

---

## Arquitetura (Medalhão + FCIS + Serving IA)

```text
Portal PRG/UNIFEI ──▶ [Bronze] data/bronze/ (HTMLs + PDFs + proveniência SHA-256)
                         │
                         ▼
                      [Prata]  data/prata/  (JSONLs limpos + OCR + cursos + notas_corte.parquet)
                         │
                         ▼
                      [Ouro]   data/ouro/   (DuckDB híbrido: Vetorial + BM25 + constelação Snowflake)
                         │
                         ▼
                 [Serving IA]  FastMCP (read_only=True) + Reranker ONNX + Ollama (qwen2.5:3b*) + Widget/Streamlit
```

*\*Padrão configurável via `OLLAMA_MODEL` no `.env`.*

### Estrutura do Projeto

- `AGENTS.md`: regras essenciais não-óbvias para agentes de IA e manutenção do repositório.
- `src/core/`: configuração ancorada ([config.py](src/core/config.py)), logging estruturado (`logs/pipeline.log`) e contratos Pydantic ([modelos.py](src/core/modelos.py)).
- `src/ingestao/`: extratores assíncronos por contexto (`faqs`, `cursos`, `documentos`, `cops`, `servicos`, `tutoriais`, `institucional`) com idempotência por `sha256` e módulos separados para descoberta/download de documentos.
- `src/processamento/`: limpeza pura e segmentação de HTML/Elementor, PDFs/DOCX (`pymupdf`/`python-docx`), OCR (`RapidOCR`), extração de notas de corte (Parquet) e cache incremental na Prata.
- `src/indexacao/`: embeddings locais (`fastembed`), reranker cross-encoder (`BAAI/bge-reranker-v2-m3-int8`), esquema constelação Snowflake no DuckDB (`dim_*`, `fato_chunks_rag`, `fato_notas_corte` e views `vw_*`), busca híbrida (`array_cosine_similarity` + FTS/BM25 via RRF) e expansão/sinônimos de consultas.
- `src/ia/`: servidor `FastMCP` (`buscar_base_prg`, `responder_duvida_prg`, `consultar_curso`, `consultar_notas_corte`, `listar_cursos_unifei`, `consultar_ranking_notas_corte`, `indicar_setor_atendimento`), rotas HTTP (`/health`, `/widget.js`, `/widget/demo`, `/chat/stream`) com rate limit por IP, fila de concorrência para GPU, guarda anti-vazamento de *system prompt* e cliente Ollama.
- `src/ui/`: interface Streamlit e **Web Component Shadow DOM** embutível (`src/ui/widget/`: `widget.js`, `widget-styles.css`, `widget-markdown.js`, `demo.html`).
- `src/cli/`: orquestrador único ([pipeline.py](src/cli/pipeline.py)) e benchmark em 4 camadas ([avaliar_rag.py](src/cli/avaliar_rag.py) + [avaliar_suites.py](src/cli/avaliar_suites.py)).
- `tests/`: suíte espelhando `src/` (`ia/`, `indexacao/`, `ingestao/`, `processamento/`) + datasets de avaliação em `tests/evals/`.

---

## Métricas e Validação

- **Testes automatizados (`uv run pytest`):** **`64/64` testes passando**.
- **Validação estrutural e arquitetural:** `0` erros em `folder-structure-ia` (`--max-lines 250`, UTF-8 puro sem BOM/mojibake) e `arquiteto-dados-e-ia`.
- **Benchmark RAG em 4 camadas (`uv run python -m cli.avaliar_rag`):**
  - Camada 1: Retrieval híbrido + reranker (`Hit@1/3/5`, `MRR`, `ContextRecall`).
  - Camada 2: Roteamento SQL na constelação Snowflake e multi-turno.
  - Camada 3 (`--e2e`): acurácia factual, zero alucinação e latência (média/P95) no LLM.
  - Camada 4 (`--stress` / `--only-stress`): red-teaming, premissas falsas, conversa caótica e concorrência.

---

## Como Rodar com Docker Compose (Recomendado)

```powershell
# 1. Crie o arquivo de ambiente
Copy-Item .env.example .env

# 2. Suba Ollama, FastMCP e Streamlit
docker compose up -d --build
```

- **Interface Web (Streamlit):** `http://localhost:8501`
- **Widget flutuante (demo):** `http://localhost:8000/widget/demo` (script único em `/widget.js`)
- **Servidor FastMCP:** `http://localhost:8000/mcp` (healthcheck em `/health`)

Para rodar o pipeline completo de atualização de dados (`Bronze → Prata → Ouro`) via Docker:

```powershell
docker compose --profile etl run --rm pipeline
```

---

## Desenvolvimento Local (`uv`)

```powershell
uv sync
uv run pytest
uv run python -m cli.pipeline --a-partir-de prata
uv run python -m cli.avaliar_rag
```

---

## Documentação

A documentação técnica completa está organizada em módulos em [`docs/README.md`](docs/README.md):

1. **Arquitetura e Contratos:** [Visão Geral Lakehouse & FCIS](docs/01-arquitetura/visao-geral-lakehouse-fcis.md) · [Contratos e Configuração](docs/01-arquitetura/contratos-e-configuracao.md) · [Guia de Evolução](docs/01-arquitetura/guia-evolucao-projetos-software.md)
2. **Domínio e Fontes Oficiais:** [Visão Geral RAG](docs/02-dominio-e-fontes/visao-geral-e-arquitetura-rag.md) · [Inventário de Dados](docs/02-dominio-e-fontes/inventario-tipos-de-dados.md) · [Cursos e Contatos](docs/02-dominio-e-fontes/mapeamento-cursos-e-contatos.md)
3. **Pipeline de Dados:** [Camada Bronze](docs/03-pipeline-dados/camada-bronze-ingestao.md) · [Camada Prata](docs/03-pipeline-dados/camada-prata-processamento.md) · [Camada Ouro](docs/03-pipeline-dados/camada-ouro-indexacao.md)
4. **IA, MCP e Interface:** [Servidor MCP](docs/04-ia-mcp-e-interface/servidor-mcp-e-ferramentas.md) · [Prompt & Ollama](docs/04-ia-mcp-e-interface/prompt-rag-e-ollama.md) · [Streamlit UI](docs/04-ia-mcp-e-interface/interface-streamlit.md)
5. **Operação, Testes e Evals:** [CLI e Pipeline](docs/05-operacao-testes-e-evals/cli-e-automacao.md) · [Infraestrutura e Docker](docs/05-operacao-testes-e-evals/infraestrutura-e-docker.md) · [Testes e Benchmark](docs/05-operacao-testes-e-evals/testes-e-benchmark-rag.md)
