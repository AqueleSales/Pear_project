# Pear staging

O staging local fica em `staging/26.3`. Os JARs não são incluídos no Git: o
script baixa os arquivos oficiais, valida SHA-256/SHA-512 e registra as versões
e hashes em `manifest.lock.json`. O perfil de cliente usa Fabric Loader 0.20.1.

## Preparar ou atualizar

```powershell
python scripts/prepare_staging.py --refresh
```

Depois da primeira preparação, `python scripts/prepare_staging.py` reutiliza o
lock para reconstruir os arquivos ausentes sem trocar as versões escolhidas.

## Servidor local

- Requer Java 25.
- `server/start-staging.bat` procura Java 25 em `%LOCALAPPDATA%\PearLauncher\runtimes\temurin-25*`, que é o local usado pelo runtime do Pear. Para indicar outra instalação, defina `PEAR_JAVA_HOME` para a pasta raiz do JDK/JRE. O Java do `PATH` só será usado se for 25.
- O script inicia com `-Xms1G -Xmx3G`; ajuste esses valores se o PC tiver menos memória disponível.
- Paper, Geyser, Simple Voice Chat e o webserver BlueMap ficam limitados a
  `127.0.0.1` neste staging; BlueMap usa a porta HTTP 8100.
- Leia a EULA e mude `server/eula.txt` para `eula=true` somente se você aceitar.
- Inicie com `server/start-staging.bat`.
- O Geyser e o Simple Voice Chat já estão limitados a `127.0.0.1` no staging.
  O Simple Voice Chat usa UDP 24454 e precisa do mod Fabric correspondente.
- O webserver integrado do BlueMap também fica limitado ao loopback para não
  expor o mapa na rede local durante os testes.
- O Simple Voice Chat 2.6.28 é Beta nos dois lados; está incluído para testar
  comunicação por voz dentro do jogo.
- O Geyser é incluído pelo canal Beta do projeto; ele fica no staging para
  testar a entrada Bedrock junto com o Paper 26.3.
- TAB 6.2.1 e ImageFrame 2026.1.5 foram incluídos porque declaram suporte ao
  Paper 26.3.
- LifeSteal foi deixado de fora enquanto as regras do SMP são decididas.
- VeinMiner não é proteção contra X-Ray; o Paper Anti-Xray está configurado
  para Overworld e Nether. O modo 2 dificulta a maioria das ferramentas, mas
  sem ocultar `air`, minérios expostos em cavernas ainda podem aparecer.
- GrimAC ficou de fora porque os builds compatíveis com 26.3 estão em Alpha.
  EssentialsX ficou de fora: a release oficial estável atual não declara 26.3.

Este diretório não inicia, publica ou sincroniza nada na Oracle. Primeiro
prepare e valide os JARs aqui; o mundo atual não é copiado nem atualizado.

Na validação local de 15/12/2026, Paper 26.3 iniciou com Java 25 e habilitou
nove plugins. A validação ainda não cobre login pelo launcher, entrada com uma
conta Microsoft, conectividade externa de voz/Bedrock nem aceite do download
de recursos separado que o BlueMap solicita.
