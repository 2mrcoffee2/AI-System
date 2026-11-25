using System.Collections.Generic;
using UnityEngine;

namespace Game
{
    /// <summary>Пул объектов вместо Instantiate/Destroy в игровом цикле.</summary>
    public sealed class GameObjectPool : MonoBehaviour
    {
        [SerializeField] private GameObject prefab;
        [SerializeField, Min(0)] private int prewarm = 8;
        private readonly Stack<GameObject> inactive = new Stack<GameObject>();

        public int CountInactive => inactive.Count;

        public GameObject Get(Vector3 position, Quaternion rotation)
        {
            GameObject instance = inactive.Count > 0 ? inactive.Pop() : Create();
            instance.transform.SetPositionAndRotation(position, rotation);
            instance.SetActive(true);
            return instance;
        }

        public void Release(GameObject instance)
        {
            if (instance == null) return;
            instance.SetActive(false);
            inactive.Push(instance);
        }

        private void Awake()
        {
            for (int index = 0; index < prewarm; index++)
            {
                Release(Create());
            }
        }

        private GameObject Create()
        {
            return Instantiate(prefab, transform);
        }
    }
}
