#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Camada 1 do orquestrador de testes Fluig: executa os cenários de fluxo de uma suíte
pela API do fluigcli (request start / task assume / request move / request show) e confere
etapa, status, caminho, histórico e campos gravados.

Uso:
  python3 executar_fluxo.py <suite.json> [--cenario ID ...] [--saida DIR] [--simular] [--sem-ganchos]
                            [--sem-cancelar] [--semente N]

  --simular       só mostra o que seria feito (não cria nem movimenta solicitação, não roda preparo)
  --sem-ganchos   não roda os blocos "antesDaRodada" / "depoisDaRodada" da suíte
  --sem-cancelar  não cancela no fim as solicitações marcadas com "cancelarAoFim"
  --semente N     repete os CNPJ/CPF gerados de uma rodada anterior (padrão: novos a cada rodada)

Cenários que dependem uns dos outros (formato-suite.md): "dependeDe"/"depois" definem a ordem;
"capturar" guarda campos do card ao fim do cenário, lidos depois como {{C11.codFornec}};
"variaveis" da suíte gera CNPJ/CPF válidos novos a cada rodada ({{cnpjNovo}}, {{cnpjNovo|formatado}});
"preparo" roda SQL/comando antes do cenário (só em ambiente não produtivo); "erroContem" no esperado
de um passo exige que o movimento FALHE com aquele texto; "camposContem" confere trecho do campo;
"pendente" pula o cenário; "cancelarAoFim" cancela a solicitação que ficar aberta.

Ganchos da rodada (formato-suite.md): "antesDaRodada" roda antes do primeiro cenário (com "fundo":
true fica em paralelo e é ENCERRADO pelo próprio script no fim, mesmo com erro ou Ctrl-C);
"depoisDaRodada" roda depois do último. No fim o script lista as solicitações da rodada que
ficaram abertas e a etapa de cada uma.

