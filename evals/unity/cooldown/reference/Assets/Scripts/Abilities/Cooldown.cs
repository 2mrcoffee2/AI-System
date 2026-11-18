using System;
using UnityEngine;

namespace Game
{
    /// <summary>Перезарядка способности; время передаётся извне.</summary>
    [Serializable]
    public sealed class Cooldown
    {
        [SerializeField, Min(0f)] private float duration;
        private float readyAt = float.NegativeInfinity;

        public Cooldown(float seconds)
        {
            if (seconds < 0f) throw new ArgumentOutOfRangeException(nameof(seconds));
            duration = seconds;
        }

        public float Duration => duration;

        public bool IsReady(float now)
        {
            return now >= readyAt;
        }

        public bool TryUse(float now)
        {
            if (!IsReady(now)) return false;
            readyAt = now + duration;
            return true;
        }
    }
}
