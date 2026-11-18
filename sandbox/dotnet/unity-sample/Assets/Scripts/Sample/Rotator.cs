using UnityEngine;

namespace AgentOS.Sample
{
    /// <summary>Пример для самопроверки образа: вращает объект с заданной скоростью.</summary>
    [DisallowMultipleComponent]
    public sealed class Rotator : MonoBehaviour
    {
        [SerializeField, Range(0f, 720f)] private float degreesPerSecond = 90f;
        private Transform cachedTransform;

        private void Awake()
        {
            cachedTransform = transform;
        }

        private void Update()
        {
            cachedTransform.Rotate(0f, degreesPerSecond * Time.deltaTime, 0f);
        }
    }
}
