#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fluigcli FALSO para o teste do próprio plugin: simula, em memória (arquivo JSON), um processo de
cadastro de fornecedor com o mínimo que a camada 1 usa. Não fala com servidor nenhum.

Processo simulado (etapas): 4 início → 5 avaliar → 13 dados fiscais → 22 fim.
- Início com documento que já tem solicitação aberta → vai a 15 (fim) com motivoEncerramento citando
  o número da aberta (como a MSG11).
- Início com tipoOperacao=I e documento já incluído → 15 com "A operação mudou desde o preenchimento".
- Na 13: inclusão grava o fornecedor (codFornec F0001...); atualização com município vazio no
  "banco" e no card é RECUSADA com "Cadastro do fornecedor incompleto no Protheus: Município".

Modo banco (preparo da suíte): `fluigcli_falso.py --sql` lê do stdin um
  UPDATE fornecedor SET municipio = '' WHERE doc = '<doc>'
Estado: arquivo em $FLUIG_FALSO_ESTADO.
"""
import json
import os
import re
import sys

ESTADO = os.environ.get('FLUIG_FALSO_ESTADO') or os.path.join(os.path.dirname(__file__), '.estado-falso.json')


def ler():
    if os.path.exists(ESTADO):
        return json.load(open(ESTADO, encoding='utf-8'))
    return {'ultimo': 1000, 'solicitacoes': {}, 'fornecedores': {}, 'chamadas': []}


def gravar(e):
    json.dump(e, open(ESTADO, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


def sai(dados, codigo=0, erro=None):
    corpo = {'ok': codigo == 0, 'server': 'falso'}
    if codigo == 0:
        corpo['data'] = dados
    else:
        corpo['error'] = {'message': erro}
    print(json.dumps(corpo, ensure_ascii=False))
    if erro:
        sys.stderr.write('Erro: %s\n' % erro)
    sys.exit(codigo)


def opcao(args, nome, padrao=None):
    return args[args.index(nome) + 1] if nome in args else padrao


def tarefa(seq, status, mov):
    return {'sequence': seq, 'status': status, 'movement': mov}


def main():
    args = sys.argv[1:]
    e = ler()
    if args and args[0] == '--sql':
        sql = sys.stdin.read()
        m = re.search(r"update\s+fornecedor\s+set\s+municipio\s*=\s*'([^']*)'\s+where\s+doc\s*=\s*'(\d+)'", sql, re.I)
        if not m:
            print('SQL não reconhecido pelo banco falso')
            return 3
        if m.group(2) not in e['fornecedores']:
            print('0 linhas')
            return 0
        e['fornecedores'][m.group(2)]['municipio'] = m.group(1).strip()
        gravar(e)
        print('1 linha')
        return 0

    e['chamadas'].append(' '.join(a for a in args if a not in ('--non-interactive', '--json')))
    gravar(e)
    cmd = args[:2]
    if cmd == ['server', 'list']:
        sai({'servers': [{'name': 'falso', 'env': 'hml'}]})
    if cmd == ['request', 'start']:
        campos = json.load(open(opcao(args, '--fields-file'), encoding='utf-8'))
        e['ultimo'] += 1
        n = e['ultimo']
        doc = campos.get('doc', '')
        s = {'status': 'OPEN', 'card': campos, 'tarefas': [tarefa(4, 'COMPLETED', 1)], 'obs': [[4, opcao(args, '--comment')]]}
        aberta = [k for k, v in e['solicitacoes'].items() if v['status'] == 'OPEN' and v['card'].get('doc') == doc]
        if aberta:
            campos['motivoEncerramento'] = 'Já existe a solicitação nº %s em andamento para este CNPJ/CPF.' % aberta[0]
            s['status'] = 'FINALIZED'
            s['tarefas'].append(tarefa(15, 'COMPLETED', 2))
        elif campos.get('tipoOperacao') == 'I' and doc in e['fornecedores']:
            campos['motivoEncerramento'] = 'A operação mudou desde o preenchimento.'
            s['status'] = 'FINALIZED'
            s['tarefas'].append(tarefa(15, 'COMPLETED', 2))
        else:
            s['tarefas'].append(tarefa(5, 'NOT_COMPLETED', 2))
        e['solicitacoes'][str(n)] = s
        gravar(e)
        sai({'processInstanceId': n})
    if cmd == ['request', 'show']:
        s = e['solicitacoes'].get(args[2])
        if not s:
            sai(None, 4, 'solicitação %s não existe' % args[2])
        sai({'request': {'status': s['status'], 'formRecordId': int(args[2]) * 10}, 'tasks': s['tarefas']})
    if cmd == ['task', 'assume']:
        sai({'assumed': True})
    if cmd == ['request', 'move']:
        n = args[2]
        s = e['solicitacoes'][n]
        atual = [t for t in s['tarefas'] if t['status'] == 'NOT_COMPLETED'][0]
        novos = json.load(open(opcao(args, '--fields-file'), encoding='utf-8')) if '--fields-file' in args else {}
        card = dict(s['card'], **novos)
        mov = atual['movement'] + 1
        if atual['sequence'] == 5:
            proxima = 13
        elif atual['sequence'] == 13:
            doc = card.get('doc', '')
            forn = e['fornecedores'].get(doc)
            if card.get('tipoOperacao') == 'A' and forn and not forn.get('municipio') and not card.get('municipio'):
                sai(None, 5, 'Cadastro do fornecedor incompleto no Protheus: Município não informado.')
            if card.get('tipoOperacao') == 'I':
                cod = 'F%04d' % (len(e['fornecedores']) + 1)
                e['fornecedores'][doc] = {'cod': cod, 'municipio': card.get('municipio', '')}
                card['codFornec'], card['lojaFornec'] = cod, '01'
            elif forn and card.get('municipio'):
                forn['municipio'] = card['municipio']
            proxima = 22
        else:
            sai(None, 5, 'etapa %s sem saída no processo falso' % atual['sequence'])
        atual['status'] = 'COMPLETED'
        s['tarefas'].append(tarefa(proxima, 'COMPLETED' if proxima == 22 else 'NOT_COMPLETED', mov))
        if proxima == 22:
            s['status'] = 'FINALIZED'
        s['card'] = card
        s['obs'].append([atual['sequence'], opcao(args, '--comment')])
        gravar(e)
        sai({'moved': True})
    if cmd == ['request', 'cancel']:
        s = e['solicitacoes'][args[2]]
        s['status'] = 'CANCELED'
        for t in s['tarefas']:
            if t['status'] == 'NOT_COMPLETED':
                t['status'] = 'CANCELED'
        gravar(e)
        sai({'canceled': [int(args[2])]})
    if cmd == ['db', 'query']:
        sql = args[2]
        if 'MAX(NUM_PROCES)' in sql:
            sai({'rows': [{'ULTIMA': e['ultimo']}]})
        if 'PROCESS_OBSERVATION' in sql:
            n = re.search(r'NUM_PROCESS=(\d+)', sql).group(1)
            sai({'columns': ['NUM_SEQ', 'OBS'],
                 'rows': [{'NUM_SEQ': a, 'OBS': b} for a, b in e['solicitacoes'][n]['obs']]})
        sai({'rows': []})
    if cmd == ['dataset', 'query']:
        doc_id = opcao(args, '--constraint').split('=')[1]
        s = e['solicitacoes'][str(int(doc_id) // 10)]
        campos = (opcao(args, '--fields') or '').split(',')
        linha = dict((c, s['card'].get(c, '')) for c in campos if c)
        linha['documentid'] = doc_id
        sai({'rows': [linha]})
    sai(None, 2, 'comando não simulado: %s' % ' '.join(args))


if __name__ == '__main__':
    sys.exit(main())
