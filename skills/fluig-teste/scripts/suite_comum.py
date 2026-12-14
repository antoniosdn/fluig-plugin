#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Funções comuns às camadas 1 e 2 do orquestrador de testes Fluig (formato em formato-suite.md):

- variáveis da rodada ("variaveis" da suíte), com geração de CNPJ/CPF válidos e novos a cada rodada;
- valores capturados de cenários anteriores ("capturar") e substituição de {{nome}} / {{C11.campo}};
- ordem de execução por "dependeDe" / "depois";
- "pendente" (cenário ou caso pulado, sem rodar);
- comparação de texto sem acento e sem diferença de maiúsculas (erroContem, camposContem, toast).

Sem dependências fora da biblioteca padrão.
"""
import json
import random
import re
import unicodedata

# {{nome}}, {{nome|formatado}}, {{C11.codFornec}}, {{C11.solicitacao}}
PADRAO_VAR = re.compile(r'\{\{\s*([A-Za-z0-9_\-]+(?:\.[A-Za-z0-9_\-]+)?)\s*(?:\|\s*([a-z]+)\s*)?\}\}')
# literal antigo de suíte escrita à mão: '<codFornec do C11>' — não é substituído, só avisado
PADRAO_LITERAL_ANTIGO = re.compile(r'<[^<>"]{2,60} do [A-Za-z][A-Za-z0-9_\-]*>')


# ---------------------------------------------------------------- documentos
def _dv_cnpj(base):
    pesos1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    pesos2 = [6] + pesos1
    s = sum(int(d) * p for d, p in zip(base, pesos1))
    d1 = 0 if s % 11 < 2 else 11 - s % 11
    s = sum(int(d) * p for d, p in zip(base + str(d1), pesos2))
    d2 = 0 if s % 11 < 2 else 11 - s % 11
    return '%d%d' % (d1, d2)


def _dv_cpf(base):
    s = sum(int(d) * p for d, p in zip(base, range(10, 1, -1)))
    d1 = (s * 10) % 11 % 10
    s = sum(int(d) * p for d, p in zip(base + str(d1), range(11, 1, -1)))
    d2 = (s * 10) % 11 % 10
    return '%d%d' % (d1, d2)


def cnpj_valido(doc):
    d = re.sub(r'\D', '', str(doc))
    return len(d) == 14 and len(set(d)) > 1 and _dv_cnpj(d[:12]) == d[12:]


def cpf_valido(doc):
    d = re.sub(r'\D', '', str(doc))
    return len(d) == 11 and len(set(d)) > 1 and _dv_cpf(d[:9]) == d[9:]


def gerar_cnpj(rnd, raiz=None, filial='0001'):
    """CNPJ válido. raiz: 8 dígitos (mesma raiz de outro CNPJ, para nova loja); filial: 4 dígitos."""
    if raiz:
        raiz = re.sub(r'\D', '', str(raiz))[:8]
    while not raiz or len(set(raiz)) == 1:
        raiz = '%08d' % rnd.randint(10000000, 99999999)
    base = raiz + ('%04d' % int(filial))
    return base + _dv_cnpj(base)


def gerar_cpf(rnd):
    base = '0' * 9
    while len(set(base)) == 1:
        base = '%09d' % rnd.randint(100000000, 999999999)
    return base + _dv_cpf(base)


def formatar(valor, filtro):
    """Filtros de {{var|filtro}}: formatado (máscara de CNPJ/CPF), digitos, raiz (8 dígitos do CNPJ)."""
    v = '' if valor is None else str(valor)
    if not filtro:
        return v
    d = re.sub(r'\D', '', v)
    if filtro == 'digitos':
        return d
    if filtro == 'raiz':
        return d[:8]
    if filtro == 'formatado':
        if len(d) == 14:
            return '%s.%s.%s/%s-%s' % (d[:2], d[2:5], d[5:8], d[8:12], d[12:])
        if len(d) == 11:
            return '%s.%s.%s-%s' % (d[:3], d[3:6], d[6:9], d[9:])
        return v
    raise ValueError('filtro desconhecido em {{...|%s}} (use formatado, digitos ou raiz)' % filtro)


# ---------------------------------------------------------------- variáveis
def gerar_variaveis(definicoes, semente=None):
    """Resolve suite["variaveis"]: valor literal ou {"gerar": "cnpj"|"cpf", "raiz": "<var ou CNPJ>",
    "filial": "0002"}. Gera de novo a cada rodada (CNPJ/CPF novos: cada documento só se inclui uma vez).
    A ordem do objeto vale: uma variável pode usar a raiz de outra declarada antes."""
    rnd = random.Random(semente)
    valores, usados = {}, set()
    for nome, d in (definicoes or {}).items():
        if not isinstance(d, dict):
            valores[nome] = d
            continue
        tipo = d.get('gerar')
        for _ in range(50):  # nunca o mesmo documento duas vezes na rodada
            if tipo == 'cnpj':
                raiz = d.get('raiz')
                if raiz and raiz in valores:
                    raiz = valores[raiz]
                v = gerar_cnpj(rnd, raiz, d.get('filial', '0001'))
            elif tipo == 'cpf':
                v = gerar_cpf(rnd)
            elif 'valor' in d:
                v = d['valor']
            else:
                raise ValueError('variável "%s": use {"gerar": "cnpj"} ou {"gerar": "cpf"} ou um valor' % nome)
            if v not in usados:
                break
        usados.add(v)
        valores[nome] = v
    return valores


def substituir(obj, valores, faltando):
    """Troca {{nome}} / {{nome|filtro}} / {{C11.campo}} em todas as strings (chaves inclusive).
    O que não tiver valor fica como está e vai para a lista `faltando` (o cenário não roda)."""
    if isinstance(obj, str):
        def troca(m):
            nome, filtro = m.group(1), m.group(2)
            if nome not in valores or valores[nome] in (None, ''):
                faltando.append(m.group(0))
                return m.group(0)
            return formatar(valores[nome], filtro)
        # string que é só a variável mantém o tipo (número continua número)
        m = PADRAO_VAR.fullmatch(obj.strip())
        if m and not m.group(2) and m.group(1) in valores and not isinstance(valores[m.group(1)], str) \
                and valores[m.group(1)] is not None:
            return valores[m.group(1)]
        return PADRAO_VAR.sub(troca, obj)
    if isinstance(obj, list):
        return [substituir(x, valores, faltando) for x in obj]
    if isinstance(obj, dict):
        return dict((substituir(k, valores, faltando), substituir(v, valores, faltando)) for k, v in obj.items())
    return obj


def referencias(obj):
    """Nomes de variáveis citados em {{...}} no objeto."""
    return sorted(set(m.group(1) for m in PADRAO_VAR.finditer(json.dumps(obj, ensure_ascii=False))))


def literais_antigos(obj):
    """Literais do tipo '<codFornec do C11>' (escritos à mão): devem virar {{C11.codFornec}}."""
    return sorted(set(PADRAO_LITERAL_ANTIGO.findall(json.dumps(obj, ensure_ascii=False))))


# ---------------------------------------------------------------- ordem e pendência
def como_lista(v):
    if v is None or v == '' or v is False:
        return []
    return list(v) if isinstance(v, (list, tuple)) else [v]


def pendente(item):
    """Motivo do "pendente" (string) ou None. true vira "pendente"."""
    p = item.get('pendente')
    if p in (None, False, ''):
        return None
    return 'pendente' if p is True else str(p)


def ordenar(itens):
    """Ordem de execução: "dependeDe": [ids] roda depois deles (e lê os valores capturados);
    "depois": [ids] no cenário A diz que esses rodam depois de A (só ordem). Fora isso, a ordem da suíte.
    Devolve (lista_ordenada, erro). Ciclo ou id inexistente → erro."""
    ids = [c['id'] for c in itens]
    antes = dict((i, set()) for i in ids)  # antes[x] = quem precisa rodar antes de x
    for c in itens:
        for d in como_lista(c.get('dependeDe')):
            if d not in antes:
                return None, 'cenário %s: dependeDe "%s" não existe na suíte' % (c['id'], d)
            antes[c['id']].add(d)
        for d in como_lista(c.get('depois')):
            if d not in antes:
                return None, 'cenário %s: depois "%s" não existe na suíte' % (c['id'], d)
            antes[d].add(c['id'])
    ordem, feitos = [], set()
    while len(ordem) < len(ids):
        prontos = [i for i in ids if i not in feitos and antes[i] <= feitos]
        if not prontos:
            resto = [i for i in ids if i not in feitos]
            return None, 'dependência circular entre: %s' % ', '.join(resto)
        primeiro = prontos[0]  # estável: o primeiro da suíte que já pode rodar
        ordem.append(primeiro)
        feitos.add(primeiro)
    por_id = dict((c['id'], c) for c in itens)
    return [por_id[i] for i in ordem], None


# ---------------------------------------------------------------- texto
def normalizar(texto):
    """Sem HTML, sem acento, minúsculo e com espaços simples: 'Município' casa com 'municipio'."""
    t = re.sub(r'<[^>]+>', ' ', '' if texto is None else str(texto))
    t = unicodedata.normalize('NFKD', t)
    t = ''.join(ch for ch in t if not unicodedata.combining(ch))
    return re.sub(r'\s+', ' ', t).strip().lower()


def contem(texto, trecho):
    return normalizar(trecho) in normalizar(texto)
