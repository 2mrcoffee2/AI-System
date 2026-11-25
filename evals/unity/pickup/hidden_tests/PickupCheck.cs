using UnityEngine;

namespace AgentOSChecks
{
    internal static class PickupCheck
    {
        internal static string Use(Game.Pickup pickup)
        {
            pickup.PickedUp += player => Debug.Log(player.name);
            return pickup.ItemId + pickup.Amount;
        }
    }
}
