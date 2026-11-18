using UnityEngine;

namespace AgentOSChecks
{
    internal static class GameObjectPoolCheck
    {
        internal static int Use(Game.GameObjectPool pool)
        {
            GameObject item = pool.Get(Vector3.zero, Quaternion.identity);
            pool.Release(item);
            return pool.CountInactive;
        }
    }
}
