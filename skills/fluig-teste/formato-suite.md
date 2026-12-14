# Formato da suíte de testes Fluig (`testes/<processo>.json`)

Uma suíte por processo, versionada no projeto do cliente, em `testes/<processo>.json`.

```jsonc
{
  "processo": "reembolso - Solicitação de Reembolso",   // processId exato no servidor
  "versao": 3,                                           // versão levantada (informativo)
  "descricao": "...",
  "servidor": { "nome": "meu-servidor-hml", "env": ".fluigcli/hml.env" },
  //   nome: o "server" que o fluigcli responde; o script ABORTA se for outro
  //   env:  arquivo com FLUIG_HOST / FLUIGCLI_SERVER / credencial (relativo à raiz do projeto)
  "datasetFormulario": "Reembolso",   // datasetName do formulário (para conferir campos gravados)
  "camposBase": { "campo": "valor", "filho___1": "valor" },  // campos comuns a todos os cenários
  "variaveis": {                      // opcional: gerados de novo A CADA RODADA (ver "Cenários encadeados")
    "cnpjNovo":   { "gerar": "cnpj" },                                   // CNPJ válido e novo
    "cnpjFilial": { "gerar": "cnpj", "raiz": "cnpjNovo", "filial": "0002" }, // mesma raiz, outra loja
    "cpfNovo":    { "gerar": "cpf" },
    "codFixo":    "TST002"                                               // literal
  },
  "bancos": {                         // opcional: onde roda o SQL do "preparo" (o SQL vai pelo stdin)
    "protheus": { "comando": "~/.protheus/venv-mssql/bin/python ~/.protheus/mssql_query.py protheus",
                  "naoProdutivo": true }   // obrigatório: sem ele (ou com "prod" no nome/comando) o preparo não roda
  },
  "bancoPadrao": "protheus",          // opcional quando há um banco só
  "cancelarAoFim": false,             // true: cancela no fim TODAS as solicitações da rodada ainda abertas
  "anexos": ["testes/anexos/documento-teste.pdf"],           // opcional: anexados no início (também por cenário)

  "antesDaRodada": [                  // opcional: roda antes do 1º cenário da camada 1 (o script executa)
    { "descricao": "aprova os pedidos da faixa da rodada e retoma a tarefa 5",
      "comando": "~/.protheus/venv-mssql/bin/python testes/x_preparo.py aprovar {ultima} 90",
      "fundo": true,                  // em paralelo; o script guarda o PID e ENCERRA o grupo no fim (TERM → KILL)
      "esperarInicio": 2 }            // segundos antes do 1º cenário (padrão 2)
  ],
  "depoisDaRodada": [                 // opcional: roda depois do último cenário; código ≠ 0 → saída 1 e aviso
    { "descricao": "lista as solicitações da faixa ainda abertas",
      "comando": "~/.protheus/venv-mssql/bin/python testes/x_preparo.py pendentes {ultima}",
      "tempoLimite": 120 }            // segundos (padrão 300; vale também para antesDaRodada sem "fundo")
  ],
  //   comando: texto (bash -c) ou lista; roda na raiz do projeto com as variáveis do .env da suíte.
  //   {ultima} = maior NUM_PROCES antes da rodada (a rodada cria de {ultima}+1 em diante);
  //   {execucao} = id da rodada; {solicitacoes} = números criados (só no depoisDaRodada).
  //   antesDaRodada sem "fundo" que termina com código ≠ 0 aborta a rodada. --sem-ganchos pula os dois.

  "tela": {                           // CAMADA 3 — caminho feliz pela tela (roteiro: camada3-tela.md)
    "descricao": "prestador já cadastrado, aprovado, até a conclusão",
    "passos": [                        // o que preencher/conferir em cada etapa, para a sessão principal seguir
      { "etapa": 0, "preencher": "primeirasol=Não; Empresa=ASCENDRA (zoom); ...", "conferir": "cabeçalho preenchido; data do pagamento 10/25" },
      { "etapa": 4, "enviarVazio": "cobra só Deliberação", "preencher": "Aprovado", "conferir": "Cadastro do prestador riscada" },
      { "etapa": 21, "anexo": true }
    ],
    "fim": 18
  },

  "cenarios": [                        // CAMADA 1 — fluxo pela API (cria solicitações!)
    {
      "id": "caminho-feliz",
      "descricao": "...",
      "dependeDe": ["outro-id"],       // opcional: roda depois deles, só se passaram, e lê o que capturaram
      "depois": ["mais-um"],           // opcional: esses rodam depois deste (só ordem)
      "pendente": "motivo",            // opcional: não roda; sai no relatório como pendente
      "preparo": ["UPDATE ... WHERE x = '{{cnpjNovo}}'"],   // opcional: antes do início (ver abaixo)
      "cancelarAoFim": true,           // opcional: se terminar aberta, o script cancela no fim da rodada
      "capturar": ["codFornec", "lojaFornec"],              // opcional: campos do card lidos no fim → {{caminho-feliz.codFornec}}
      "campos": { },                   // sobrepõe camposBase no início
      "inicio": { "esperado": { "etapa": 5 } },
      "passos": [
        {
          "etapa": 5,                  // onde a solicitação deve estar antes do passo
          "destino": 65,               // --target-state (saída escolhida pelo usuário); omitir = fluxo do diagrama
          "campos": { "ObsGestorSol": "..." },
          "esperado": { "etapa": 26 }  // e/ou "status": "OPEN" | "FINALIZED" | "CANCELED"
          // "erroContem": ["texto", ...] → o movimento DEVE ser recusado e a mensagem conter cada texto;
          //   conta como sucesso e o cenário segue no próximo passo (etapa/status ainda são conferidos)
          // "anexos": ["testes/anexos/x.pdf"] → atividade que exige anexo nela mesma: o passo vai pelo
          //   SOAP saveAndSendTask (anexa e envia; destino = "destino" ou a única saída da etapa).
          //   Precisa de FLUIG_HOST, FLUIG_USER e FLUIGCLI_PASSWORD no .env da suíte.
          // "aguardar": 90 → consulta a cada 3 s até etapa/status baterem (tarefa de serviço em segundo plano)
        }
      ],
      "verificar": {
        "caminho": [4, 5, 26, 46, 37], // subsequência em ordem das etapas percorridas
        "naoPassaPor": [14, 52],
        "historico": [{ "etapa": 5, "contem": "APROVADO" }, { "contem": "classificada", "vezes": 1 }],  // texto sem HTML; "vezes" exige a contagem exata
        "campos": { "validado": "validadoSIM" },              // valor gravado no card (igual)
        "camposContem": { "motivo": "em andamento", "obs": ["trecho 1", "trecho 2"] }  // trecho do valor
      }
    }
  ],

  "formulario": {                      // CAMADA 2 — tela em headless (não toca o servidor)
    "pasta": "forms/Reembolso",
    "html": "Reembolso.html",
    "emailUsuario": "...",             // WCMAPI.userEmail simulado
    "datasets": {                      // respostas de DatasetFactory (padrão: vazio); um caso pode ter as suas
      "ds_x": [ { "COL": "v" } ],      //   lista: a mesma resposta para qualquer constraint
      "ds_y": { "respostas": [ { "quando": { "cgc": "11222333000181" }, "linhas": [ { "STATUS": "ENCONTRADO" } ] } ],
                "padrao": [ { "STATUS": "NAO_ENCONTRADO" } ] }   // por constraint (1ª que bate, como texto)
    },
    "scriptsLocais": {                 // opcional: biblioteca do servidor servida de uma cópia do projeto
      "/widget_code_repository/resources/js/widget_code_repository.js": "forms/X/widget_code_repository.js"
    },                                 //   (sem isso o <script src="/..."> some e o ready pode quebrar)
    "globais": { "currentUser": "joao", "tarefaatual": "$atividade" },  // opcional: variáveis que o displayFields injeta
    //   "$atividade" vira o número da atividade de cada caso; um caso pode ter "globais" próprias (sobrepõem)
    //   (o simulador já define currentTask, modForm, formMode = modForm e currentUser = 'teste')
    "casos": [
      {
        "id": "gestor-obs-reprovar",
        "atividade": 5,                // currentTask simulado
        "modo": "MOD",                 // modForm (ADD/MOD/VIEW)
        "valores": { "#campo": "valor" },   // preenchidos antes do document.ready
        "marcar": ["#radioOuCheckbox"],
        "blur": ["#cnpj"],             // depois do document.ready: foco + blur (ex.: identificação no blur)
        "disparar": [ { "seletor": "#tipo", "evento": "change" } ],   // outros eventos, em ordem
        "datasets": { },               // sobrepõe os datasets do formulário neste caso
        "dependeDe": "C12a",           // cenário da camada 1: só roda com --variaveis <fluxo-*.json> em que ele passou
        "pendente": "motivo",          // não roda
        "esperado": {
          "card": "Aprovação do gestor",                    // título do card da ajuda
          "etapas": { "Aprovação do gestor": "atual" },     // feita|atual|pendente|pulada|reprovada
          "paineisVisiveis": ["#formGestorSol"],
          "paineisOcultos": ["#formValidarReembolso"],
          "somenteLeitura": { "#ObsGestorSol": false },
          "visiveis": ["#div_x"], "ocultos": ["#div_y"],
          "textoVisivel": ["CNPJ/CPF inválido"],   // texto na parte visível da página (innerText)
          "textoAusente": ["já cadastrado"],
          "toast": "Você selecionou um tipo",       // FLUIGC.toast / FLUIGC.message (texto ou lista)
          "valores": { "#tipoOperacao": "A" }       // .val() do campo depois dos eventos
        },
        "envios": [                    // beforeSendValidate(de, para)
          { "de": 5, "para": 12, "espera": "erro", "contem": ["Observação"] },
          { "de": 5, "para": 65, "antes": { "#ObsGestorSol": "ok" }, "naoContem": ["Observação"] }
          // "espera": "ok" exige nenhuma mensagem; sem "espera", só contem/naoContem são conferidos
        ]
      }
    ]
  }
}
```

