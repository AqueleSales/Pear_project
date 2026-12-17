# Pear Launcher

Launcher PySide6 para iniciar o cliente Fabric e hospedar um servidor Paper atrás de um proxy Velocity na Oracle. O Oracle é o ponto público de conexão; um único PC executa a simulação do mundo por vez. O projeto não soma CPU entre jogadores: a migração de host exige salvar, transferir o mundo e reconectar.

## Cliente, servidor e pacote

- Plugins Paper rodam no servidor e ficam em `perfis/<perfil>/plugins/`.
- Mods Fabric rodam no cliente. O launcher instala Minecraft 26.3, Fabric Loader 0.20.1 e os mods fixados em `pear_launcher/profile.json`, conferindo SHA-512 antes de iniciar. A instalação do pacote não depende de SFTP na Oracle.
- Mods extras colocados manualmente na pasta `pear_minecraft_client/mods/` são preservados. Se um extra for incompatível com o pacote, o Minecraft pode não iniciar.
- Para abrir o staging pelo launcher, defina no PowerShell `$env:PEAR_SERVER_ADDRESS = "127.0.0.1:25565"` antes de iniciar o app. Sem essa variável, ele usa o destino Oracle configurado.
- Mods que alteram blocos, itens ou mecânicas precisam ter versões compatíveis no servidor e em cada cliente. Um plugin Paper não vira mod Fabric automaticamente.
- O perfil fixado inclui Iris/Sodium, Litematica/MaLiLib, AppleSkin, Lithium e Simple Voice Chat. O Simple Voice Chat 2.6.28 está em Beta nos dois lados.
- O staging local em `staging/26.3/` contém Paper e plugins com hashes fixados, incluindo Geyser, BlueMap, Chunky, GSit, TAB, ImageFrame, SkinsRestorer, ViaVersion e Simple Voice Chat. LifeSteal está fora enquanto as regras do SMP são decididas. VeinMiner foi removido porque não protege contra X-Ray; o staging configura o Anti-Xray nativo do Paper.

## Acesso e credenciais

O launcher ainda administra a Oracle diretamente por SSH. No launcher, selecione a chave privada que fica no PC do host em **Configurações**. Também é possível definir `NOMAD_SSH_KEY_PATH`; o endereço usa `NOMAD_ORACLE_HOST` e a fingerprint usa `NOMAD_SSH_HOSTKEY_SHA256`. A fingerprint deve ser copiada do console Oracle.

Essa chave permite executar comandos remotos, consultar o host, autenticar o perfil Pear, sincronizar mods e skins, transferir mundos e reiniciar Velocity. Ela é uma credencial administrativa: não coloque a chave no repositório, no instalador nem distribua aos jogadores. O launcher guarda o caminho local, não a chave privada.

O `setup_vps.sh` também gera uma chave diferente em `/opt/nomad/secrets/oracle_ssh_key`. Essa chave é usada pela API instalada no servidor para o próprio servidor acessar o Oracle. Só a chave pública correspondente vai para `authorized_keys`; cada PC que usa o launcher precisa de sua própria chave autorizada. A migração futura é remover SSH dos clientes e mover as operações para uma API HTTPS autenticada.

O token FRP é gerado no servidor em `/opt/nomad/secrets/frp_token`. Informe-o nas configurações do launcher; ele é guardado no Gerenciador de Credenciais do sistema. A instalação baixa o FRP oficial e verifica o SHA-256 antes de executar.

## Login

- **Conta Microsoft:** usa o fluxo público de código do dispositivo e mantém o token apenas na memória. O Client ID público do Pear fica em `pear_launcher/client_config.json`; `PEAR_MICROSOFT_CLIENT_ID` pode sobrescrevê-lo. O launcher completa o fluxo Xbox/XSTS, consulta o perfil Java e bloqueia o jogo quando a conta não possui esse perfil.
- **Autenticação do servidor:** Velocity verifica a conta Minecraft com `online-mode=true` e exige as chaves seguras do perfil. O backend Paper usa Velocity modern forwarding com segredo compartilhado; seu `online-mode=false` é necessário para encaminhar a identidade já autenticada pelo proxy. A configuração do proxy não desativa a autenticação.
- **Liberação da API Minecraft:** o Client ID Pear precisa ser aprovado pela revisão oficial da Mojang antes de o login poder consultar o perfil Java ([processo oficial](https://help.minecraft.net/hc/en-us/articles/16254801392141-New-Java-Edition-Game-Service-API-Review-or-Application-Process)).
- **Perfil Pear:** valida usuário e senha no arquivo do servidor. As senhas novas usam PBKDF2 com salt; hashes antigos migram ao próximo login.

O perfil Pear é uma conta adicional do launcher e não substitui a conta Minecraft. A autenticação Microsoft/Minecraft é validada pelo launcher e novamente no Velocity antes de o jogador acessar o servidor.

## Requisitos

- Windows 64 bits para hospedar com o túnel FRP incluído no launcher.
- Java 25 para Paper/Minecraft 26.3.
- Python 3.10+ para executar o launcher pelo código-fonte.
- Uma VM Oracle configurada, chave autorizada, fingerprint SSH conferida e token FRP correspondente.

Instale as dependências e execute o launcher:

```powershell
python -m pip install -r requirements.txt
python launcher_desktop.py
```

O script `setup_vps.sh` instala e configura serviços e firewall no servidor. Revise o script e os valores de host antes de executá-lo; ele não migra um mundo existente nem revoga credenciais antigas.

## Persistência atual e limites

O mundo é compactado após o encerramento normal. O Oracle mantém o snapshot atual e o anterior; uploads usam arquivo temporário e troca atômica. Um desligamento forçado do PC pode impedir o envio do snapshot. Ainda não há cópia periódica, lease de host, trava contra dois hosts simultâneos nem transferência automática de um host para outro.

Para manter o relógio do mundo andando quando ninguém joga, alguma instância precisa continuar simulando as áreas relevantes. Um proxy leve sozinho não avança plantações nem ticks do mundo.

## Próximos passos

Consulte [REWORK_PLAN.md](REWORK_PLAN.md) para a sequência de trabalho: API HTTPS para substituir o SSH nos clientes, pacote versionado com hashes, lease e trava do host, backups periódicos e acabamento da interface.

Para preparar ou recriar o servidor local sem iniciar o mundo automaticamente, consulte [staging/README.md](staging/README.md). Os JARs são baixados localmente e ignorados pelo Git; o manifesto mantém os IDs e hashes usados.
