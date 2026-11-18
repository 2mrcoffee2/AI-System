using UnityEngine;

namespace AgentOSChecks
{
    internal static class PatrolCheck
    {
        internal static Vector3 Use(Game.Patrol patrol, Transform[] points)
        {
            patrol.SetWaypoints(points);
            return patrol.NextTarget() + Vector3.one * patrol.CurrentIndex;
        }
    }
}
