# Pear Launcher — plano de reestruturação

## Modelo de servidor

O Oracle pode ficar 24/7 como proxy, coordenador e armazenamento, mas um proxy sozinho não avança os ticks do mundo. Para culturas crescerem sem jogadores, alguma máquina precisa simular essas áreas. A troca de host continua sendo sequencial: salvar, enviar snapshot, iniciar outro host, atualizar o proxy e pedir reconexão. Somar CPU entre jogadores não é compatível com o modelo atual do Minecraft e dos mods.

O pacote mantém dois componentes distintos:

- Paper executa plugins de servidor no PC que está hospedando.
- Fabric executa mods no cliente. O launcher instala a versão 26.3 fixa e baixa os mods do perfil com hashes; arquivos locais adicionais são preservados.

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
- O perfil do cliente está integrado ao fluxo de inicialização: instala Minecraft 26.3, Fabric Loader 0.20.1 e os mods fixados sem SFTP na Oracle, preservando mods extras locais.
- O perfil Pear foi fixado em Minecraft 26.3 com Fabric API, Iris, Sodium, Lithium, Litematica, MaLiLib, AppleSkin e Simple Voice Chat; o voice chat usa a mesma versão Beta no cliente e no Paper.
- Foi preparado um staging local com Paper 26.3 estável, Geyser, BlueMap, Chunky, GSit, TAB, ImageFrame, SkinsRestorer, ViaVersion e Simple Voice Chat; os downloads têm hashes verificados e a EULA começa desativada. Em 15/12/2026, Paper iniciou com Java 25, carregou os nove plugins e criou Overworld, Nether e End no mundo local `world_retry`. O staging permanece em loopback e não toca no mundo da Oracle.
- O inicializador do staging agora procura o runtime Java 25 local do Pear, valida a versão e exige que `eula=true` esteja presente antes de iniciar. JARs, mundos, logs e configurações geradas pelo Paper permanecem fora do Git.
- LifeSteal foi removido do novo perfil até a decisão das regras SMP. VeinMiner foi removido: não é anti-Xray; o staging usa a proteção nativa Anti-Xray do Paper.
- GrimAC e EssentialsX não entraram no staging 26.3: os builds de Grim para essa versão estão em Alpha e a release estável atual do EssentialsX não declara 26.3.
- Backup restaurado passa por validação de caminhos. Upload preserva os dois snapshots mais recentes e não substitui um mundo salvo por um ZIP vazio quando o servidor falha.
- Saída do launcher espera o servidor salvar e encerrar; erro ao consultar a Oracle não é tratado como “sem host”.
- A API agora tem a rota consultada pelo plugin Velocity, faz heartbeat pelo plugin, fixa a chave de host SSH, valida entradas e grava o banco no volume configurado.
- Configuração do servidor foi atualizada para Java 25 e as portas HTTP da API ficam restritas ao loopback até que TLS seja configurado.
- README e interface descrevem a separação entre plugins Paper e mods Fabric.

Nenhuma mudança foi aplicada à VM Oracle. A inicialização do staging foi verificada localmente, mas o cliente Fabric ainda não entrou no servidor, o fluxo de login Microsoft não foi testado e nenhum JAR foi validado com jogadores conectados. A chave/fingerprint e o token FRP ativos precisam ser rotacionados na Oracle; mudar o código não revoga credenciais já autorizadas.

## Próximas etapas

1. **Completar validação do staging:** Paper 26.3 e os nove plugins já passaram pela inicialização local. Falta entrar com o cliente Fabric usando uma conta Microsoft e validar o fluxo do launcher. Voice chat e Geyser estão limitados ao loopback, então a conectividade com outros PCs ainda requer uma etapa separada. O perfil local mantém `online-mode=true`; não liberar clientes crackeados/offline.
2. **Proteger o mundo ativo:** verificar processo, versão e arquivos atuais da Oracle; criar e validar backup antes de qualquer atualização. A VM Free Tier observada tem 1 GB de RAM, insuficiente para assumir que executará o staging atual.
3. **Rotacionar acesso Oracle:** instalar e testar a chave nova antes de revogar a antiga; validar fingerprint do host. Não incluir chave privada no launcher, Git, API ou máquina de jogadores.
4. **Tirar SSH dos clientes:** substituir login Pear, consulta de host, download de mods e snapshots por endpoints HTTPS com autenticação de curta duração e permissões separadas.
5. **Um único dono do mundo e persistência 24/7:** implementar lease com expiração, trava contra dois hosts, snapshots consistentes, retenção e recuperação; a troca só é anunciada depois que o snapshot foi validado.
6. **Acabamento:** progresso de downloads, estado real de cada componente, mensagens acionáveis, preferências de RAM seguras e revisão visual das telas.

## Bloqueios de infraestrutura

Sem acesso ao Oracle não é possível verificar o fingerprint, trocar chaves em `authorized_keys`, revogar tokens, confirmar regras de rede, validar o FRP, migrar snapshots ou testar uma troca real de host. Um `ssh-keyscan` não substitui a fingerprint mostrada no console Oracle.