Credenciais: o arquivo .env indicado em suite["servidor"]["env"] (relativo à raiz do projeto,
onde a suíte é rodada) é carregado no ambiente do fluigcli. A senha nunca é impressa.
Formato da suíte: formato-suite.md, ao lado da skill fluig-teste
Saída: <saida>/fluxo-<processo>-<AAAAMMDD-HHMMSS>[-<cenário>].json e código de saída 0 (tudo
passou), 1 (falhou algo), 2 (erro de uso). A saída padrão sai linha a linha (flush), mesmo com
pipe/tee: a linha "solicitação N criada" aparece na hora, para quem acompanha a rodada.
"""
import json
import os
import re
import base64
import subprocess
import urllib.request
from xml.sax.saxutils import escape
import sys
import shlex
import signal
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from suite_comum import (como_lista, contem, gerar_variaveis, literais_antigos, ordenar,  # noqa: E402
                         pendente, substituir)

# Saída linha a linha também com pipe/tee (sem isso a linha "solicitação N criada" só chega no fim)
try:
    sys.stdout.reconfigure(line_buffering=True)
    sys.stderr.reconfigure(line_buffering=True)
except AttributeError:  # Python < 3.7
    pass

# Histórico: a coluna OBSERVATION é texto longo (LONGTEXT no MySQL, text/nvarchar(max) no SQL Server,
# CLOB no Oracle). Tenta sem CAST (funciona em MySQL e SQL Server) e cai para o CAST de cada banco.
SQL_HISTORICO = [
    'SELECT NUM_SEQ, OBSERVATION OBS FROM PROCESS_OBSERVATION WHERE NUM_PROCESS=%d ORDER BY OBSERVATION_ID',
    'SELECT NUM_SEQ, CAST(OBSERVATION AS CHAR(2000)) OBS FROM PROCESS_OBSERVATION WHERE NUM_PROCESS=%d ORDER BY OBSERVATION_ID',
    'SELECT NUM_SEQ, CAST(OBSERVATION AS VARCHAR(2000)) OBS FROM PROCESS_OBSERVATION WHERE NUM_PROCESS=%d ORDER BY OBSERVATION_ID',
    'SELECT NUM_SEQ, DBMS_LOB.SUBSTR(OBSERVATION, 2000, 1) OBS FROM PROCESS_OBSERVATION WHERE NUM_PROCESS=%d ORDER BY OBSERVATION_ID',
]


def carregar_env(caminho):
    env = dict(os.environ)
    if not caminho:
        return env
    with open(caminho, encoding='utf-8') as f:
        for linha in f:
            linha = linha.strip()
            if not linha or linha.startswith('#') or '=' not in linha:
                continue
            k, v = linha.split('=', 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


class Fluig:
    def __init__(self, env, servidor_esperado):
        self.env = env
        self.servidor_esperado = servidor_esperado

    def rodar(self, args, json_out=True):
        cmd = ['fluigcli'] + args + ['--non-interactive']
        if json_out:
            cmd.append('--json')
        p = subprocess.run(cmd, capture_output=True, text=True, env=self.env, timeout=300)
        saida = (p.stdout or '') + (p.stderr or '')
        dados = None
        if json_out:
            m = re.search(r'\{.*\}', p.stdout or '', re.S)
            if m:
                try:
                    dados = json.loads(m.group(0))
                except ValueError:
                    dados = None
        if dados and self.servidor_esperado and dados.get('server') and dados['server'] != self.servidor_esperado:
            raise SystemExit('ABORTADO: o fluigcli respondeu pelo servidor "%s", a suíte exige "%s"'
                             % (dados['server'], self.servidor_esperado))
        return p.returncode, dados, saida.strip()

    def estado(self, numero):
        rc, d, txt = self.rodar(['request', 'show', str(numero)])
        if not d or not d.get('ok'):
            return None, 'request show falhou: ' + txt[-300:]
        req = d['data']['request']
        tarefas = d['data'].get('tasks', [])
        abertas = [t['sequence'] for t in tarefas if t.get('status') == 'NOT_COMPLETED']
        caminho = []
        for t in tarefas:
            if t.get('status') == 'TRANSFERRED':
                continue
            if not caminho or caminho[-1] != t['sequence']:
                caminho.append(t['sequence'])
        # Gateway paralelo: mais de uma tarefa aberta; "etapa" vira a lista e o passo escolhe a sua
        etapa = (abertas[0] if len(abertas) == 1 else abertas) if abertas else (caminho[-1] if caminho else None)
        movimentos = dict((t['sequence'], t.get('movement')) for t in tarefas if t.get('status') == 'NOT_COMPLETED')
        return {'status': req.get('status'), 'etapa': etapa, 'abertas': abertas, 'movimentos': movimentos,
                'caminho': caminho, 'formRecordId': req.get('formRecordId')}, None

    def ramo(self, numero, etapa):
        """Ramo paralelo (threadSequence) da tarefa aberta na etapa: HISTOR_PROCES.NUM_SEQ_THREAD do
        movimento com tarefa em aberto (TAR_PROCES.IDI_STATUS = 0). 0 no fluxo único ou se a consulta falhar."""
        rc, d, txt = self.rodar(['db', 'query',
                                 'SELECT DISTINCT h.NUM_SEQ_THREAD FROM HISTOR_PROCES h JOIN TAR_PROCES t '
                                 'ON t.COD_EMPRESA = h.COD_EMPRESA AND t.NUM_PROCES = h.NUM_PROCES '
                                 'AND t.NUM_SEQ_MOVTO = h.NUM_SEQ_MOVTO '
                                 'WHERE h.NUM_PROCES = %d AND h.NUM_SEQ_ESTADO = %d AND t.IDI_STATUS = 0'
                                 % (numero, int(etapa))])
        linhas = ((d or {}).get('data') or {}).get('rows') or []
        valores = [list(l.values())[0] if isinstance(l, dict) else l[0] for l in linhas]
        return int(valores[0]) if len(valores) == 1 and valores[0] is not None else 0


def tem_etapa(atual, etapa):
    """A etapa está aberta (ou é a corrente/final) — vale para fluxo único e para ramos paralelos."""
    if atual is None:
        return False
    return etapa in (atual.get('abertas') or []) or atual.get('etapa') == etapa


def numero_de(dados, texto):
    def procura(o):
        if isinstance(o, dict):
            for k in ('processInstanceId', 'requestId', 'id', 'number'):
                if isinstance(o.get(k), int):
                    return o[k]
            for v in o.values():
                r = procura(v)
                if r:
                    return r
        return None
    if dados and dados.get('data'):
        n = procura(dados['data'])
        if n:
            return n
    m = re.search(r'solicita\w+ (\d+)', texto)
    return int(m.group(1)) if m else None


def arquivo_campos(campos):
    f = tempfile.NamedTemporaryFile('w', suffix='.json', delete=False, encoding='utf-8')
    json.dump(campos, f, ensure_ascii=False)
    f.close()
    return f.name


def conferir(esperado, atual, onde, checks):
    for chave in ('etapa', 'status'):
        if chave in esperado:
            if chave == 'etapa':
                ok = tem_etapa(atual, esperado[chave])
            else:
                ok = atual is not None and atual.get(chave) == esperado[chave]
            checks.append({'onde': onde, 'item': chave, 'esperado': esperado[chave],
                           'observado': atual.get(chave) if atual else None, 'ok': ok})


def aguardar(fl, numero, esperado, atual):
    """Tarefa de serviço em segundo plano: consulta a solicitação a cada 3 s até bater com o
    esperado (etapa/status) ou passar esperado["aguardar"] segundos."""
    limite = time.time() + float(esperado.get('aguardar') or 0)
    def bate(a):
        return (a is not None and ('etapa' not in esperado or tem_etapa(a, esperado['etapa']))
                and ('status' not in esperado or a.get('status') == esperado['status']))
    while not bate(atual) and time.time() < limite:
        time.sleep(3)
        novo, erro = fl.estado(numero)
        if novo is not None:
            atual = novo
    return atual


# Servidor atrás de proxy/WAF (ex.: acesso só pelo DNS) responde 403 a chamada HTTP sem User-Agent de navegador
USER_AGENT = 'Mozilla/5.0'

SOAP_SAVE_AND_SEND = """<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" xmlns:ws="http://ws.workflow.ecm.technology.totvs.com/">
<soapenv:Body><ws:saveAndSendTask>
<username>%(usuario)s</username><password>%(senha)s</password><companyId>%(empresa)s</companyId>
<processInstanceId>%(numero)d</processInstanceId><choosedState>%(destino)d</choosedState>
<colleagueIds/><comments>%(comentario)s</comments><userId>%(userid)s</userId><completeTask>true</completeTask>
<attachments>%(anexos)s</attachments><cardData>%(campos)s</cardData><appointment/>
<managerMode>false</managerMode><threadSequence>%(ramo)d</threadSequence>
</ws:saveAndSendTask></soapenv:Body></soapenv:Envelope>"""


def destino_unico(fl, numero, etapa):
    """Única saída da etapa na versão da solicitação (LINK_PROCES); None se houver mais de uma."""
    rc, d, txt = fl.rodar(['db', 'query',
                           'SELECT l.NUM_SEQ_ESTADO_FINAL FROM LINK_PROCES l JOIN PROCES_WORKFLOW p '
                           'ON p.COD_DEF_PROCES = l.COD_DEF_PROCES AND p.NUM_VERS = l.NUM_VERS '
                           'WHERE p.NUM_PROCES = %d AND l.NUM_SEQ_ESTADO_INICIAL = %d' % (numero, int(etapa))])
    linhas = ((d or {}).get('data') or {}).get('rows') or []
    valores = [list(l.values())[0] if isinstance(l, dict) else l[0] for l in linhas]
    return int(valores[0]) if len(valores) == 1 else None


def mover_com_anexo(env, numero, destino, campos, anexos, comentario, ramo=0):
    """Envia a tarefa corrente com anexos pelo SOAP saveAndSendTask (o `request move` não anexa).
    Credenciais do .env da suíte (FLUIG_HOST, FLUIG_USER, FLUIGCLI_PASSWORD/FLUIG_PASS). Devolve (ok, msg)."""
    host = (env.get('FLUIG_HOST') or '').rstrip('/')
    usuario = env.get('FLUIG_USER') or ''
    senha = env.get('FLUIGCLI_PASSWORD') or env.get('FLUIG_PASS') or ''
    if not (host and usuario and senha):
        return False, 'anexo por passo precisa de FLUIG_HOST, FLUIG_USER e FLUIGCLI_PASSWORD no .env da suíte'
    itens = []
    for i, caminho in enumerate(anexos, 1):
        nome = escape(os.path.basename(caminho))
        with open(caminho, 'rb') as f:
            conteudo = base64.b64encode(f.read()).decode('ascii')
        itens.append('<item><attachmentSequence>%d</attachmentSequence><attachments><attach>true</attach>'
                     '<fileName>%s</fileName><filecontent>%s</filecontent><principal>true</principal>'
                     '</attachments><deleted>false</deleted><description>%s</description><fileName>%s</fileName>'
                     '<newAttach>true</newAttach></item>' % (i, nome, conteudo, nome, nome))
    cartao = ''.join('<item><item>%s</item><item>%s</item></item>' % (escape(str(k)), escape(str(v)))
                     for k, v in (campos or {}).items())
    corpo = SOAP_SAVE_AND_SEND % {'usuario': escape(usuario), 'senha': escape(senha),
                                  'empresa': escape(env.get('FLUIG_COMPANY') or '1'), 'numero': numero,
                                  'destino': destino, 'comentario': escape(comentario),
                                  'userid': escape(env.get('FLUIG_USER_ID') or usuario),
                                  'anexos': ''.join(itens), 'campos': cartao, 'ramo': ramo}
    req = urllib.request.Request(host + '/webdesk/ECMWorkflowEngineService', data=corpo.encode('utf-8'),
                                 headers={'Content-Type': 'text/xml; charset=utf-8', 'SOAPAction': '',
                                          'User-Agent': USER_AGENT})
    try:
        resp = urllib.request.urlopen(req, timeout=120).read().decode('utf-8', 'replace')
    except Exception as e:  # noqa: BLE001 — a mensagem vai para o relatório (sem a senha)
        return False, 'saveAndSendTask falhou: %s' % str(e)[:300]
    erro = re.search(r'<item>ERROR</item>\s*<item>(.*?)</item>', resp, re.S) or re.search(r'<faultstring>(.*?)</faultstring>', resp, re.S)
    if erro:
        return False, 'saveAndSendTask: %s' % erro.group(1)[:300]
    return True, ''


def historico(fl, numero):
    """Linhas {NUM_SEQ, OBS} do histórico da solicitação. Devolve (linhas, None) ou (None, erro)."""
    ultimo = ''
    for sql in SQL_HISTORICO:
        rc, d, txt = fl.rodar(['db', 'query', sql % numero])
        if d and d.get('ok'):
            dados_q = d.get('data') or {}
            colunas = [c.get('name') if isinstance(c, dict) else c
                       for c in (dados_q.get('columns') or ['NUM_SEQ', 'OBS'])]
            return [l if isinstance(l, dict) else dict(zip(colunas, l)) for l in dados_q.get('rows', [])], None
        ultimo = ((d or {}).get('error') or {}).get('message') or txt[-300:]
    return None, ultimo[:300]


PROD = re.compile(r'\b(prod|producao|produção|production)\b', re.I)


def rodar_preparo(suite, cen, env, simular):
    """"preparo" do cenário: lista de SQL (texto, vai ao banco padrão da suíte), {"sql", "banco"} ou
    {"comando"}. Banco = suite["bancos"][nome]["comando"], que recebe o SQL pelo stdin; só roda com
    "naoProdutivo": true no banco. Devolve (registros, erro)."""
    bancos = suite.get('bancos') or {}
    padrao = suite.get('bancoPadrao') or (list(bancos)[0] if len(bancos) == 1 else None)
    registros = []
    for i, item in enumerate(como_lista(cen.get('preparo')), 1):
        if isinstance(item, str):
            item = {'sql': item}
        if 'sql' in item:
            nome = item.get('banco') or padrao
            banco = bancos.get(nome) if nome else None
            if not banco:
                return registros, ('preparo %d: SQL sem banco — declare "bancos" na suíte (e "bancoPadrao" se '
                                   'houver mais de um) ou informe "banco" no item' % i)
            if banco.get('naoProdutivo') is not True or PROD.search(str(nome)) or PROD.search(banco.get('comando', '')):
                return registros, ('preparo %d: o banco "%s" não está marcado como "naoProdutivo": true (ou cita '
                                   'produção); preparo só roda em ambiente não produtivo' % (i, nome))
            cmd, entrada, desc = banco['comando'], item['sql'], 'SQL em %s: %s' % (nome, item['sql'])
        elif 'comando' in item:
            cmd, entrada, desc = item['comando'], None, 'comando: %s' % item['comando']
        else:
            return registros, 'preparo %d: use um SQL (texto ou {"sql"}) ou {"comando"}' % i
        if isinstance(cmd, list):
            cmd = ' '.join(c if c.startswith('~') else shlex.quote(c) for c in cmd)
        if simular:
            print('  preparo %d: %s' % (i, desc))
            continue
        try:
            p = subprocess.run(['/bin/bash', '-c', cmd], env=env, input=entrada, capture_output=True, text=True,
                               timeout=float(item.get('tempoLimite') or 120))
            codigo, texto = p.returncode, (p.stdout or '') + (p.stderr or '')
        except subprocess.TimeoutExpired:
            codigo, texto = 'tempo esgotado', ''
        print('  preparo %d (código %s): %s' % (i, codigo, desc))
        registros.append({'descricao': desc, 'codigo': codigo, 'saida': texto[-1500:]})
        if codigo != 0:
            return registros, 'preparo %d terminou com código %s: %s' % (i, codigo, texto.strip()[-400:])
    return registros, None


def conferir_erro(esperado, ok_mov, msg, onde, checks):
    """"erroContem": o movimento precisa FALHAR e a mensagem conter cada texto (sem acento/maiúsculas).
    Devolve True se o cenário pode seguir para o próximo passo."""
    textos = como_lista(esperado.get('erroContem'))
    if ok_mov:
        checks.append({'onde': onde, 'item': 'movimento deveria falhar', 'esperado': textos,
                       'observado': 'movimento aceito', 'ok': False})
        return False
    for t in textos:
        checks.append({'onde': onde, 'item': 'mensagem de erro contém "%s"' % t, 'esperado': True,
                       'observado': msg[-400:] if not contem(msg, t) else True, 'ok': contem(msg, t)})
    return True


def executar_cenario(fl, suite, cen, simular):
    proc = suite['processo']
    marca = '[TESTE %s] %s' % (suite.get('execucao', ''), cen['id'])
    campos = dict(suite.get('camposBase', {}))
    campos.update(cen.get('campos', {}))
    r = {'id': cen['id'], 'descricao': cen.get('descricao', ''), 'solicitacao': None,
         'checks': [], 'erros': [], 'resultado': None, 'capturados': {}}

    preparo, erro_prep = rodar_preparo(suite, cen, fl.env, simular)
    if preparo:
        r['preparo'] = preparo
    if erro_prep:
        r['erros'].append(erro_prep)
        r['resultado'] = 'bloqueado'
        return r

    if simular:
        ini = cen.get('inicio', {}).get('esperado', {})
        print('  iniciar %s com %d campo(s)%s' % (proc, len(campos), ' → esperado ' + json.dumps(ini, ensure_ascii=False) if ini else ''))
        for p in cen.get('passos', []):
            print('  na etapa %s: assumir e mover%s%s%s → esperado %s' % (
                p.get('etapa'), ' para ' + str(p['destino']) if p.get('destino') else '',
                ' anexando ' + ', '.join(os.path.basename(a) for a in p['anexos']) if p.get('anexos') else '',
                ' com ' + ', '.join(p.get('campos', {}).keys()) if p.get('campos') else '',
                json.dumps(p.get('esperado', {}), ensure_ascii=False)))
        if cen.get('capturar'):
            print('  capturar do card: %s' % ', '.join(capturas(cen).values()))
        r['resultado'] = 'simulado'
        return r

    ini = cen.get('inicio', {}).get('esperado', {})
    args = ['request', 'start', proc, '--fields-file', arquivo_campos(campos), '--comment', marca, '-y']
    for anexo in cen.get('anexos', suite.get('anexos', [])):  # processo que exige anexo no início
        args += ['--attach', anexo]
    rc, d, txt = fl.rodar(args)
    n = numero_de(d, txt) if rc == 0 else None
    if 'erroContem' in ini:  # o início deve ser recusado (validateForm, beforeProcessCreate...)
        if n:
            r['solicitacao'] = n
            print('  solicitação %d criada' % n)
        conferir_erro(ini, bool(n), txt, 'início', r['checks'])
        r['resultado'] = 'aprovado' if all(c['ok'] for c in r['checks']) else 'reprovado'
        return r
    if rc != 0 or not n:
        r['erros'].append('início falhou: ' + txt[-400:])
        r['resultado'] = 'bloqueado'
        return r
    r['solicitacao'] = n
    print('  solicitação %d criada' % n)
    atual, erro = fl.estado(n)
    if erro:
        r['erros'].append(erro)
    atual = aguardar(fl, n, ini, atual)
    conferir(ini, atual, 'início', r['checks'])

    for i, p in enumerate(cen.get('passos', []), 1):
        onde = 'passo %d (etapa %s)' % (i, p.get('etapa'))
        esperado = p.get('esperado', {})
        if p.get('etapa') is not None and not tem_etapa(atual, p['etapa']):
            # junção/divisão paralela e atividades automáticas podem levar alguns segundos
            atual = aguardar(fl, n, {'etapa': p['etapa'], 'aguardar': 15}, atual)
        if p.get('etapa') is not None and not tem_etapa(atual, p['etapa']):
            r['checks'].append({'onde': onde, 'item': 'etapa antes do passo', 'esperado': p['etapa'],
                                'observado': atual and atual['etapa'], 'ok': False})
            r['erros'].append('%s: solicitação não está na etapa esperada; passos seguintes não executados' % onde)
            break
        etapa = p.get('etapa') if p.get('etapa') is not None else atual['etapa']
        paralelo = len(atual.get('abertas') or []) > 1
        ramo = fl.ramo(n, etapa)  # depois da junção o ramo continua diferente de 0
        # pool: assume; tarefa já sua: o erro é inofensivo
        fl.rodar(['task', 'assume', str(n), '--thread', str(ramo), '-y'])
        if p.get('anexos'):  # atividade que exige anexo nela mesma: SOAP saveAndSendTask
            destino = p.get('destino') or destino_unico(fl, n, etapa)
            if not destino:
                r['erros'].append('%s: etapa com mais de uma saída; informe "destino" no passo com anexos' % onde)
                break
            ok_mov, msg = mover_com_anexo(fl.env, n, int(destino), p.get('campos'), p['anexos'],
                                          '%s · passo %d' % (marca, i), ramo)
        else:
            args = ['request', 'move', str(n), '--comment', '%s · passo %d' % (marca, i), '-y']
            if paralelo and atual['movimentos'].get(etapa) is not None:
                args += ['--movement', str(atual['movimentos'][etapa])]
            if p.get('destino'):
                args += ['--target-state', str(p['destino'])]
            if p.get('campos'):
                args += ['--fields-file', arquivo_campos(p['campos'])]
            rc, d, txt = fl.rodar(args)
            ok_mov, msg = rc == 0, txt
        if 'erroContem' in esperado:
            # falha esperada: conta como sucesso se a mensagem bater, e o cenário segue
            if not conferir_erro(esperado, ok_mov, msg, onde, r['checks']):
                r['erros'].append('%s: o movimento foi aceito, mas a suíte esperava erro; passos seguintes '
                                  'não executados' % onde)
                break
            print('  %s: movimento recusado, como esperado' % onde)
        elif not ok_mov:
            r['erros'].append('%s: movimento falhou: %s' % (onde, msg[-400:]))
            break
        time.sleep(1)
        atual, erro = fl.estado(n)
        if erro:
            r['erros'].append(erro)
        atual = aguardar(fl, n, esperado, atual)
        conferir(esperado, atual, onde, r['checks'])

    v = cen.get('verificar', {})
    if 'caminho' in v and atual:
        it = iter(atual['caminho'])
        ok = all(any(s == x for x in it) for s in v['caminho'])  # subsequência em ordem
        r['checks'].append({'onde': 'final', 'item': 'passa pelas etapas-chave, em ordem (o caminho real pode ter outras entre elas)', 'esperado': v['caminho'],
                            'observado': atual['caminho'], 'ok': ok})
    if v.get('naoPassaPor') and atual:
        for s in v['naoPassaPor']:
            r['checks'].append({'onde': 'final', 'item': 'não passa por %s' % s, 'esperado': False,
                                'observado': s in atual['caminho'], 'ok': s not in atual['caminho']})
    if v.get('historico'):
        linhas, erro_q = historico(fl, n)
        if erro_q:
            # consulta que falha não reprova em silêncio: vira erro do cenário (bloqueia os checks de histórico)
            r['erros'].append('histórico: consulta ao PROCESS_OBSERVATION falhou, checks de histórico não '
                              'conferidos: %s' % erro_q)
        for h in (v['historico'] if not erro_q else []):
            achou = [l for l in linhas
                     if ('etapa' not in h or str(l.get('NUM_SEQ')) == str(h['etapa']))
                     and h['contem'] in re.sub(r'<[^>]+>', '', str(l.get('OBS', '')))]
            if 'vezes' in h:
                r['checks'].append({'onde': 'histórico', 'item': '"%s" aparece %d vez(es)' % (h['contem'], h['vezes']),
                                    'esperado': h['vezes'], 'observado': len(achou), 'ok': len(achou) == h['vezes']})
            else:
                r['checks'].append({'onde': 'histórico', 'item': 'etapa %s contém "%s"' % (h.get('etapa', '*'), h['contem']),
                                    'esperado': True, 'observado': bool(achou), 'ok': bool(achou)})

    # campos do card: "campos" (igual), "camposContem" (trecho) e "capturar" numa consulta só
    cap = capturas(cen)
    nomes = list(dict.fromkeys(list(v.get('campos', {})) + list(v.get('camposContem', {})) + list(cap.values())))
    if nomes:
        linha, erro_c = ler_card(fl, suite, atual, nomes)
        if erro_c:
            r['erros'].append('campos do card: %s' % erro_c)
        else:
            for k, esperado in v.get('campos', {}).items():
                r['checks'].append({'onde': 'campos gravados', 'item': k, 'esperado': esperado,
                                    'observado': linha.get(k), 'ok': linha.get(k) == esperado})
            for k, trechos in v.get('camposContem', {}).items():
                for t in como_lista(trechos):
                    ok = contem(linha.get(k), t)
                    r['checks'].append({'onde': 'campos gravados', 'item': '%s contém "%s"' % (k, t), 'esperado': True,
                                        'observado': True if ok else linha.get(k), 'ok': ok})
            for apelido, campo in cap.items():
                r['capturados'][apelido] = linha.get(campo)
            vazios = [a for a, val in r['capturados'].items() if val in (None, '')]
            if vazios:
                r['erros'].append('capturar: campo(s) vazio(s) no card ao fim do cenário: %s' % ', '.join(vazios))

    falhou = r['erros'] or any(not c['ok'] for c in r['checks'])
    r['resultado'] = 'reprovado' if falhou else 'aprovado'
    if r['erros'] and not r['checks']:
        r['resultado'] = 'bloqueado'
    return r


def capturas(cen):
    """"capturar": ["codFornec"] ou {"apelido": "campoDoCard"} → {apelido: campo}."""
    c = cen.get('capturar') or {}
    return dict(c) if isinstance(c, dict) else dict((x, x) for x in como_lista(c))


def ler_card(fl, suite, atual, nomes):
    """Linha do card da solicitação (dataset do formulário, por documentid). Devolve (linha, erro)."""
    if not suite.get('datasetFormulario'):
        return {}, 'a suíte não tem "datasetFormulario"'
    if not atual or not atual.get('formRecordId'):
        return {}, 'a solicitação não tem formRecordId'
    rc, d, txt = fl.rodar(['dataset', 'query', suite['datasetFormulario'], '--constraint',
                           'documentid=%s' % atual['formRecordId'], '--fields', ','.join(['documentid'] + nomes)])
    if not d or not d.get('ok'):
        return {}, 'dataset query falhou: ' + txt[-300:]
    return ((d.get('data') or {}).get('rows') or [{}])[0] or {}, None


def ultima_solicitacao(fl):
    """Maior número de solicitação no servidor antes da rodada (a rodada cria de ultima+1 em diante)."""
    rc, d, txt = fl.rodar(['db', 'query', 'SELECT MAX(NUM_PROCES) ULTIMA FROM PROCES_WORKFLOW'])
    linhas = ((d or {}).get('data') or {}).get('rows') or []
    if not linhas:
        return None
    v = list(linhas[0].values())[0] if isinstance(linhas[0], dict) else linhas[0][0]
    return int(v) if v is not None else None


def montar_comando(gancho, valores):
    """Comando do gancho com {ultima}, {execucao}, {solicitacoes} substituídos (só números/ids)."""
    cmd = gancho['comando']
    if isinstance(cmd, list):
        cmd = ' '.join(c if c.startswith('~') else shlex.quote(c) for c in cmd)
    for k, v in valores.items():
        cmd = cmd.replace('{%s}' % k, str(v))
    return cmd


def iniciar_fundo(gancho, cmd, env, saida, execucao, i):
    """Gancho em paralelo: grupo de processos próprio, saída em arquivo; o PID volta para encerrar no fim."""
    os.makedirs(saida, exist_ok=True)
    log = os.path.join(saida, 'gancho-%s-antes%d.log' % (execucao, i))
    f = open(log, 'w', encoding='utf-8')
    p = subprocess.Popen(['/bin/bash', '-c', cmd], env=env, stdout=f, stderr=subprocess.STDOUT,
                         start_new_session=True)
    print('  antesDaRodada %d em paralelo (PID %d, log %s): %s' % (i, p.pid, log, gancho.get('descricao', cmd)))
    return {'proc': p, 'arquivo': f, 'log': log, 'descricao': gancho.get('descricao', cmd)}


def encerrar_fundo(fundos):
    """Encerra os ganchos em paralelo pelo PID do grupo (nunca por pgrep/padrão): TERM, 10 s, KILL."""
    for g in fundos:
        p = g['proc']
        if p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGTERM)
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait(timeout=10)
            except ProcessLookupError:
                pass
        g['arquivo'].close()
        print('  antesDaRodada encerrado (PID %d, código %s): %s' % (p.pid, p.returncode, g['descricao']))


def preparar_cenario(c, resultados_por_id, selecionados, valores, simular):
    """Decide se o cenário roda: pendente, dependência fora da seleção ou que não passou, variável sem
    valor, literal antigo. Devolve (cenario_substituido, None) ou (None, resultado_sem_rodar)."""
    base = {'id': c['id'], 'descricao': c.get('descricao', ''), 'solicitacao': None, 'checks': [], 'erros': []}
    motivo = pendente(c)
    if motivo:
        return None, dict(base, resultado='pendente', motivo=motivo)
    for d in como_lista(c.get('dependeDe')):
        if d not in selecionados:
            return None, dict(base, resultado='bloqueado', motivo='depende de %s, fora da seleção (--cenario)' % d)
        rd = resultados_por_id.get(d, {}).get('resultado')
        if rd == 'pendente':
            return None, dict(base, resultado='pendente', motivo='depende de %s, que está pendente' % d)
        if rd not in ('aprovado', 'simulado'):
            return None, dict(base, resultado='bloqueado', motivo='depende de %s, que terminou %s' % (d, rd))
    antigos = literais_antigos(dict((k, v) for k, v in c.items() if k != 'descricao'))
    if antigos:
        return None, dict(base, resultado='bloqueado',
                          motivo='literal escrito à mão (%s): troque por {{<cenário>.<campo>}} e "capturar" no '
                                 'cenário de origem' % ', '.join(antigos))
    faltando = []
    sub = substituir(c, valores, faltando)
    if faltando and not simular:
        return None, dict(base, resultado='bloqueado',
                          motivo='variáveis sem valor: %s' % ', '.join(sorted(set(faltando))))
    return sub, None


def cancelar_abertas(fl, resultados, suite, cancelar_todas):
    """"cancelarAoFim" (no cenário ou na suíte): cancela as solicitações DESTA rodada ainda abertas."""
    canceladas = []
    for r in resultados:
        if not r.get('solicitacao') or not (cancelar_todas or r.get('cancelarAoFim')):
            continue
        est, erro = fl.estado(r['solicitacao'])
        if not est or est.get('status') != 'OPEN':
            continue
        rc, d, txt = fl.rodar(['request', 'cancel', str(r['solicitacao']), '-y', '--comment',
                               '[TESTE %s] %s · cancelada ao fim da rodada (cancelarAoFim)' % (suite['execucao'], r['id'])])
        ok = rc == 0
        print('  cancelar %d (%s): %s' % (r['solicitacao'], r['id'], 'cancelada' if ok else 'FALHOU ' + txt[-300:]))
        canceladas.append({'solicitacao': r['solicitacao'], 'cenario': r['id'], 'ok': ok,
                           'mensagem': '' if ok else txt[-300:]})
    return canceladas


def main():
    args = sys.argv[1:]
    if not args or args[0].startswith('-'):
        print(__doc__)
        return 2
    caminho = args[0]
    filtro, saida, simular, ganchos, cancelar, semente = [], 'testes/resultados', False, True, True, None
    i = 1
    while i < len(args):
        if args[i] == '--cenario':
            filtro.append(args[i + 1]); i += 2
        elif args[i] == '--saida':
            saida = args[i + 1]; i += 2
        elif args[i] == '--simular':
            simular = True; i += 1
        elif args[i] == '--sem-ganchos':
            ganchos = False; i += 1
        elif args[i] == '--sem-cancelar':
            cancelar = False; i += 1
        elif args[i] == '--semente':
            semente = args[i + 1]; i += 2
        else:
            print('opção desconhecida: ' + args[i]); return 2
    suite = json.load(open(caminho, encoding='utf-8'))
    # até o segundo: rodadas (ou cenários rodados um a um) no mesmo minuto não se sobrescrevem
    suite.setdefault('execucao', time.strftime('%Y%m%d-%H%M%S'))
    srv = suite.get('servidor', {})
    fl = Fluig(carregar_env(srv.get('env')), srv.get('nome'))

    todos, erro_ordem = ordenar(suite.get('cenarios', []))
    if erro_ordem:
        print('ERRO na suíte: ' + erro_ordem)
        return 2
    desconhecidos = [f for f in filtro if f not in [c['id'] for c in todos]]
    if desconhecidos:
        print('cenário inexistente na suíte: %s' % ', '.join(desconhecidos))
        return 2
    cenarios = [c for c in todos if not filtro or c['id'] in filtro]
    selecionados = set(c['id'] for c in cenarios)

    # variáveis da rodada: CNPJ/CPF novos a cada rodada (a semente fica no resultado para repetir)
    semente = semente or suite['execucao']
    try:
        valores_suite = gerar_variaveis(suite.get('variaveis'), semente)
    except ValueError as e:
        print('ERRO na suíte: %s' % e)
        return 2
    print('ordem: %s' % ' → '.join(c['id'] for c in cenarios))
    if valores_suite:
        print('variáveis da rodada (semente %s): %s' % (semente, json.dumps(valores_suite, ensure_ascii=False)))

    if not simular:
        # Trava de ambiente: só roda em servidor marcado como não produtivo no fluigcli
        rc, d, txt = fl.rodar(['server', 'list'])
        servidores = (d or {}).get('data', {}).get('servers', []) if d else []
        alvo = next((s for s in servidores if s.get('name') == srv.get('nome')), None)
        amb = (alvo or {}).get('env') or ''
        if amb in ('', 'prod', 'producao', 'production'):
            print('ABORTADO: o servidor "%s" está marcado como "%s" no fluigcli. A camada 1 só roda em '
                  'servidor não produtivo (ex.: fluigcli server update %s --env hml).'
                  % (srv.get('nome'), amb or 'sem ambiente', srv.get('nome')))
            return 2
        print('servidor %s (%s) — ambiente não produtivo, execução autorizada' % (srv.get('nome'), amb))

    antes = suite.get('antesDaRodada', []) if ganchos else []
    depois = suite.get('depoisDaRodada', []) if ganchos else []
    valores = {'execucao': suite['execucao'], 'ultima': '<ultima>', 'solicitacoes': ''}
    if not simular and (antes or depois):
        ultima = ultima_solicitacao(fl)
        if ultima is None:
            print('ABORTADO: não consegui ler a última solicitação (PROCES_WORKFLOW) para os ganchos da rodada')
            return 2
        valores['ultima'] = ultima
        print('última solicitação antes da rodada: %d' % ultima)

    variaveis = dict(valores_suite)  # + "<cenário>.<campo>" capturados ao longo da rodada
    resultados, por_id, fundos, rodada = [], {}, [], {'antes': [], 'depois': []}
    try:
        for i, g in enumerate(antes, 1):
            cmd = montar_comando(g, valores)
            if simular:
                print('  antesDaRodada %d%s: %s' % (i, ' (em paralelo)' if g.get('fundo') else '', cmd))
            elif g.get('fundo'):
                fundos.append(iniciar_fundo(g, cmd, fl.env, saida, suite['execucao'], i))
                rodada['antes'].append({'comando': cmd, 'fundo': True, 'pid': fundos[-1]['proc'].pid,
                                        'log': fundos[-1]['log']})
            else:
                p = subprocess.run(['/bin/bash', '-c', cmd], env=fl.env, capture_output=True, text=True,
                                   timeout=float(g.get('tempoLimite') or 300))
                print('  antesDaRodada %d (código %d): %s' % (i, p.returncode, g.get('descricao', cmd)))
                rodada['antes'].append({'comando': cmd, 'codigo': p.returncode,
                                        'saida': ((p.stdout or '') + (p.stderr or ''))[-2000:]})
                if p.returncode != 0:
                    print('ABORTADO: antesDaRodada %d terminou com código %d' % (i, p.returncode))
                    print(((p.stdout or '') + (p.stderr or ''))[-1000:])
                    return 2
        if fundos:
            time.sleep(float(antes[0].get('esperarInicio') or 2))  # o laço em paralelo sobe antes do 1º cenário

        for c in cenarios:
            print('== %s — %s' % (c['id'], c.get('descricao', '')))
            sub, sem_rodar = preparar_cenario(c, por_id, selecionados, variaveis, simular)
            if sem_rodar:
                r = sem_rodar
                print('  → %s: %s' % (r['resultado'], r['motivo']))
            else:
                r = executar_cenario(fl, suite, sub, simular)
                r['cancelarAoFim'] = bool(c.get('cancelarAoFim'))
                if r.get('solicitacao'):
                    variaveis['%s.solicitacao' % c['id']] = r['solicitacao']
                for k, val in (r.get('capturados') or {}).items():
                    variaveis['%s.%s' % (c['id'], k)] = val
                for ch in r['checks']:
                    print('  %s %s · %s: esperado %s, observado %s' % ('OK ' if ch['ok'] else 'XX ', ch['onde'], ch['item'],
                                                                      json.dumps(ch['esperado'], ensure_ascii=False),
                                                                      json.dumps(ch['observado'], ensure_ascii=False)))
                for e in r['erros']:
                    print('  ERRO ' + e)
                if r.get('capturados'):
                    print('  capturado: %s' % json.dumps(r['capturados'], ensure_ascii=False))
                print('  → %s' % r['resultado'])
            resultados.append(r)
            por_id[c['id']] = r
    finally:
        encerrar_fundo(fundos)  # nada da rodada fica vivo, nem com erro ou Ctrl-C

    canceladas = []
    if not simular and cancelar:
        canceladas = cancelar_abertas(fl, resultados, suite, suite.get('cancelarAoFim') is True)
    elif simular:
        marcadas = [r['id'] for r in resultados if r.get('cancelarAoFim')]
        if suite.get('cancelarAoFim') is True or marcadas:
            print('  ao fim: cancelar as abertas de %s' % ('todos os cenários' if suite.get('cancelarAoFim') is True
                                                          else ', '.join(marcadas)))

    valores['solicitacoes'] = ' '.join(str(r['solicitacao']) for r in resultados if r.get('solicitacao'))
    depois_falhou = False
    for i, g in enumerate(depois, 1):
        cmd = montar_comando(g, valores)
        if simular:
            print('  depoisDaRodada %d: %s' % (i, cmd))
            continue
        try:
            p = subprocess.run(['/bin/bash', '-c', cmd], env=fl.env, capture_output=True, text=True,
                               timeout=float(g.get('tempoLimite') or 300))
            codigo, texto = p.returncode, (p.stdout or '') + (p.stderr or '')
        except subprocess.TimeoutExpired:
            codigo, texto = 'tempo esgotado', ''
        print('  depoisDaRodada %d (código %s): %s' % (i, codigo, g.get('descricao', cmd)))
        if texto.strip():
            print('    ' + texto.strip()[-1500:].replace('\n', '\n    '))
        rodada['depois'].append({'comando': cmd, 'codigo': codigo, 'saida': texto[-2000:]})
        depois_falhou = depois_falhou or codigo != 0

    placar = {}
    for r in resultados:
        placar[r['resultado']] = placar.get(r['resultado'], 0) + 1
    if simular:
        print('\nplacar (simulação): %s' % json.dumps(placar, ensure_ascii=False))
        return 0

    # Solicitações da rodada ainda abertas: nada fica esquecido no meio do fluxo
    abertas = []
    for r in resultados:
        if r.get('solicitacao'):
            est, erro = fl.estado(r['solicitacao'])
            r['final'] = {'status': est and est.get('status'), 'etapa': est and est.get('etapa')}
            if est and est.get('status') == 'OPEN':
                abertas.append('%d (%s) na etapa %s' % (r['solicitacao'], r['id'], est.get('etapa')))
    print('\nabertas: %s' % ('; '.join(abertas) if abertas else 'nenhuma'))
    if canceladas:
        print('canceladas: %s' % '; '.join('%d (%s)%s' % (c['solicitacao'], c['cenario'], '' if c['ok'] else ' FALHOU')
                                           for c in canceladas))
    os.makedirs(saida, exist_ok=True)
    sufixo = ('-' + re.sub(r'\W+', '_', '_'.join(filtro))[:60]) if filtro else ''
    destino = os.path.join(saida, 'fluxo-%s-%s%s.json' % (re.sub(r'\W+', '_', suite['processo'])[:40],
                                                         suite['execucao'], sufixo))
    if os.path.exists(destino):  # mesma execucao fixada na suíte: não sobrescreve
        destino = destino[:-5] + time.strftime('-%H%M%S') + '.json'
    json.dump({'execucao': suite['execucao'], 'processo': suite['processo'], 'servidor': srv.get('nome'),
               'semente': semente, 'ordem': [c['id'] for c in cenarios], 'variaveis': variaveis,
               'ultimaAntesDaRodada': valores['ultima'] if isinstance(valores['ultima'], int) else None, 'rodada': rodada,
               'abertas': abertas, 'canceladas': canceladas, 'cenarios': resultados},
              open(destino, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('\nplacar: %s · resultado em %s' % (json.dumps(placar, ensure_ascii=False), destino))
    if depois_falhou:
        print('ATENÇÃO: algum depoisDaRodada terminou com código diferente de 0 (ver acima)')
    falhou_cancelar = any(not c['ok'] for c in canceladas)
    if falhou_cancelar:
        print('ATENÇÃO: algum cancelamento ao fim falhou (ver acima)')
    # pendente não reprova a rodada; bloqueado e reprovado sim
    ok = all(r['resultado'] in ('aprovado', 'pendente') for r in resultados)
    return 0 if ok and not depois_falhou and not falhou_cancelar else 1


if __name__ == '__main__':
    sys.exit(main())
