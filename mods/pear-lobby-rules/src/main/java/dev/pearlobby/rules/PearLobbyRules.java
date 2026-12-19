package dev.pearlobby.rules;

import com.fyxe.ffexhaustion.api.ExhaustionAPI;
import net.fabricmc.api.ModInitializer;
import net.fabricmc.fabric.api.event.lifecycle.v1.ServerTickEvents;
import net.fabricmc.fabric.api.entity.event.v1.ServerLivingEntityEvents;
import net.fabricmc.fabric.api.event.player.ItemEvents;
import net.minecraft.world.InteractionResult;
import net.minecraft.world.entity.player.Player;
import net.minecraft.world.item.BucketItem;
import net.minecraft.world.item.BlockItem;
import net.minecraft.world.item.FireChargeItem;
import net.minecraft.world.item.FlintAndSteelItem;
import net.minecraft.world.item.ItemStack;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.level.Level;

public final class PearLobbyRules implements ModInitializer {
    private static final double LOBBY_CENTER_X = -1031.0;
    private static final double LOBBY_CENTER_Z = -69903.0;
    private static final double LOBBY_RADIUS_SQUARED = 240.0 * 240.0;

    @Override
    public void onInitialize() {
        ServerLivingEntityEvents.ALLOW_DAMAGE.register((entity, source, amount) ->
                !(entity instanceof ServerPlayer player && isInsideLobby(player)));

        ItemEvents.USE_ON.register(context -> {
            Player player = context.getPlayer();
            if (player != null && isInsideLobby(player)
                    && isLobbyPlacementItem(context.getItemInHand())) {
                return InteractionResult.FAIL;
            }
            return null;
        });

        ItemEvents.USE.register((world, player, hand) -> {
            if (isInsideLobby(player)
                    && isLobbyPlacementItem(player.getItemInHand(hand))) {
                return InteractionResult.FAIL;
            }
            return null;
        });

        ServerTickEvents.END_SERVER_TICK.register(server -> {
            for (ServerPlayer player : server.getPlayerList().getPlayers()) {
                if (isInsideLobby(player)) {
                    ExhaustionAPI.resetExhaustion(player);
                }
            }
        });
    }

    private static boolean isInsideLobby(Player player) {
        if (!player.level().dimension().equals(Level.OVERWORLD)) {
            return false;
        }

        double offsetX = player.getX() - LOBBY_CENTER_X;
        double offsetZ = player.getZ() - LOBBY_CENTER_Z;
        return offsetX * offsetX + offsetZ * offsetZ <= LOBBY_RADIUS_SQUARED;
    }

    private static boolean isLobbyPlacementItem(ItemStack stack) {
        return stack.getItem() instanceof BlockItem
                || stack.getItem() instanceof BucketItem
                || stack.getItem() instanceof FlintAndSteelItem
                || stack.getItem() instanceof FireChargeItem;
    }
}
