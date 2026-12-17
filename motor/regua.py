"""Régua da auditoria: o auditor só fala; o que ele diz só pesa quando aponta o item do contrato ou do teste de aceite
que o trabalho viola. Sem essa referência é 'fora do escopo': vira ocorrência de prioridade baixa e não trava nada."""
from __future__ import annotations
import re

FORA_ESCOPO = "ACHADOS FORA DO ESCOPO"; DENTRO_ESCOPO = "FALHAS NO ESCOPO"
FORMATO = "- arquivo: <caminho> | trecho: <trecho atual> | o que mudar: <mudança pedida> | viola: <item do contrato ou teste de aceite>"
MAX_VOLTAS = 2          # voltas de correção por tarefa; na reprovação seguinte a tarefa trava e chama o Lucas

INSTRUCAO = (
    "Você só avalia e fala: nunca grave, crie ou apague arquivos. A régua é o contrato da tarefa e o teste de aceite, que já passou. "
    "Reprove (VEREDITO: REPROVADO) SOMENTE por problema no escopo desta tarefa ou no teste de aceite. "
    f"Esses problemas vão depois da linha '{DENTRO_ESCOPO}:', um por linha, TODOS de uma vez e sempre neste formato: '{FORMATO}'. "
    "Em 'viola' cite o critério da tarefa, o item do contrato (inclusive as regras de segurança) ou o nome do teste de aceite; "
    "problema sem essa referência é tratado como fora do escopo. ")

_CAMPO = re.compile(r"(?:^|\||\n)[^\w|\n]*(arquivo|trecho|o\s+que\s+mudar|viola)[^\w|\n]*:", re.I)
_REFERENCIA = re.compile(r"crit[eé]rio|aceite|contrato|requisito|\btest|escopo|tarefa|seguran[cç]a|segredo|regress|prote[cç]|protegid|"
                         r"\bitem\s*\d|AGENTS|SECURITY|ACCEPTANCE|MISSION|CLAUDE", re.I)
_VAZIO = re.compile(r"\W*(?:n/?a|nada|nenhum[a]?|(?:nenhum[a]?|n[aã]o\s+h[aá]|sem)\s+(?:falhas?|problemas?|achados?)\b[^,;:]*)\W*", re.I)
_MARCADOR = re.compile(r"^[-*•]\s+|^\d+[.)]\s+")


def campos(bloco):
    """{'arquivo','trecho','o que mudar','viola'} de um problema escrito no formato (numa linha ou um campo por linha)."""
    ms = list(_CAMPO.finditer(bloco))
    out = {}
    for m, prox in zip(ms, ms[1:] + [None]):
        out.setdefault(" ".join(m[1].lower().split()), bloco[m.end():prox.start() if prox else len(bloco)].strip(" \t\r\n|*_`"))
    return out


def tem_referencia(bloco):
    """True só se o problema diz onde, o que mudar e qual item do contrato ou do aceite ele viola."""
    c = campos(bloco)
    viola = c.get("viola", "")
    return bool(c.get("arquivo") and c.get("o que mudar") and _REFERENCIA.search(viola) and not _nega(viola))


def _nega(viola):
    return re.match(r"\W*(?:nenhum\w*|nada|n/?a|n[aã]o|fora|sem)\b", viola, re.I) is not None


def _blocos(resposta):
    """[(seção, texto exatamente como escrito)]: um bloco por problema; campos em linhas seguidas são o mesmo problema."""
    out, secao = [], ""
    for linha in resposta.splitlines():
        s = linha.strip()
        if not s or s.upper().startswith("VEREDITO:"):
            continue
        for nome, marca in ((FORA_ESCOPO, "fora"), (DENTRO_ESCOPO, "dentro")):
            if re.match(rf"[\W_]*{nome}\b", s, re.I):
                secao = marca
                break
        else:
            m = _CAMPO.match(s)
            aberto = out and out[-1][0] == secao and campos(out[-1][1])
            continua = aberto and (m and m[1].lower() != "arquivo" or not m and not _MARCADOR.match(s))
            if continua:
                out[-1] = (secao, out[-1][1] + "\n" + linha.rstrip())
            else:
                out.append((secao, linha.strip()))
    return out


