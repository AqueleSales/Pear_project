package dev.pearlobby.rules;

import com.fyxe.ffexhaustion.api.ExhaustionAPI;
import net.fabricmc.api.ModInitializer;
import net.fabricmc.fabric.api.event.lifecycle.v1.ServerTickEvents;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.level.Level;

public final class PearLobbyRules implements ModInitializer {
    private static final double LOBBY_CENTER_X = -1031.0;
    private static final double LOBBY_CENTER_Z = -69903.0;
    private static final double LOBBY_RADIUS_SQUARED = 240.0 * 240.0;

    @Override
    public void onInitialize() {
        ServerTickEvents.END_SERVER_TICK.register(server -> {
            for (ServerPlayer player : server.getPlayerList().getPlayers()) {
                if (isInsideLobby(player)) {
                    ExhaustionAPI.resetExhaustion(player);
                }
            }
        });
    }

    private static boolean isInsideLobby(ServerPlayer player) {
        if (!player.level().dimension().equals(Level.OVERWORLD)) {
            return false;
        }

        double offsetX = player.getX() - LOBBY_CENTER_X;
        double offsetZ = player.getZ() - LOBBY_CENTER_Z;
        return offsetX * offsetX + offsetZ * offsetZ <= LOBBY_RADIUS_SQUARED;
    }
}
