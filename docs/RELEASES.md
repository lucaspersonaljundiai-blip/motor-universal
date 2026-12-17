# Ciclo de releases

Em produção o daemon não roda da árvore de trabalho, e sim de uma **release congelada**: uma cópia do commit atual
(`HEAD`) em `state/releases/<sha12>`. Assim, edições de desenvolvimento não disparam a guarda de integridade, e
atualizar o motor passa a ser um ato explícito e rastreável: **commit → release → a guarda reinicia o daemon**.
Só entra na release o conteúdo **commitado**, que já passou pela varredura de segredos.

## Arquivos de controle (`state/releases/`)

| Arquivo          | Conteúdo                                                                 |
|------------------|--------------------------------------------------------------------------|
| `<sha12>/`       | Cópia do commit (via `git archive`) e `MANIFEST.json` com os hashes SHA-256 dos arquivos cobertos |
| `<sha12>.seal`   | Selo: hash do manifesto, guardado **fora** da pasta da release            |
| `CURRENT`        | sha12 da release em uso                                                  |
| `PREVIOUS`       | sha12 da release anterior (alvo do rollback)                             |
| `BAD`            | Lista (separada por vírgula) de releases marcadas como ruins             |

A lista de arquivos usada para gerar e verificar o manifesto exclui arquivos chamados `MANIFEST.json`, arquivos
`.pyc` e todo o conteúdo de diretórios `__pycache__`. O próprio manifesto é validado pelo selo externo.

## Comandos

### Criar e promover: `py -m motor.cli release`

1. Lê o `HEAD` do repositório (falha se não houver commits).
2. Se a pasta `<sha12>` ainda não existe, extrai o commit com `git archive` (com proteção contra *zip-slip*),
   gera o `MANIFEST.json` e grava o selo `<sha12>.seal`.
3. Valida a release (mesma verificação do `release verify`). **Uma release reprovada nunca é promovida.**
4. Promove: a release que estava em `CURRENT` é guardada como `PREVIOUS` (se for diferente da nova) e
   `CURRENT` passa a apontar para a nova.

Com o daemon rodando, a guarda detecta a mudança de `CURRENT` na próxima verificação, registra `nova_versao` e para o
daemon. Ela só o inicia a partir da nova release se não houver pausa, emergência ou banco inacessível e se a release
passar na validação de início (veja "Quando a guarda faz rollback sozinha").

### Listar: `py -m motor.cli release list`

Imprime em JSON todas as releases (pastas de sha12) ordenadas por sha, com as flags:
`current` (é a `CURRENT`), `previous` (é a `PREVIOUS`), `bad` (marcada em `BAD`) e `ok` (íntegra segundo o manifesto).

### Verificar: `py -m motor.cli release verify`

Valida a release atual contra o **manifesto selado** e imprime `{"release": ..., "violacoes": [...]}`.
Sai com código 0 se íntegra e 1 caso contrário. Violações possíveis:

- `manifesto_ausente` indica manifesto ou selo inexistente ou ilegível, ou manifesto com JSON inválido.
- `manifesto_adulterado` indica que o hash diverge do selo ou que o JSON do manifesto é válido, mas não é um objeto.
- `ausente:<arq>`, `alterado:<arq>` e `extra:<arq>` indicam remoção, alteração ou acréscimo de arquivo dentro da cobertura do manifesto.
- `sem_release` indica que `CURRENT` não aponta para uma pasta de release válida.

Como o selo fica fora da pasta da release, reescrever a pasta inteira (arquivos + manifesto) também é detectado.

### Reverter: `py -m motor.cli release rollback`

1. Se há `CURRENT`, acrescenta a release atual a `BAD` (marca como **ruim**). Isso acontece **antes** de olhar a
   anterior, portanto a atual fica marcada mesmo quando o rollback acaba indisponível.
2. Se `PREVIOUS` existe e está íntegra (passa no `verify`), `CURRENT` passa a apontar para ela e `PREVIOUS` é
   esvaziado.

