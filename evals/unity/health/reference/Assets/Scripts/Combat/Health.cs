using System;
using UnityEngine;

namespace Game
{
    /// <summary>Здоровье с событиями изменения и смерти.</summary>
    public sealed class Health : MonoBehaviour
    {
        [SerializeField, Min(1)] private int max = 100;
        private int current;
        private bool dead;

        public event Action<int> Changed;
        public event Action Died;

        public int Max => max;
        public int Current => current;

        public void TakeDamage(int amount)
        {
            if (amount < 0) throw new ArgumentOutOfRangeException(nameof(amount));
            if (dead) return;
            Set(current - amount);
            if (current == 0)
            {
                dead = true;
                Died?.Invoke();
            }
        }

        public void Heal(int amount)
        {
            if (amount < 0) throw new ArgumentOutOfRangeException(nameof(amount));
            if (!dead) Set(current + amount);
        }

        private void Awake()
        {
            current = max;
        }

        private void Set(int value)
        {
            current = Mathf.Clamp(value, 0, max);
            Changed?.Invoke(current);
        }
    }
}
