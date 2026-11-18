using UnityEngine;

namespace AgentOSChecks
{
    internal static class CooldownCheck
    {
        internal static bool Use()
        {
            var cooldown = new Game.Cooldown(1.5f);
            bool first = cooldown.TryUse(Time.time);
            return first && !cooldown.IsReady(Time.time) && cooldown.Duration > 0f;
        }
    }
}
