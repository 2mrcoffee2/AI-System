using System;
using System.Collections.Generic;
using UnityEngine;

namespace Game
{
    /// <summary>Инвентарь с ограничением числа разных предметов.</summary>
    public sealed class Inventory : MonoBehaviour
    {
        [SerializeField, Min(1)] private int capacity = 10;
        private readonly Dictionary<string, int> items = new Dictionary<string, int>();

        public event Action Changed;

        public int Capacity => capacity;

        public bool Add(string itemId, int count)
        {
            Validate(itemId, count);
            if (!items.ContainsKey(itemId) && items.Count >= capacity) return false;
            items[itemId] = CountOf(itemId) + count;
            Changed?.Invoke();
            return true;
        }

        public bool Remove(string itemId, int count)
        {
            Validate(itemId, count);
            var current = CountOf(itemId);
            if (current < count) return false;
            if (current == count) items.Remove(itemId);
            else items[itemId] = current - count;
            Changed?.Invoke();
            return true;
        }

        public int CountOf(string itemId)
        {
            return items.TryGetValue(itemId, out var count) ? count : 0;
        }

        private static void Validate(string itemId, int count)
        {
            if (string.IsNullOrWhiteSpace(itemId)) throw new ArgumentException("Пустой id", nameof(itemId));
            if (count <= 0) throw new ArgumentException("Количество должно быть больше нуля", nameof(count));
        }
    }
}
