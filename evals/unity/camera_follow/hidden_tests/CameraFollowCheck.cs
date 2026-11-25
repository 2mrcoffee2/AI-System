using UnityEngine;

namespace AgentOSChecks
{
    internal static class CameraFollowCheck
    {
        internal static void Use(GameObject camera, Transform player)
        {
            camera.AddComponent<Game.CameraFollow>().SetTarget(player);
        }
    }
}
