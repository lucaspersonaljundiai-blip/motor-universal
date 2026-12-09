# Guarda externa no Agendador de Tarefas do Windows (PROPOSTA — nada instalado)

Gerar o arquivo da tarefa (só escreve `state/MotorUniversalGuard.xml`, não instala):
    py -m motor.cli guard-xml --workdir <pasta do projeto>
Instalar (ação única, após aprovação humana): `schtasks /Create /TN "MotorUniversalGuard" /XML "<repo>\state\MotorUniversalGuard.xml"`
Iniciar agora: `schtasks /Run /TN "MotorUniversalGuard"` · Consultar: `schtasks /Query /TN "MotorUniversalGuard" /V /FO LIST`
Remover: `schtasks /Delete /TN "MotorUniversalGuard" /F`

Garantias: inicia no logon do usuário e é relançada a cada 1 min se tiver morrido (IgnoreNew + lock próprio = sem duplicidade);
LeastPrivilege/InteractiveToken, sem senha, sem admin; sem limite de tempo; RestartOnFailure; verifica o motor a cada 60 s
(processo vivo + heartbeat < 180 s), recupera queda/travamento; o daemon roda num Job Object (morre com a guarda);
não inicia o motor com pausa manual/emergência ativas e nunca escreve `paused=0`; checkpoints ficam no banco do motor;
quedas e recuperações em `state/guard.log` (sem segredos). Funciona com o aplicativo Claude fechado.
Limite: inicia no logon (não antes do login). Não testada no agendador real até a aprovação.
