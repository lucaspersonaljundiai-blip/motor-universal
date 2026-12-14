# Plano de ação autônoma

Objetivo: o motor segue o mapa sozinho até o programa ficar pronto, sem parar e sem esperar mensagem.
Lucas só entra onde a decisão é dele (publicar em produção e as pendências marcadas "depende do Lucas").

## Como o motor anda (a cada ciclo)
1. **Faz a tarefa da vez**: o executor (Claude) escreve numa cópia do projeto, os testes rodam numa cópia descartável
   e outra IA (Codex) audita sem poder alterar nada.
2. **Aprovada**: grava no GitHub com conferência. **Reprovada**: tenta de novo com o motivo da reprovação
   (até 6 vezes). Depois disso a tarefa trava e vira pendência visível no painel.
3. **Embreagem dupla**: a próxima missão já fica carregada antes de a atual acabar. Quando a atual termina,
   o motor troca no mesmo instante, sem esperar ninguém.
4. **Lista de espera** (`state/espera/LISTA.txt`): gerada das ocorrências abertas do motor, da mais grave para a
   menos grave. É refeita sozinha quando aparece ocorrência nova ou uma é resolvida. Cada item já sai conferido e
   com os arquivos por onde começar.
5. **Fechamento**: tarefa aprovada e gravada resolve a ocorrência dela, com o commit como evidência.

## Ordem do mapa (etapa 13 em diante)
1. Missão 5: fila automática e quatro consertos da auditoria (em andamento).
2. Lista de espera: as falhas restantes da auditoria, uma por missão.
3. O próprio motor passa a chamar a lista de espera a cada ciclo (hoje o painel chama, a cada 15 s).
4. Testes de regressão para cada conserto (escritos fora do executor, que não pode mexer em testes).
5. Nova auditoria final completa. Os achados viram ocorrências e a lista se refaz sozinha.
6. Repetir 2 a 5 até a auditoria aprovar: etapa 13 concluída.
7. Time Sanguino: só com orientação do Lucas, sem mexer na Lara.
8. Programa pronto.

## Onde o motor para (de propósito)
- Pausa ou emergência acionadas pelo Lucas.
- Limite de gasto atingido: pede ampliação, nunca amplia sozinho.
- Publicar uma versão nova em produção: pede o OK do Lucas a cada vez.
- Pendências que só o Lucas resolve (chave do DeepSeek, conta separada do Windows, Time Sanguino).
- Tarefa travada depois de 6 tentativas: aparece como bloqueio no painel, com botão para colar no chat.
