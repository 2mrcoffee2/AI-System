namespace AgentOSChecks
{
    internal static class InventoryCheck
    {
        internal static int Use(Game.Inventory inventory)
        {
            inventory.Changed += () => { };
            bool added = inventory.Add("coin", 3);
            bool removed = inventory.Remove("coin", 1);
            return (added && removed ? 1 : 0) + inventory.CountOf("coin") + inventory.Capacity;
        }
    }
}