## Cenários encadeados (dependeDe, capturar, variáveis, preparo)

Um cenário pode usar o que outro gerou na mesma rodada. Exemplo (caso real: inclusão de fornecedor
seguida de atualizações do mesmo fornecedor):

```jsonc
"variaveis": { "cnpjC11": { "gerar": "cnpj" } },
"cenarios": [
  { "id": "C11", "campos": { "cnpjCadFornec": "{{cnpjC11}}", "tipoOperacao": "I" },
    "passos": [ ... ], "capturar": ["codFornec", "lojaFornec"] },
  { "id": "C12a", "dependeDe": "C11",
    "campos": { "cnpjCadFornec": "{{cnpjC11}}", "codFornec": "{{C11.codFornec}}", "tipoOperacao": "A" } },
  { "id": "C14", "dependeDe": ["C11", "C12b"],
    "preparo": ["UPDATE sa2990 SET a2_mun = ' ' WHERE a2_cgc = '{{cnpjC11}}' AND d_e_l_e_t_ = ' '"],
    "passos": [ { "etapa": 13, "campos": { ... },
                  "esperado": { "etapa": 13, "erroContem": ["Cadastro do fornecedor incompleto", "Municipio"] } },
                ... ] }
]
```

- **Ordem:** `dependeDe` e `depois` montam a ordem; fora isso vale a ordem da suíte. Ciclo ou id
  inexistente → o script para com erro antes de rodar (código 2). A linha `ordem:` mostra a ordem.
