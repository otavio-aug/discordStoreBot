# Tickets e experiência no Discord

## O que o bot faz hoje

O painel usa comando por prefixo e um seletor. O bot cria um canal privado,
mostra o resumo, abre o checkout hospedado da Stripe, recebe notificações num
webhook Flask, registra transações em SQLite e verifica registros pendentes a
cada dez segundos. A mensagem de entrega ainda contém uma chave fictícia; não
há integração comprovada com um sistema de licenças. A revisão não altera a
promoção do catálogo, a cobrança nem a entrega.

## Fechamento sem mensagens

- O botão anterior dependia de uma mensagem de boas-vindas. Se o canal fosse
  criado e o envio falhasse, não havia controle disponível dentro dele.
- O comando nativo **/fechar-ticket** não busca nem exige mensagens. Ele usa o
  canal atual e valida o titular ou a permissão da equipe. Um botão antigo ainda
  gravado no Discord mantém o mesmo identificador e abre a nova confirmação.
- Tickets novos têm o titular gravado no tópico (não é um segredo). Para tickets
  legados, o bot exige a categoria de carrinho, o nome antigo, privacidade e
  exatamente um titular identificado nas permissões. Na dúvida, não apaga o
  canal; a equipe deve confirmar manualmente.
- O botão antigo tentava excluir o canal sem responder ao clique, e não
  tratava falta de permissão do bot. Agora o clique recebe confirmação privada
  ou uma mensagem acionável. Confira **Gerenciar canais** nas permissões
  efetivas do bot, não apenas nas permissões do usuário.
- O usuário vê **Fechar definitivamente** e **Manter aberto**. A exclusão só é
  pedida após confirmar, e a interface é atualizada antes de o canal desaparecer.
  O fluxo não cancela um pagamento nem altera a situação de um pedido.

## Mensagens

| Situação | O que a pessoa vê |
| --- | --- |
| Ticket criado | Confirmação privada e botão **Abrir meu ticket**. |
| Ticket já aberto | Link para voltar ao mesmo canal em vez de um erro sem saída. |
| Dentro do ticket | Resumo com item e valor em reais, e instrução curta para pedir ajuda. |
| Mensagem inicial falhou | Link para o canal e instrução de como encerrá-lo. |
| Fechamento | Confirmação com aviso de exclusão e alternativa para manter aberto. |
| Bot sem permissão | Aviso privado que explica o que a equipe deve revisar. |

## Como validar em um servidor de teste

1. Use Python 3.12, um bot de teste e um servidor separado. Não reutilize tokens
   nem banco da operação real. Na instalação, valide as dependências em ambiente
   virtual. A suíte roda com `python -m unittest discover -s tests -v`.
2. No ambiente da aplicação de teste, defina `DISCORD_SYNC_TICKET_GUILD_ID`
   com o ID desse servidor e inicie o bot. Isso sincroniza os comandos **desse
   aplicativo** no servidor indicado; use um servidor separado, sobretudo se a
   aplicação já tiver outros comandos registrados nele. Sem essa variável, o
   bot não envia sincronização na inicialização. O prefixo de menção ao bot
   seguido de `fechar-ticket` é alternativa quando o comando nativo não está
   sincronizado, mas envia uma mensagem de comando no canal.
3. Teste um ticket sem mensagens com **/fechar-ticket**. Escolha primeiro
   **Manter aberto** e confira que o canal continua acessível. Repita e confirme
   a exclusão. Confira também que o comando não exclui canais comuns e que um
   usuário sem permissão não consegue fechar um ticket alheio.
4. Não faça cobrança para validar tickets. Esta alteração não foi instalada na
   hospedagem nem validada num servidor Discord real.

## Prioridades antes de vender em produção

1. Se o antigo `.env` no histórico do GitHub continha credenciais reais,
   rotacioná-las. Confirmar se o SQLite versionado é fictício e separar o banco
   operacional da pasta pública/versionada, com backup e migração. O webhook
   desta branch já não serve arquivos estáticos.
2. Validar o pagamento aprovado contra o pedido salvo, valor e moeda antes de
   registrar a entrega. Tornar cada evento Stripe e entrega idempotentes.
3. Integrar um mecanismo de entrega real para um catálogo legítimo, evitando
   que uma chave de demonstração seja confundida com produto entregue. Impedir
   perda de acompanhamento quando um ticket com pedido pendente é fechado.
4. Atualizar dependências em etapas, testar um checkout legítimo em modo de
   teste e revisar o estado após reconexão e reinício.


## Próximas melhorias de experiência

1. **Arquivar em vez de apagar**, depois de definir retenção e visibilidade.
   Marcar como resolvido, impedir novas mensagens do solicitante e permitir
   reabertura pela equipe. Nunca arquivar automaticamente um pedido pendente.
2. **Um cartão de status fixado por ticket**, editado quando o estado muda.
   Mostrar etapa atual, próximo passo e última atualização. Para um catálogo
   legítimo, só exibir “pago” com confirmação válida do provedor.
3. **Botão Preciso de ajuda**, com escolha do motivo (pagamento, entrega ou
   outra dúvida), chamado organizado para a equipe e sem ping coletivo.