def separar(resposta, reprovado, sem_achado=None):
    """(problemas do escopo, como escritos; achados fora do escopo). O que está na seção do escopo sem referência também vira achado
    fora do escopo. Texto solto só conta na reprovação (na aprovação é a justificativa)."""
    blocos = _blocos(resposta)
    dentro = [b for s, b in blocos if s != "fora" and tem_referencia(b)]
    fora = [b for s, b in blocos if s == "fora"]
    soltos = [(s, b) for s, b in blocos if s != "fora" and not tem_referencia(b)]
    fora += [b for s, b in soltos if s == "dentro"]
    if reprovado:
        livres = [b for s, b in soltos if not s]
        if livres and not dentro and not fora:          # sem seções: os itens da lista ou, sem lista, o texto todo
            itens = [b for b in livres if _MARCADOR.match(b) or campos(b)]
            fora += itens or [" ".join(livres)]
    limpos = (re.sub(r"^[-*\d.)\s]+", "", " ".join(f.split())).strip() for f in fora)
    return dentro, [f[:300] for f in limpos if f and not _VAZIO.fullmatch(f) and not (sem_achado and sem_achado.fullmatch(f.strip(" .;:!_`*()")))]


def prosa(resposta):
    """A resposta sem os campos que citam código (arquivo, trecho, viola): só o que o auditor escreveu com as palavras dele."""
    def troca(linha):
        ms = list(_CAMPO.finditer(linha))
        if not ms:
            return linha
        return " ".join(linha[m.end():p.start() if p else len(linha)] for m, p in zip(ms, ms[1:] + [None])
                        if m[1].lower().startswith("o"))
    return "\n".join(troca(x) for x in resposta.splitlines())


# Ordem do Lucas (17/12): achado fora do escopo só vira tarefa se for defeito de verdade (quebra o funcionamento, segurança,
# segredo, perda de dados ou gasto). Vazio, comentário, estilo, nome, documentação e "só teste" vão para as anotações.
_GRAVE = re.compile(r"quebr|falh[ao]|\berros?\b|\bbugs?\b|exce[çc][ãa]o|\btrava|crash|perd[ae]|corromp|seguran[çc]a|vulner|segredo|\bsenha|"
                    r"\btoken|credencia|vaza|\bgast[oa]|\bcusto|cobran[çc]|inje[çc][ãa]o|incorret|\berrad|n[ãa]o funciona|regress[ãa]o|"
                    r"deadlock|condi[çc][ãa]o de corrida|sobrescrev|\bapaga|la[çc]o infinito|escapa d", re.I)
_LEVE = re.compile(r"\[\s*s[óo]\s+teste\s*\]|coment[áa]rio|\bestilo|cosm[ée]tic|renomea|nomenclatura|\bnome d[aeo]|document|docstring|"
                   r"legibil|redund|sugest[ãa]o|sem a[çc][ãa]o|n[ãa]o [ée] (?:um |uma )?(?:defeito|falha|bug|erro)|sem (?:defeito|falha)|"
                   r"nenhuma? (?:falha|defeito|a[çc][ãa]o)|s[óo] registro|apenas registro|heur[íi]stic|aceit[áa]vel", re.I)


def defeito_de_verdade(item):
    t = (item or "").strip()
    return bool(t) and not _LEVE.search(t) and bool(_GRAVE.search(t))


_NASCEU = re.compile(r"Achado fora do escopo de (\S+) \(auditoria\)")
MAX_GERACOES = 2        # tarefa nascida de achado pode gerar achado novo no máximo por 2 gerações seguidas


def geracao(db, chave):
    """Quantos achados seguidos levaram até a tarefa `chave` (0 = tarefa comum)."""
    n = 0
    while n <= MAX_GERACOES + 1:
        m = re.fullmatch(r"OC(\d+)", chave or "")
        r = m and db.one("SELECT descr, fingerprint FROM issues WHERE id=?", (int(m[1]),))
        if not r or not (r["fingerprint"] or "").startswith("aud-fora-"):
            break
        n += 1
        pai = _NASCEU.search(r["descr"] or "")
        chave = pai[1] if pai else ""
    return n


def pedido_de_correcao(lista):
    """O que o executor recebe na tentativa seguinte: a lista do auditor, exatamente como ele escreveu."""
    return ("CORREÇÕES PEDIDAS PELO AUDITOR (lista completa, exatamente como ele escreveu; é o que falta, não são novas regras):\n"
            + "\n".join(lista) + "\n\nCorrija SOMENTE esses itens, todos eles, e não mude mais nada. O teste de aceite continua valendo.")


def resumo(lista, vezes):
    """Frase simples para o Lucas quando a tarefa trava."""
    itens = [re.sub(r"[.\s]+", " ", campos(b).get("o que mudar") or b).strip()[:160] for b in lista[:3]]
    return (f"o auditor pediu correção {vezes} vezes e a tarefa foi travada para não gastar mais crédito; "
            f"falta resolver: {'; '.join(itens) or 'ver a última auditoria'}")
