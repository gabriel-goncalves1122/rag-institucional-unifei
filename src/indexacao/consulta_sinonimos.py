import re
import unicodedata

_SINONIMOS: dict[str, str] = {
    "bandejao": "restaurante universitário RU",
    "bandeijao": "restaurante universitário RU",
    "ru": "restaurante universitário RU",
    "jubilar": "desligamento jubilamento norma graduação",
    "jubilamento": "desligamento jubilamento norma graduação",
    "faltas": "frequência mínima reprovação faltas graduação",
    "falta": "frequência mínima reprovação faltas graduação",
    "perdi": "2ª via segunda via",
    "remanescentes": "vagas remanescentes transferência portador diploma",
    "extensao": "curricularização extensão 10% carga horária resolução cepead 66",
    "simultanea": "Lei 12.089 matrícula simultânea dois cursos graduação",
    "graduacoes": "Lei 12.089 matrícula simultânea dois cursos graduação",
    "eduroam": "eduroam rede sem fio wi-fi tutorial",
    "wifi": "eduroam rede sem fio wi-fi tutorial",
    "transferencia": "transferência externa interna vagas remanescentes portador diploma",
    "requerimento": "requerimentos formulário solicitação prg",
    "ingresso": "opções ingresso vestibular seriado sisu transferência",
    "licenciatura": "cursos itajubá distância física licenciatura",
    "trancar": "suspensão programa graduação trancamento",
    "tranca": "suspensão programa graduação trancamento",
    "trancamento": "suspensão programa graduação trancamento",
    "enem": "SISU ENEM ingresso notas",
    "ajuste": "ajuste matrícula disciplinas cpaa",
    "estagio": "estágio termo compromisso TCE cceae",
    "bolsa": "bolsas permanência assistência estudantil",
    "auxilio": "auxílio permanência assistência estudantil",
    "moradia": "moradia estudantil residência",
    "alojamento": "moradia estudantil residência",
    "trote": "trote norma disciplinar proibição",
}

_RE_SEPARADOR_COMPOSTO = re.compile(r"(?:,\s*e\s+|\s+e\s+|\s*;\s*|\?\s+)", re.IGNORECASE)


def normalizar_tokens(texto: str) -> set[str]:
    """Retorna o conjunto de tokens alfanuméricos em minúsculas e sem acentos."""
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    return set(re.findall(r"[a-z0-9]+", sem_acento.lower()))


def expandir_consulta(consulta: str) -> str:
    """Adiciona termos institucionais equivalentes a gírias/sinônimos comuns na consulta."""
    tokens = normalizar_tokens(consulta)
    sem_hifen = consulta.lower().replace("-", "")
    extras: list[str] = []
    for chave, expansao in _SINONIMOS.items():
        if (chave in tokens or (chave == "wifi" and "wifi" in sem_hifen)) and expansao not in extras:
            extras.append(expansao)
    if not extras:
        return consulta
    return f"{consulta} ({' '.join(extras)})"


def decompor_consulta_composta(consulta: str, max_subconsultas: int = 3) -> list[str]:
    """Decompõe perguntas longas/compostas em sub-consultas para evitar diluição do embedding."""
    limpa = consulta.strip()
    if len(limpa) < 45:
        return [limpa]

    partes = [p.strip(" ?.,;") for p in _RE_SEPARADOR_COMPOSTO.split(limpa) if p.strip()]
    subconsultas_validas = [p for p in partes if len(p) >= 18 and len(p.split()) >= 3]
    if len(subconsultas_validas) <= 1:
        return [limpa]

    resultado = [limpa]
    for sub in subconsultas_validas:
        if sub not in resultado:
            resultado.append(sub)
        if len(resultado) >= max_subconsultas:
            break
    return resultado