- **Dependência que não passou** (reprovado, bloqueado) → o dependente fica `bloqueado`, sem rodar.
  Dependência `pendente` → o dependente fica `pendente`. Dependência fora do `--cenario` → `bloqueado`.
- **`{{...}}`** vale em qualquer texto do cenário (campos, passos, verificar, preparo) e dos casos da
  camada 2: `{{nome}}` (variável), `{{C11.codFornec}}` (capturado), `{{C4a.solicitacao}}` (número da
  solicitação, sempre disponível). Filtros: `|formatado` (máscara de CNPJ/CPF), `|digitos`, `|raiz`.
  Variável sem valor → o cenário fica `bloqueado` e nada é enviado ao servidor. Literal escrito à mão
  como `'<codFornec do C11>'` também bloqueia o cenário, com o aviso para trocar por `{{C11.codFornec}}`.
- **`capturar`** lê os campos do card (`datasetFormulario`) no fim do cenário; campo vazio vira erro.
- **`variaveis`** geram CNPJ/CPF válidos **novos a cada rodada** (cada documento só se inclui uma vez).
  O resultado guarda a `semente`; `--semente <s>` repete os mesmos documentos. Documento que precisa
  existir antes (fornecedor de fixture) continua literal.
- **`preparo`** roda antes do início do cenário, depois da troca de `{{...}}`: texto ou `{"sql", "banco"}`
  vão ao `comando` do banco pelo stdin; `{"comando": "..."}` roda no bash (raiz do projeto, com o
  `.env` da suíte). Só roda em servidor não produtivo (a camada 1 já aborta em `prod`) e com banco
  `"naoProdutivo": true`. Código ≠ 0 → cenário `bloqueado`. Saída no resultado (`preparo`).
- **`erroContem`** (no `esperado` de um passo ou do `inicio`): o movimento precisa falhar e a
  mensagem conter cada texto. A comparação ignora acento, maiúsculas e HTML (`Municipio` casa com
  `Município`). Movimento aceito → check reprovado e o cenário para. Vale para a resposta do
  movimento (evento síncrono: `beforeTaskSave`, `validateForm`); erro de tarefa de serviço em segundo
  plano se confere pelo `historico` e pela etapa.
