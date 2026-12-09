# Política de permissões consolidada (PROPOSTA — aguarda aprovação humana única)

Arquivo: `docs/permissions.proposed.json` (texto exato abaixo no pedido ao Lucas). **Não está ativa.** Nenhuma IA a instala, a aprova ou a altera.
Ativação (ação humana): copiar o conteúdo para `.claude/settings.json` do repositório (ou aprovar pelo fluxo oficial do Claude Code) e registrar `py -m motor.cli ...` / `policy.approve_policy` com o hash exibido.
Validade: a aprovação vale para o hash sha256 da política; qualquer alteração a invalida (`status` = `invalidada`) e exige nova aprovação.

Escopo: somente este repositório; sem bypass geral; push só em `origin motor/work`; nada em `main`; sem `--force`, `reset --hard`, `rebase`, `amend`; sem `curl`; sem editar `.claude/`, `.git/` nem a própria política; sem ler `.env`/credenciais.
Cobertura: ler/editar o projeto, rodar testes, instalar dependências listadas em `requirements.txt` (hoje não há: o projeto só usa a biblioteca padrão), commit/push em `motor/work`, executar `motor.cli`/`motor.supervisor` (reiniciar processos de desenvolvimento e adaptadores autorizados).
GitHub: a autenticação do git é a do próprio usuário (gerenciador de credenciais do Git); não há token no repositório. Outros serviços: nenhum nesta política.
Fora do alcance de qualquer política de arquivo: baixar binários, login/credenciais dos executores, proteção de branch no GitHub — continuam sendo pedidos humanos individuais registrados em `approvals`.

## Os 5 estados de uma operação (reutilizáveis em qualquer projeto; padrões em `cfg["patterns"]`)
em_andamento · paralisacao · permissao · autenticacao · sem_progresso (ver `motor/states.py`, `motor/watchdog.py`).
O watchdog nunca interrompe operação que avança (arquivos ou commits mudando); pedido de permissão/login só é confirmado sem progresso e sem saída nova durante a carência (`grace`).
