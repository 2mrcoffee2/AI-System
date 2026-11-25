namespace AgentOSChecks
{
    internal static class SaveSystemCheck
    {
        internal static bool Use()
        {
            var data = new Game.SaveData { level = 2, health = 0.5f, items = new[] { "key" } };
            Game.SaveSystem.Save(data, "slot1.json");
            return Game.SaveSystem.TryLoad("slot1.json", out Game.SaveData loaded) && loaded.level == 2;
        }
    }
}