- **`camposContem`**: o valor gravado contém o trecho (mesma comparação do `erroContem`).
- **`pendente`**: o cenário não roda e não reprova a rodada (placar `pendente`).
- **`cancelarAoFim`** (no cenário, ou `true` na suíte para todos): no fim da rodada, antes do
  `depoisDaRodada`, o script cancela (`fluigcli request cancel`) as solicitações **desta rodada** ainda
  abertas, com a marca `[TESTE <execucao>]` no comentário. Ex.: a solicitação que fica aberta para o
  cenário seguinte cair na regra de "solicitação em andamento". `--sem-cancelar` mantém abertas.
- **Camada 2 e a camada 1:** caso com `dependeDe` num cenário só roda com
  `testar_formulario.py ... --variaveis testes/resultados/fluxo-<...>.json` em que o cenário passou;
  os `{{...}}` do caso leem as variáveis e os capturados desse arquivo.

Exemplo completo e testado: `exemplos/testes/exemplo-dependencias.json` (roda contra o fluigcli
falso de `testes/fluigcli_falso.py`; `python3 testes/testar_runner.py`).

## Regras para escrever cenários

- Atividades, gateways e condições vêm do **servidor** (`processState`, `LINK_PROCES`,
  `ESTADO_PROCES_COND`), nunca de suposição. Aprovação sem gateway (o usuário escolhe a saída no
  envio) usa `destino`; gateway com condição decide sozinho pelos `campos`.
- Um cenário por final diferente: caminho feliz, cada reprovação, cada desvio por valor/flag,
  cada devolução.
- Na camada 1 os eventos do formulário não rodam (`displayFields`, `validateForm`,
  `beforeSendValidate`): os `campos` precisam trazer tudo o que os gateways e scripts leem.
  Validação de tela é a camada 2.
- Na camada 2, campos que vêm de zoom/autocomplete não existem no headless: use `contem` /
  `naoContem` para a regra testada, em vez de `"espera": "ok"`, quando houver outros obrigatórios.
- Na camada 2, os `valores` são postos antes do `document.ready`: os handlers de `blur`/`change` ainda
  não existem. Regra que roda num evento (ex.: identificação do CNPJ no blur) precisa de `"blur"` ou
  `"disparar"` no caso, e de `datasets` simulados com as respostas que ela consulta (o resultado
  guarda em `bruto.consultas` cada dataset e constraint chamados, para montar a simulação).
- Tarefa de serviço roda em segundo plano (o `request move` volta antes dela terminar): no passo
  que entra nela, use `"aguardar": <segundos>` no `esperado` (também vale em `inicio.esperado`).
- **Gateway paralelo**: um passo por tarefa aberta, na ordem em que o teste quer concluí-las, cada um
  com a `etapa` da sua tarefa; até a junção o `esperado` é `{"status": "OPEN"}` (as outras tarefas
  continuam abertas), e o passo que fecha o último ramo espera a etapa seguinte à junção. O script
  escolhe a tarefa aberta pela `etapa`, lê o ramo em `HISTOR_PROCES.NUM_SEQ_THREAD` (`task assume
  --thread`, `threadSequence` do SOAP) e passa `--movement` ao `request move`. Exemplo:
  ```jsonc
  { "etapa": 95, "destino": 41, "esperado": { "status": "OPEN" } },   // abre 15 e 44
  { "etapa": 15, "esperado": { "status": "OPEN" } },
  { "etapa": 44, "esperado": { "etapa": 64 } }                         // junção → 64
  ```
  Com várias tarefas abertas, `etapa` no `esperado` confere se aquela etapa está entre as abertas.
- Comentários e observações dos testes levam a marca `[TESTE <execucao>]` (o script põe sozinho).
- **Nada fica parado nem vivo.** Preparo que precisa acontecer *durante* a rodada (aprovar pedido,
  retomar tarefa devolvida) vai em `antesDaRodada` com `"fundo": true`, nunca num laço solto no
  terminal: o script encerra o processo pelo PID no fim. Conferência de pendências do projeto vai em
  `depoisDaRodada`. O próprio script lista no fim (`abertas` no resultado) as solicitações da rodada
  que continuam abertas e a etapa de cada uma; cenário que termina aberto por desenho diz isso na
  `descricao` (ex.: "vai até a 119; segue em continuacoes").
- Resultado: `testes/resultados/fluxo-<processo>-<AAAAMMDD-HHMMSS>[-<cenários>].json` — rodadas no
  mesmo minuto não se sobrescrevem. Traz também `ordem`, `semente`, `variaveis` (geradas e
  capturadas, base do `--variaveis` da camada 2), `canceladas` e, por cenário, `preparo`,
  `capturados` e `motivo` (pendente/bloqueado sem rodar). Placar: `aprovado`, `reprovado`,
  `bloqueado`, `pendente`; só `pendente` não reprova a rodada.
