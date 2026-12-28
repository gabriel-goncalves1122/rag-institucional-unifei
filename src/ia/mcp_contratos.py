from __future__ import annotations

from pydantic import BaseModel

CONTATOS_SETORES: dict[str, dict[str, str]] = {
    "cops": {
        "setor": "COPS — Coordenação de Processos Seletivos",
        "email": "cops@unifei.edu.br",
        "telefone": "(35) 3629-1630 / 3629-1409",
        "url": "https://prg.unifei.edu.br/cops/",
    },
    "cra_itajuba": {
        "setor": "CRA — Coordenação de Registro Acadêmico (Itajubá)",
        "email": "cragraduacao@unifei.edu.br",
        "telefone": "WhatsApp (35) 3629-1416",
        "url": "https://prg.unifei.edu.br/cra/",
    },
    "cpaa_itajuba": {
        "setor": "CPAA — Coordenação Pedagógica e de Acompanhamento Acadêmico (Itajubá)",
        "email": "cibele.cunha@unifei.edu.br / debora@unifei.edu.br",
        "telefone": "(35) 3629-1995",
        "url": "https://prg.unifei.edu.br/cpaa/",
    },
    "cceae_itajuba": {
        "setor": "CCEAE — Estágios e Egressos (Itajubá)",
        "email": "estagio.itajuba@unifei.edu.br",
        "telefone": "(35) 3629-1473 / 3629-1128",
        "url": "https://prg.unifei.edu.br/cceae/",
    },
    "deg_itabira": {
        "setor": "DEG / CAAI / CRAI — Graduação Campus Itabira",
        "email": "graduacao.itabira@unifei.edu.br / deg.itabira@unifei.edu.br",
        "telefone": "(31) 3839-0836 / 3839-0802",
        "url": "https://prg.unifei.edu.br/deg/",
    },
}


class TrechoEncontrado(BaseModel):
    chunk_id: str
    contexto: str
    titulo: str
    secao: str
    texto: str
    url_fonte: str
    score: float


class RespostaRAG(BaseModel):
    resposta: str
    fontes: list[str]


def resolver_setor_atendimento(assunto: str, campus: str = "itajuba") -> dict[str, str]:
    """Determina o setor, e-mail e telefone da PRG para atendimento humano."""
    campus_norm = campus.strip().lower()
    assunto_norm = assunto.strip().lower()
    if "itabira" in campus_norm:
        return CONTATOS_SETORES["deg_itabira"]
    if any(k in assunto_norm for k in ("sisu", "vestibular", "seriado", "transferencia")):
        return CONTATOS_SETORES["cops"]
    if any(k in assunto_norm for k in ("estagio", "egresso")):
        return CONTATOS_SETORES["cceae_itajuba"]
    if any(k in assunto_norm for k in ("ajuste", "ppc", "enade")):
        return CONTATOS_SETORES["cpaa_itajuba"]
    return CONTATOS_SETORES["cra_itajuba"]
