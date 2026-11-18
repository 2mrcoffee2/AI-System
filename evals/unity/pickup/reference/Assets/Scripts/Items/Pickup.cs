using System;
using UnityEngine;

namespace Game
{
    /// <summary>Подбираемый предмет.</summary>
    [RequireComponent(typeof(Collider))]
    public sealed class Pickup : MonoBehaviour
    {
        [SerializeField] private string itemId = "coin";
        [SerializeField, Min(1)] private int amount = 1;

        public event Action<GameObject> PickedUp;

        public string ItemId => itemId;
        public int Amount => amount;

        private void OnTriggerEnter(Collider other)
        {
            if (!other.CompareTag("Player")) return;
            PickedUp?.Invoke(other.gameObject);
            gameObject.SetActive(false);
        }
    }
}
