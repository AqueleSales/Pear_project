# Pear Lobby Rules

Server-side Fabric add-on for Minecraft 26.3. While a player is inside the 240-block radius lobby circle centered at `(-1031, -69903)` in the Overworld, it blocks all damage, placing blocks, using buckets, and lighting fire; it also resets FFExhaustion to zero once per server tick. OasisSpawn blocks breaking in the same circle. Outside it, the existing stamina rules continue unchanged.

This mod calls FFExhaustion's public API and does not modify or redistribute its code. FFExhaustion remains a required server mod and the player's client modpack already includes it.

Build with Java 25 and Gradle 9.6 or newer:

```powershell
gradle build
```

The resulting mod JAR is in `build/libs/`.
