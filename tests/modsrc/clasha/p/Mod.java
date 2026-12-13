package p;
import dev.danielstephenson.arbor.api.*;
public class Mod implements ArborMod {
    public String id() { return "clash-a"; }
    public void onLoad(ModContext ctx) {
        ctx.commands().command("home").executes(s -> s.reply("hi"));
        ctx.commands().command("only-a").executes(s -> s.reply("hi"));
        ctx.network().onMessageFromPlayer("shared/chan", (p, m) -> {});
        ctx.network().onMessageFromPlayer("clash-a/own", (p, m) -> {});
        ctx.clientEvents().registerKey("clash-a-open", "Open", "H", "mods", c -> {});
        ctx.content().registerItem("ruby", ItemSpec.stand("minecraft:stick"));
    }
}
