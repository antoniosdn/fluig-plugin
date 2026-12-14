#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Teste do próprio plugin para os scripts da skill fluig-teste (não fala com servidor nenhum).

  python3 skills/fluig-teste/testes/testar_runner.py        (de qualquer pasta)

- funções de suite_comum.py (CNPJ/CPF, variáveis, ordem, texto);
- camada 1 de ponta a ponta contra o fluigcli FALSO (fluigcli_falso.py), com a suíte
  exemplos/testes/exemplo-dependencias.json: dependeDe/depois, capturar, variáveis novas a cada
  rodada, preparo, erroContem, camposContem, pendente e cancelarAoFim;
- camada 2 com o formulário de exemplo em headless (pulada se não houver Brave/Chrome ou os assets
  do Fluig em ~/.cache/fluig-teste/assets): blur, textoVisivel/Ausente, toast, valores, datasets por
  constraint, pendente e dependeDe com --variaveis.
"""
import glob
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True  # não deixa __pycache__ na pasta do plugin
AQUI = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(AQUI)
SCRIPTS = os.path.join(SKILL, 'scripts')
EXEMPLOS = os.path.join(SKILL, 'exemplos')
SUITE = os.path.join('testes', 'exemplo-dependencias.json')  # relativo a EXEMPLOS (raiz do "projeto")
sys.path.insert(0, SCRIPTS)
import suite_comum as sc  # noqa: E402
import testar_formulario as tf  # noqa: E402


def ler_json(caminho):
    with open(caminho, encoding='utf-8') as f:
        return json.load(f)


class TestSuiteComum(unittest.TestCase):
    def test_documentos_validos_e_novos(self):
        rnd = random.Random(1)
        cnpjs = set(sc.gerar_cnpj(rnd) for _ in range(200))
        self.assertTrue(all(sc.cnpj_valido(c) for c in cnpjs))
        self.assertGreater(len(cnpjs), 190)
        self.assertTrue(all(sc.cpf_valido(sc.gerar_cpf(rnd)) for _ in range(200)))
        self.assertTrue(sc.cnpj_valido('11.222.333/0001-81'))
        self.assertFalse(sc.cnpj_valido('11.222.333/0001-82'))
        self.assertTrue(sc.cpf_valido('529.982.247-25'))

    def test_variaveis_por_rodada(self):
        defs = {'a': {'gerar': 'cnpj'}, 'f': {'gerar': 'cnpj', 'raiz': 'a', 'filial': '0002'},
                'p': {'gerar': 'cpf'}, 'fixo': 'TST002'}
        r1, r2 = sc.gerar_variaveis(defs, 'rodada-1'), sc.gerar_variaveis(defs, 'rodada-2')
        self.assertNotEqual(r1['a'], r2['a'])
        self.assertEqual(r1, sc.gerar_variaveis(defs, 'rodada-1'))  # a semente repete a rodada
        self.assertEqual(r1['f'][:8], r1['a'][:8])
        self.assertEqual(r1['f'][8:12], '0002')
        self.assertTrue(sc.cnpj_valido(r1['f']))
        self.assertEqual(r1['fixo'], 'TST002')

    def test_substituir(self):
        falta = []
        v = {'doc': '11222333000181', 'C11.codFornec': 'F0001', 'C4a.solicitacao': 1234}
        o = sc.substituir({'x': '{{doc|formatado}}', 'y': '{{C11.codFornec}}', 'n': '{{C4a.solicitacao}}',
                           't': 'nº {{C4a.solicitacao}}', 'r': '{{doc|raiz}}', 'z': '{{C12.codFornec}}'}, v, falta)
        self.assertEqual(o['x'], '11.222.333/0001-81')
        self.assertEqual(o['y'], 'F0001')
        self.assertEqual(o['n'], 1234)
        self.assertEqual(o['t'], 'nº 1234')
        self.assertEqual(o['r'], '11222333')
        self.assertEqual(falta, ['{{C12.codFornec}}'])
        self.assertEqual(sc.literais_antigos({'codFornec': '<codFornec do C11>'}), ['<codFornec do C11>'])

    def test_ordem(self):
        suite = ler_json(os.path.join(EXEMPLOS, SUITE))
        ordem, erro = sc.ordenar(suite['cenarios'])
        self.assertIsNone(erro)
        ids = [c['id'] for c in ordem]
        self.assertLess(ids.index('inclusao'), ids.index('atualizacao'))
        self.assertLess(ids.index('aberta'), ids.index('duplicada'))
        _, erro = sc.ordenar([{'id': 'a', 'dependeDe': 'b'}, {'id': 'b', 'dependeDe': 'a'}])
        self.assertIn('circular', erro)
        _, erro = sc.ordenar([{'id': 'a', 'dependeDe': 'x'}])
        self.assertIn('não existe', erro)

    def test_texto(self):
        self.assertTrue(sc.contem('<b>Cadastro incompleto</b>: Município não informado', 'municipio'))
        self.assertFalse(sc.contem('Cadastro completo', 'incompleto'))


class TestCamadas(unittest.TestCase):
    """Camada 1 contra o fluigcli falso e camada 2 em headless, com a suíte de exemplo."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix='fluig-teste-plugin-')
        binario = os.path.join(cls.tmp, 'bin')
        os.makedirs(binario)
        falso = os.path.join(binario, 'fluigcli')
        with open(falso, 'w') as f:
            f.write('#!/bin/sh\nexec "%s" "%s" "$@"\n' % (sys.executable, os.path.join(AQUI, 'fluigcli_falso.py')))
        os.chmod(falso, 0o755)
        cls.env = dict(os.environ, PATH=binario + os.pathsep + os.environ.get('PATH', ''),
                       FLUIG_FALSO_ESTADO=os.path.join(cls.tmp, 'estado.json'), FLUIG_FALSO_DIR=AQUI,
                       PYTHONDONTWRITEBYTECODE='1')
        cls.saida = os.path.join(cls.tmp, 'resultados')

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def rodar(self, script, *args):
        p = subprocess.run([sys.executable, os.path.join(SCRIPTS, script), SUITE, '--saida', self.saida] + list(args),
                           cwd=EXEMPLOS, env=self.env, capture_output=True, text=True, timeout=600)
        return p.returncode, p.stdout + p.stderr

    def ultimo(self, padrao):
        return ler_json(sorted(glob.glob(os.path.join(self.saida, padrao)), key=os.path.getmtime)[-1])

    def test_1_camada1_duas_rodadas(self):
        docs = []
        for rodada in (1, 2):  # a 2a rodada só passa porque os documentos são novos
            rc, txt = self.rodar('executar_fluxo.py', '--semente', 'r%d' % rodada)
            self.assertEqual(rc, 0, txt)
            res = self.ultimo('fluxo-*.json')
            por = dict((c['id'], c) for c in res['cenarios'])
            self.assertEqual(por['receita']['resultado'], 'pendente')
            for k, c in por.items():
                if k != 'receita':
                    self.assertEqual(c['resultado'], 'aprovado', '%s: %s' % (k, json.dumps(c, ensure_ascii=False)[:800]))
            self.assertLess(res['ordem'].index('inclusao'), res['ordem'].index('atualizacao'))
            self.assertTrue(res['variaveis']['inclusao.codFornec'].startswith('F'))
            erro = [ch for ch in por['atualizacao']['checks'] if 'mensagem de erro' in ch['item']]
            self.assertEqual(len(erro), 2)
            self.assertTrue(all(ch['ok'] for ch in erro))
            self.assertEqual(por['atualizacao']['preparo'][0]['codigo'], 0)
            self.assertEqual([c['cenario'] for c in res['canceladas']], ['aberta'])
            self.assertEqual(res['abertas'], [])
            docs.append(res['variaveis']['cnpjNovo'])
        self.assertNotEqual(docs[0], docs[1])
        estado = ler_json(self.env['FLUIG_FALSO_ESTADO'])
        # o literal {{...}} nunca chega ao servidor
        self.assertFalse(any('{{' in json.dumps(s['card']) for s in estado['solicitacoes'].values()))

    def test_2_camada1_dependencia_fora_da_selecao(self):
        rc, txt = self.rodar('executar_fluxo.py', '--cenario', 'atualizacao')
        self.assertEqual(rc, 1, txt)
        c = self.ultimo('fluxo-*atualizacao*.json')['cenarios'][0]
        self.assertEqual(c['resultado'], 'bloqueado')
        self.assertIn('fora da seleção', c['motivo'])

    def test_3_camada1_simular(self):
        rc, txt = self.rodar('executar_fluxo.py', '--simular')
        self.assertEqual(rc, 0, txt)
        self.assertIn('preparo 1: SQL em fornecedores', txt)
        self.assertIn('ao fim: cancelar as abertas de aberta', txt)

    def test_4_camada2(self):
        navegador = next((n for n in tf.NAVEGADORES if os.path.exists(n)), None)
        assets = all(os.path.exists(os.path.join(tf.ASSETS, n)) for n in set(tf.MAPA.values()))
        if not navegador or not assets:
            self.skipTest('sem Brave/Chrome ou sem os assets do Fluig em %s' % tf.ASSETS)
        rc, txt = self.rodar('testar_formulario.py')
        self.assertEqual(rc, 1, txt)  # depois-da-inclusao bloqueado sem --variaveis
        por = dict((c['id'], c) for c in self.ultimo('formulario-*.json')['casos'])
        self.assertEqual(por['depois-da-inclusao']['resultado'], 'bloqueado')
        self.assertEqual(por['futuro']['resultado'], 'pendente')
        for k in ('doc-invalido', 'doc-existente', 'doc-novo', 'doc-vazio-toast'):
            self.assertEqual(por[k]['resultado'], 'aprovado', '%s: %s' % (k, json.dumps(por[k]['checks'], ensure_ascii=False)))
        # com o resultado da camada 1, o caso dependente roda e lê o código capturado
        rc, txt = self.rodar('executar_fluxo.py', '--cenario', 'inclusao')
        self.assertEqual(rc, 0, txt)
        fluxo = sorted(glob.glob(os.path.join(self.saida, 'fluxo-*inclusao*.json')), key=os.path.getmtime)[-1]
        rc, txt = self.rodar('testar_formulario.py', '--variaveis', fluxo, '--caso', 'depois-da-inclusao',
                             '--caso', 'doc-novo')
        self.assertEqual(rc, 0, txt)


if __name__ == '__main__':
    unittest.main(verbosity=2)
