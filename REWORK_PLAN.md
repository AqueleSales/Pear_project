# Pear Launcher — plano de reestruturação

## Modelo de servidor

O Oracle pode ficar 24/7 como proxy, coordenador e armazenamento, mas um proxy sozinho não avança os ticks do mundo. Para culturas crescerem sem jogadores, alguma máquina precisa simular essas áreas. A troca de host continua sendo sequencial: salvar, enviar snapshot, iniciar outro host, atualizar o proxy e pedir reconexão. Somar CPU entre jogadores não é compatível com o modelo atual do Minecraft e dos mods.

O pacote atual mistura dois componentes distintos:

- Paper executa plugins de servidor no PC que está hospedando.
- Fabric executa mods no cliente. O launcher sincroniza os JARs obrigatórios publicados na pasta remota `modpack`; arquivos locais adicionais são preservados.

O projeto também tem uma API FastAPI e um plugin de roteamento Velocity, mas o launcher principal ainda executa muitas operações por SSH direto. O deploy desses dois caminhos ainda não está integrado ponta a ponta.

## De onde vem o SSH

**Launcher no PC:** lê `ssh_key_path` de `launcher_settings.json` ou `NOMAD_SSH_KEY_PATH`, conecta como `ubuntu` ao host de `NOMAD_ORACLE_HOST`, e confere a fingerprint `NOMAD_SSH_HOSTKEY_SHA256`. Essa chave dá acesso administrativo para autenticar perfis Pear, sincronizar o pacote, transferir mundos/skins, consultar o host e configurar ou reiniciar Velocity. Não é uma chave de login do Minecraft.

**API na Oracle:** `setup_vps.sh` cria outra chave em `/opt/nomad/secrets/oracle_ssh_key`. Ela permite que a API execute SSH de volta ao host Oracle; a chave pública correspondente é adicionada ao `authorized_keys` do usuário de serviço. Jogadores não devem receber nenhuma dessas chaves. A migração necessária é oferecer API HTTPS autenticada aos clientes e manter credenciais SSH só dentro da infraestrutura.

## Melhorias feitas no checkout local

- Removidos do checkout os binários FRP antigos e a configuração com token compartilhado; o launcher passa a baixar uma versão oficial e conferir SHA-256.
- A conexão SSH do launcher exige fingerprint configurada e não aceita automaticamente um host desconhecido.
- Tokens e senha Microsoft deixaram de ser gravados em `launcher_settings.json`; o token FRP usa o cofre de credenciais do sistema.
- Hashes novos de senha Pear usam PBKDF2 com salt, com migração dos hashes antigos no login.
- Login Microsoft agora tem timeout, cancelamento e expiração do código. Perfil offline recebe UUID estável compatível com Minecraft.
- O launcher sincroniza os mods do servidor em arquivo temporário, valida o tamanho e remove apenas JARs que ele próprio gerenciava.
- Backup restaurado passa por validação de caminhos. Upload preserva os dois snapshots mais recentes e não substitui um mundo salvo por um ZIP vazio quando o servidor falha.
- Saída do launcher espera o servidor salvar e encerrar; erro ao consultar a Oracle não é tratado como “sem host”.
- A API agora tem a rota consultada pelo plugin Velocity, faz heartbeat pelo plugin, fixa a chave de host SSH, valida entradas e grava o banco no volume configurado.
- Configuração do servidor foi atualizada para Java 25 e as portas HTTP da API ficam restritas ao loopback até que TLS seja configurado.
- README e interface descrevem a separação entre plugins Paper e mods Fabric.

Essas mudanças ainda não foram executadas contra uma VM Oracle nem verificadas com testes. A chave/fingerprint e o token FRP ativos precisam ser rotacionados no console Oracle quando o acesso for recuperado; mudar o código não revoga credenciais já autorizadas.

## Próximas etapas

1. **Limpeza do GitHub:** remover tokens e arquivos sensíveis de todos os commits e enviar um histórico reescrito. Depois da limpeza, qualquer cópia antiga do token deve ser considerada comprometida.
2. **Tirar SSH dos clientes:** substituir login Pear, consulta de host, download de mods e snapshots por endpoints HTTPS com autenticação de curta duração e permissões separadas.
3. **Pacote reproduzível:** criar manifesto com versão de Minecraft, Paper/Fabric, plugins, mods obrigatórios/opcionais, dependências, origem e hash. Atualizações devem ser atômicas e explicar conflitos antes de iniciar.
4. **Um único dono do mundo:** implementar lease com expiração e trava contra dois hosts. A troca só é anunciada depois do snapshot completo e restaurável.
5. **Persistência 24/7:** separar proxy de simulação. Criar snapshots periódicos consistentes, retenção configurável e recuperação automática; medir se uma VM gratuita sustenta o modpack e os ticks desejados.
6. **Acabamento:** progresso de downloads, estado real de cada componente, mensagens que indiquem como resolver, preferências de RAM seguras e revisão visual das telas.

## Bloqueios de infraestrutura

Sem acesso ao Oracle não é possível verificar o fingerprint, trocar chaves em `authorized_keys`, revogar tokens, confirmar regras de rede, validar o FRP, migrar snapshots ou testar uma troca real de host. Um `ssh-keyscan` não substitui a fingerprint mostrada no console Oracle.