Imprime `rollback para <sha12>` (código 0) ou `rollback indisponível` (código 1) quando não há anterior, ela está
adulterada ou os arquivos de controle não são graváveis. Uma release marcada em `BAD` é recusada pela guarda mesmo que
esteja íntegra.

## Quando a guarda faz rollback sozinha

A guarda (`motor/guard.py`) roda uma verificação a cada `interval` (60 s por padrão) e faz rollback automático, sem
intervenção humana, em dois casos:

1. **Release inválida ao iniciar o daemon** — todo início do daemon (`start_daemon`) valida antes a release em
   `CURRENT` (`resolve_release`). Se `CURRENT` está corrompido (sem pasta, nome inválido), a release falha no `verify`
   ou está marcada em `BAD` (ou `BAD` está ilegível — falha fechada), a guarda registra `release_reprovada`, executa o
   rollback para `PREVIOUS` (log `rollback`) e revalida a release revertida, com até 3 tentativas. Se não houver
   anterior íntegra, registra `rollback_indisponivel` e **não inicia** o daemon; nunca cai de volta na árvore de
   trabalho. (Sem nenhum arquivo `CURRENT`, o daemon roda da árvore de trabalho, o modo de desenvolvimento.)
   Com o daemon rodando, a guarda também reconfere `CURRENT`/`BAD`/integridade a cada verificação. Se a release ficou
   inválida, registra `release_reprovada_em_execucao` e para o daemon. Só tenta iniciá-lo de novo, passando pela
   validação acima, se não houver pausa, emergência ou banco inacessível.
2. **Atualização que falhou** — ao detectar que o daemon morreu (`falha_detectada tipo=daemon_morreu`), a guarda
   verifica se ele havia sido iniciado por uma atualização (`nova_versao`) e se passaram **menos de 120 segundos**
   desde esse início. O tempo é medido no momento da **detecção**, que só acontece na verificação seguinte: uma queda
   pouco antes dos 120 s pode ser detectada depois desse limite e então não gera rollback. Dentro da janela, a guarda
   registra `atualizacao_falhou`, marca a release como ruim e tenta voltar para `PREVIOUS` (log `rollback` ou
   `rollback_indisponivel`).

   Após detectar a queda, dentro ou fora da janela de rollback, a guarda tenta reiniciar o daemon automaticamente
   na mesma verificação, com motivo `recuperacao_queda`. Se houver pausa, emergência ou banco inacessível, registra
   `nao_inicia` e mantém o daemon parado. Quando o controle humano permite o reinício, a guarda aplica a validação
   do item 1 antes de subir o daemon e usa a release revertida se o rollback tiver sido bem-sucedido e ela passar na validação.

Todos os eventos ficam em `state/guard.log`.

## Publicação automática (`motor/publica.py`)

Ordem do Lucas de 16/12/2026: versão sem nada sensível sai sozinha. O comando `release` continua exigindo a confirmação dele.

1. **Quando:** entre tarefas, com a fila vazia, ou a cada `intervalo_horas` (6) com a fila cheia.
2. **Só publica se tudo valer:** cada commit veio de uma tarefa testada e aprovada na auditoria; nada sensível mudou; a suíte e o
   aceite passam numa cópia do commit exato que será publicado.
3. **Coisa sensível** (`config/publicacao.json`: arquivos, funções e palavras) ou commit feito fora do motor vira um pedido
   `publicacao` ao Lucas. O motor segue com as outras tarefas. Com o sim, sai exatamente a versão que ele viu.
4. **Conferência:** a guarda roda `status` e testes rápidos com o código novo antes de ligar o daemon nele. Se falhar, ou se o
   daemon cair em menos de 120 segundos, volta para a `PREVIOUS`, marca a nova em `BAD` e abre uma ocorrência para o Lucas.
5. **Registro:** eventos `publicacao` e `publicacao_conferida` e uma linha em `state/diario.jsonl`.

A política usada é sempre a da versão em uso. Sem política legível, nada é publicado sozinho. Para desligar: `"ligado": false`.
