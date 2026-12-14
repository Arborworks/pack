package cfg;
import dev.danielstephenson.arbor.api.*;
public class Mod implements ArborMod {
    public String id() { return "cfg-demo"; }
    public void onLoad(ModContext ctx) {
        ModConfig config = ctx.config();
        config.declare("volume", ConfigScope.SHARED);
        config.declare("greeting", ConfigScope.SHARED, true);
        config.declare("nickname", ConfigScope.PERSONAL);
    }
}
