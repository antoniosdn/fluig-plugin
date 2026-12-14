# Exemplo da skill fluig-teste — cenários encadeados

`testes/exemplo-dependencias.json` é uma suíte pequena com tudo o que o `formato-suite.md` descreve
em "Cenários encadeados": `dependeDe`/`depois` (fora de ordem de propósito), `capturar` e
`{{inclusao.codFornec}}`, CNPJ/CPF novos a cada rodada (`variaveis`), `preparo` no banco,
`erroContem`, `camposContem`, `pendente`, `cancelarAoFim` e, na camada 2, `blur`, `disparar`,
`textoVisivel`/`textoAusente`, `toast`, `valores`, datasets por constraint e `dependeDe` com
`--variaveis`.

Ela não roda contra Fluig nenhum: o teste do plugin põe um `fluigcli` falso no PATH
(`../testes/fluigcli_falso.py`), que simula um cadastro de fornecedor em um arquivo JSON.

```bash
python3 skills/fluig-teste/testes/testar_runner.py
```

A camada 2 do teste usa Brave/Chrome e os assets do Fluig já baixados em
`~/.cache/fluig-teste/assets/`; sem eles, o teste dela é pulado.
