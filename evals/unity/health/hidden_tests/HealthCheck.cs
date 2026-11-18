using UnityEngine;

namespace AgentOSChecks
{
    internal static class HealthCheck
    {
        internal static int Use(Game.Health health)
        {
            health.Changed += value => Debug.Log(value);
            health.Died += () => Debug.Log("died");
            health.TakeDamage(10);
            health.Heal(5);
            return health.Current + health.Max;
        }
    }
}
