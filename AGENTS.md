# AGENTS.md — PRG-UNIFEI RAG

Regras essenciais deste repositório (complementam a própria estrutura de pastas):

## Ambiente e Comandos
- Use exclusivamente **`uv`** (nunca `python`, `pip` ou `pytest` globais).
- Testes unitários: `uv run pytest` (ou por camada: `uv run pytest tests/ia/`, `tests/indexacao/`, `tests/ingestao/`, `tests/processamento/`).
- Benchmark RAG: `uv run python -m cli.avaliar_rag` (adicione `--e2e` para LLM e `--only-stress` para red-teaming/concorrência).
- Pipeline ETL: `uv run python -m cli.pipeline` (Bronze → Prata → Ouro).
- Containers: `docker compose up -d --build rag-mcp chat-ui`.

## Arquitetura (FCIS + Medalhão)
- **`src/`** contém apenas código por fluxo (`core/`, `ingestao/`, `processamento/`, `indexacao/`, `ia/`, `ui/`, `cli/`); nunca use `bronze/`, `silver/` ou `gold/` como pastas de código.
- **`data/`** armazena `bronze/` (imutável), `prata/` (limpo/chunks/OCR) e `ouro/` (DuckDB vetorial + constelação Snowflake). Nunca pule direto de bruto para vetor.
- **Núcleo Funcional (`core`, `processamento`, `consulta_expansao`):** funções puras sem estado (`Data In -> Data Out`), sem classes artificiais de método único.
- **Casca OO (`ia/`, `indexacao/`, `ingestao/`):** POO apenas para ciclo de vida/estado real (HTTP, DuckDB com Context Manager, rate limit, fila GPU).
- **Decisões arquiteturais:** consulte `docs/01-arquitetura/adr/` e `CHANGELOG.md`.

## Segurança, Dados e Qualidade
- `logging` estruturado; proibido `print()` em `src/` e proibido `except Exception: pass`.
- DuckDB em leitura (`src/ia/`) sempre com `read_only=True` e queries parametrizadas (`?`).
- Não altere dados/números reais nem exponha *system prompt* ou frases como *"no contexto fornecido"* nas respostas do assistente.
- Nunca versione `data/`, `.env`, `.venv/` ou `pipeline.log`.
