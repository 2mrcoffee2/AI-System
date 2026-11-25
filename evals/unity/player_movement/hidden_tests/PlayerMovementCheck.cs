using UnityEngine;

namespace AgentOSChecks
{
    internal static class PlayerMovementCheck
    {
        internal static float Use(GameObject owner)
        {
            Game.PlayerMovement movement = owner.AddComponent<Game.PlayerMovement>();
            movement.SetInput(Vector2.up);
            return movement.Speed;
        }
    }
}
